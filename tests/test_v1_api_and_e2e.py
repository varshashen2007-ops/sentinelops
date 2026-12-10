from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, Mock

from fastapi.testclient import TestClient

from backend.api.app import app
from backend.api.v1_routes import configure_sentinel_service, get_sentinel_service
from backend.config import Settings
from backend.main import app as main_app
from backend.services.sentinel_service import SentinelService


def _make_unavailable_service(db_path: Path, apps_api=None) -> SentinelService:
    k8s = MagicMock()
    k8s.available = apps_api is not None
    k8s.apps_api = apps_api
    k8s.health_check.return_value = {
        "available": apps_api is not None,
        "mode": "mock" if apps_api else "unconfigured",
        "error": None if apps_api else "No cluster configured",
    }
    k8s.collect.return_value = []

    prom = MagicMock()
    prom.health_check.return_value = {"available": False, "endpoint": "http://localhost:9090", "error": "connection refused"}

    loki = MagicMock()
    async def loki_health():
        return {"available": False, "endpoint": "http://localhost:3100", "error": "connection refused"}
    loki.health_check = loki_health

    jaeger = MagicMock()
    async def jaeger_health():
        return {"available": False, "endpoint": "http://localhost:16686", "error": "connection refused"}
    jaeger.health_check = jaeger_health

    cfg = Settings(
        db_path=str(db_path),
        rcaeval_features_path=str(db_path.parent / "nonexistent.csv"),
        llm_provider="mock",
    )
    return SentinelService(
        app_settings=cfg,
        db_path=db_path,
        apps_api=apps_api,
        k8s_collector=k8s,
        prometheus_collector=prom,
        loki_collector=loki,
        jaeger_collector=jaeger,
    )


def test_single_fastapi_entrypoint_and_frontend_serving(tmp_path: Path) -> None:
    assert main_app is app

    prev = get_sentinel_service()
    configure_sentinel_service(_make_unavailable_service(tmp_path / "ui.db"))
    try:
        client = TestClient(app, raise_server_exceptions=False)
        assert client.get("/api/v1/health").json() == {"status": "ok"}
        assert client.get("/").status_code == 200
        assert "SentinelOps" in client.get("/").text
        assert client.get("/api.js").status_code == 200
        assert "/api/v1" in client.get("/api.js").text
        assert client.get("/app.js").status_code == 200
        assert client.get("/styles.css").status_code == 200
    finally:
        configure_sentinel_service(prev)


