from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest

from remediation.actions import ActionType, RemediationAction, ResourceType
from remediation.executor import RemediationExecutor
from remediation.safety import SafetyPolicyProvider, is_valid_k8s_name
from storage.sqlite_approval_store import SQLiteApprovalStore


def test_k8s_name_validation_blocks_injection_and_invalid_names() -> None:
    assert is_valid_k8s_name("checkout-api") is True
    assert is_valid_k8s_name("default") is True
    assert is_valid_k8s_name("bad; rm -rf /") is False
    assert is_valid_k8s_name("UPPERCASE") is False
    assert is_valid_k8s_name("") is False


def test_safety_policy_blocks_protected_namespaces_and_unsafe_patches() -> None:
    policy = SafetyPolicyProvider(max_replicas=10)

    protected = RemediationAction(
        action_type=ActionType.RESTART,
        resource_type=ResourceType.DEPLOYMENT,
        namespace="kube-system",
        resource_name="coredns",
    )
    ok, msg = policy.evaluate(protected, "alice")
    assert ok is False
    assert "protected" in msg.lower()

    overscale = RemediationAction(
        action_type=ActionType.SCALE,
        resource_type=ResourceType.DEPLOYMENT,
        namespace="default",
        resource_name="web",
        parameters={"replicas": 100},
    )
    ok, msg = policy.evaluate(overscale, "alice")
    assert ok is False
    assert "between 0 and 10" in msg

    unsafe_patch = RemediationAction(
        action_type=ActionType.PATCH,
        resource_type=ResourceType.DEPLOYMENT,
        namespace="default",
        resource_name="web",
        parameters={"patch": {"spec": {"template": {"spec": {"hostNetwork": True}}}}},
    )
    ok, msg = policy.evaluate(unsafe_patch, "alice")
    assert ok is False
    assert "forbidden" in msg.lower()


def test_approval_store_enforces_hash_expiration_and_idempotency(tmp_path: Path) -> None:
    store = SQLiteApprovalStore(tmp_path / "approvals.db", default_ttl_seconds=600)

    req = store.create(
        incident_id="INC-1",
        action_type="scale",
        resource_type="deployment",
        namespace="default",
        resource_name="web",
        parameters={"replicas": 3},
        requested_by="alice",
    )
    # Pending request cannot execute
    with pytest.raises(PermissionError, match="not 'approved'"):
        store.validate_for_execution(
            request_id=req.request_id,
            action_type="scale",
            resource_type="deployment",
            namespace="default",
            resource_name="web",
            parameters={"replicas": 3},
        )

    store.decide(request_id=req.request_id, decision="approved", decided_by="bob")

    # Tampered parameters must be rejected
    with pytest.raises(PermissionError, match="does not match"):
        store.validate_for_execution(
            request_id=req.request_id,
            action_type="scale",
            resource_type="deployment",
            namespace="default",
            resource_name="web",
            parameters={"replicas": 9},
        )

    # Exact action validates cleanly
    validated = store.validate_for_execution(
        request_id=req.request_id,
        action_type="scale",
        resource_type="deployment",
        namespace="default",
        resource_name="web",
        parameters={"replicas": 3},
    )
    assert validated.status == "approved"

    # Expired request must be rejected
    expired_req = store.create(
        incident_id="INC-2",
        action_type="restart",
        resource_type="deployment",
        namespace="default",
        resource_name="web",
        parameters={},
        requested_by="alice",
        ttl_seconds=1,
    )
    store.decide(request_id=expired_req.request_id, decision="approved", decided_by="bob")
    # Force expires_at into the past
    with store._connect() as conn:
        conn.execute(
            "UPDATE remediation_approvals SET expires_at = ? WHERE request_id = ?",
            ((datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat(), expired_req.request_id),
        )
        conn.commit()

    with pytest.raises(PermissionError, match="expired"):
        store.validate_for_execution(
            request_id=expired_req.request_id,
            action_type="restart",
            resource_type="deployment",
            namespace="default",
            resource_name="web",
            parameters={},
        )


def test_executor_captures_before_and_after_state() -> None:
    apps_api = Mock()
    before_obj = Mock()
    before_obj.spec.replicas = 1
    before_obj.status.ready_replicas = 1
    before_obj.status.available_replicas = 1
    before_obj.status.updated_replicas = 1

    after_obj = Mock()
    after_obj.spec.replicas = 3
    after_obj.status.ready_replicas = 3
    after_obj.status.available_replicas = 3
    after_obj.status.updated_replicas = 3

    apps_api.read_namespaced_deployment.side_effect = [before_obj, after_obj]

    executor = RemediationExecutor(apps_api=apps_api)
    action = RemediationAction(
        action_type=ActionType.SCALE,
        resource_type=ResourceType.DEPLOYMENT,
        namespace="default",
        resource_name="web",
        parameters={"replicas": 3},
    )
    res = executor.execute(action, dry_run=False)
    assert res.success is True
    assert res.details["before_state"]["replicas"] == 1
    assert res.details["after_state"]["replicas"] == 3
    assert "--replicas=1" in res.details["rollback_guidance"]