def test_end_to_end_incident_workflow_and_restart_persistence(tmp_path: Path) -> None:
    db_file = tmp_path / "e2e.db"
    apps_api = Mock()
    before_obj = Mock()
    before_obj.spec.replicas = 1
    before_obj.status.ready_replicas = 0
    before_obj.status.available_replicas = 0
    before_obj.status.updated_replicas = 1

    after_obj = Mock()
    after_obj.spec.replicas = 3
    after_obj.status.ready_replicas = 3
    after_obj.status.available_replicas = 3
    after_obj.status.updated_replicas = 3
    apps_api.read_namespaced_deployment.side_effect = [
        before_obj,
        before_obj,
        before_obj,
        after_obj,
    ]

    prev = get_sentinel_service()
    service = _make_unavailable_service(db_file, apps_api=apps_api)
    configure_sentinel_service(service)

    try:
        client = TestClient(app, raise_server_exceptions=False)

        # 1. System health reports unavailable external integrations honestly
        health = client.get("/api/v1/system/health")
        assert health.status_code == 200
        assert health.json()["integrations"]["prometheus"]["available"] is False

        # 2. Investigate an OOMKilled incident with supplied observed evidence
        inv_resp = client.post(
            "/api/v1/incidents/investigate",
            json={
                "namespace": "production",
                "service": "checkout-api",
                "pod": "checkout-api-7d9f",
                "observed_evidence": [
                    {
                        "source": "kubernetes",
                        "evidence_type": "event",
                        "namespace": "production",
                        "resource": "checkout-api",
                        "data": {
                            "reason": "OOMKilled",
                            "message": "Container exited with code 137 (OOMKilled)",
                        },
                    },
                    {
                        "source": "prometheus",
                        "evidence_type": "metric",
                        "namespace": "production",
                        "resource": "checkout-api",
                        "data": {"metric_name": "memory_utilization", "value": 0.96},
                    },
                ],
            },
        )
        assert inv_resp.status_code == 201
        incident = inv_resp.json()
        inc_id = incident["incident_id"]
        assert incident["title"] == "OOMKilled"
        assert incident["is_demo"] is False
        assert incident["integrations_status"]["prometheus"]["available"] is False

        # 3. Verify all incident detail routes match contract
        assert len(client.get("/api/v1/incidents").json()) == 1
        assert client.get(f"/api/v1/incidents/{inc_id}").status_code == 200
        ev_list = client.get(f"/api/v1/incidents/{inc_id}/evidence").json()
        assert len(ev_list) == 2
        ev_ids = {e["evidence_id"] for e in ev_list}

        diag = client.get(f"/api/v1/incidents/{inc_id}/diagnosis").json()
        assert diag["diagnosis_status"] in {"probable", "confirmed", "deterministic_fallback"}
        assert set(diag["evidence_ids"]).issubset(ev_ids)
        assert len(diag["evidence_ids"]) >= 1

        timeline = client.get(f"/api/v1/incidents/{inc_id}/timeline").json()
        assert len(timeline) >= 1

        recs = client.get(f"/api/v1/incidents/{inc_id}/recommendations").json()
        assert len(recs) >= 1

        cf = client.post(f"/api/v1/incidents/{inc_id}/counterfactual", json={}).json()
        assert cf["selected_action_type"]

        # 4. Restart simulation: create fresh SentinelService pointing at SAME SQLite DB
        restarted_service = _make_unavailable_service(db_file, apps_api=apps_api)
        configure_sentinel_service(restarted_service)
        assert len(client.get("/api/v1/incidents").json()) == 1
        assert client.get(f"/api/v1/incidents/{inc_id}").json()["incident_id"] == inc_id

        # 5. Dry run passes without mutating deployment
        dry = client.post(
            "/api/v1/remediation/dry-run",
            json={
                "action_type": "scale",
                "resource_type": "deployment",
                "namespace": "production",
                "resource_name": "checkout-api",
                "parameters": {"replicas": 3},
            },
        )
        assert dry.status_code == 200
        assert dry.json()["dry_run"] is True
        assert dry.json()["success"] is True
        apps_api.patch_namespaced_deployment.assert_not_called()

        # 6. Execute without valid approval fails (404/403)
        unapproved = client.post(
            "/api/v1/remediation/execute",
            json={
                "approval_id": "APR-NONEXISTENT",
                "action_type": "scale",
                "resource_type": "deployment",
                "namespace": "production",
                "resource_name": "checkout-api",
                "parameters": {"replicas": 3},
            },
        )
        assert unapproved.status_code == 404

        # 7. Request approval -> Pending cannot execute -> Approve -> Execute -> Verify recovery
        apr = client.post(
            "/api/v1/remediation/approvals",
            json={
                "incident_id": inc_id,
                "action_type": "scale",
                "resource_type": "deployment",
                "namespace": "production",
                "resource_name": "checkout-api",
                "parameters": {"replicas": 3},
                "requested_by": "varsha",
                "reason": "Scale to absorb load",
            },
        )
        assert apr.status_code == 201
        apr_id = apr.json()["request_id"]

        pending_exec = client.post(
            "/api/v1/remediation/execute",
            json={
                "approval_id": apr_id,
                "action_type": "scale",
                "resource_type": "deployment",
                "namespace": "production",
                "resource_name": "checkout-api",
                "parameters": {"replicas": 3},
            },
        )
        assert pending_exec.status_code == 403

        decided = client.post(
            f"/api/v1/remediation/approvals/{apr_id}/decide",
            json={"decision": "approved", "decided_by": "sre-lead"},
        )
        assert decided.status_code == 200
        assert decided.json()["status"] == "approved"

        executed = client.post(
            "/api/v1/remediation/execute",
            json={
                "approval_id": apr_id,
                "action_type": "scale",
                "resource_type": "deployment",
                "namespace": "production",
                "resource_name": "checkout-api",
                "parameters": {"replicas": 3},
                "idempotency_key": "idem-001",
            },
        )
        assert executed.status_code == 200
        exec_body = executed.json()
        assert exec_body["success"] is True
        assert exec_body["verification"]["recovered"] is True
        assert exec_body["before_state"]["replicas"] == 1
        assert exec_body["after_state"]["replicas"] == 3
        apps_api.patch_namespaced_deployment.assert_called_once()

        # Idempotent replay does NOT patch a second time
        replay = client.post(
            "/api/v1/remediation/execute",
            json={
                "approval_id": apr_id,
                "action_type": "scale",
                "resource_type": "deployment",
                "namespace": "production",
                "resource_name": "checkout-api",
                "parameters": {"replicas": 3},
                "idempotency_key": "idem-001",
            },
        )
        assert replay.status_code == 200
        assert replay.json()["idempotent_replay"] is True
        apps_api.patch_namespaced_deployment.assert_called_once()

        # Incident status updated to resolved + audit history persisted
        assert client.get(f"/api/v1/incidents/{inc_id}").json()["status"] == "resolved"
        assert len(client.get("/api/v1/remediation/history").json()) >= 2

        # 8. Explicit demo load marks incidents clearly as is_demo=True
        demo_resp = client.post("/api/v1/demo/load")
        assert demo_resp.status_code == 200
        assert all(item["is_demo"] is True for item in demo_resp.json())
    finally:
        configure_sentinel_service(prev)


def test_v1_missing_incident_returns_404_and_invalid_body_returns_422(tmp_path: Path) -> None:
    prev = get_sentinel_service()
    configure_sentinel_service(_make_unavailable_service(tmp_path / "err.db"))
    try:
        client = TestClient(app, raise_server_exceptions=False)
        missing = client.get("/api/v1/incidents/does-not-exist")
        assert missing.status_code == 404
        assert missing.json()["error"] == "not_found"

        invalid = client.post("/api/v1/remediation/dry-run", json={"action_type": "scale"})
        assert invalid.status_code == 422
        assert invalid.json()["error"] == "validation_error"
    finally:
        configure_sentinel_service(prev)
