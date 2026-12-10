from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


class SQLiteWorkflowStore:
    """
    Persistent SQLite store for complete incident investigation workflows:
    incident metadata, timeline, correlated evidence, diagnosis, recommendations,
    similar historical incidents, counterfactual evaluations, and verification outcomes.
    """

    def __init__(self, database_path: str | Path) -> None:
        self.database_path = str(database_path)
        Path(self.database_path).parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.database_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _initialize(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS incident_workflows (
                    incident_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    severity TEXT NOT NULL,
                    status TEXT NOT NULL,
                    namespace TEXT,
                    resource TEXT,
                    service TEXT,
                    started_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    summary_json TEXT NOT NULL,
                    timeline_json TEXT NOT NULL,
                    evidence_json TEXT NOT NULL,
                    diagnosis_json TEXT NOT NULL,
                    recommendations_json TEXT NOT NULL,
                    similar_incidents_json TEXT NOT NULL,
                    counterfactuals_json TEXT NOT NULL,
                    telemetry_summary_json TEXT NOT NULL,
                    integrations_status_json TEXT NOT NULL,
                    verification_json TEXT
                )
                """
            )
            conn.commit()

    def save_record(self, record: dict[str, Any]) -> str:
        incident_id = record["incident_id"]
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO incident_workflows (
                    incident_id,
                    title,
                    severity,
                    status,
                    namespace,
                    resource,
                    service,
                    started_at,
                    updated_at,
                    summary_json,
                    timeline_json,
                    evidence_json,
                    diagnosis_json,
                    recommendations_json,
                    similar_incidents_json,
                    counterfactuals_json,
                    telemetry_summary_json,
                    integrations_status_json,
                    verification_json
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    incident_id,
                    record.get("title", "Kubernetes incident"),
                    record.get("severity", "medium"),
                    record.get("status", "active"),
                    record.get("namespace"),
                    record.get("resource"),
                    record.get("service"),
                    record.get("started_at", now),
                    now,
                    json.dumps(record.get("summary", {}), default=str),
                    json.dumps(record.get("timeline", []), default=str),
                    json.dumps(record.get("evidence", []), default=str),
                    json.dumps(record.get("diagnosis", {}), default=str),
                    json.dumps(record.get("recommendations", []), default=str),
                    json.dumps(record.get("similar_incidents", []), default=str),
                    json.dumps(record.get("counterfactuals", {}), default=str),
                    json.dumps(record.get("telemetry_summary", {}), default=str),
                    json.dumps(record.get("integrations_status", {}), default=str),
                    json.dumps(record["verification"], default=str)
                    if record.get("verification") is not None
                    else None,
                ),
            )
            conn.commit()
        return incident_id

    def get_record(self, incident_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM incident_workflows WHERE incident_id = ?",
                (incident_id,),
            ).fetchone()
        return self._row_to_dict(row) if row else None

    def list_records(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM incident_workflows ORDER BY started_at DESC"
            ).fetchall()
        return [self._row_to_dict(row) for row in rows]

    def update_status_and_verification(
        self,
        incident_id: str,
        *,
        status: str,
        verification: dict[str, Any] | None = None,
    ) -> bool:
        existing = self.get_record(incident_id)
        if existing is None:
            return False
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE incident_workflows
                SET status = ?,
                    updated_at = ?,
                    verification_json = COALESCE(?, verification_json)
                WHERE incident_id = ?
                """,
                (
                    status,
                    now,
                    json.dumps(verification, default=str)
                    if verification is not None
                    else None,
                    incident_id,
                ),
            )
            conn.commit()
        return True

    def delete_record(self, incident_id: str) -> bool:
        with self._connect() as conn:
            cur = conn.execute(
                "DELETE FROM incident_workflows WHERE incident_id = ?",
                (incident_id,),
            )
            conn.commit()
        return cur.rowcount > 0

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "incident_id": row["incident_id"],
            "title": row["title"],
            "severity": row["severity"],
            "status": row["status"],
            "namespace": row["namespace"],
            "resource": row["resource"],
            "service": row["service"],
            "started_at": row["started_at"],
            "updated_at": row["updated_at"],
            "summary": json.loads(row["summary_json"]),
            "timeline": json.loads(row["timeline_json"]),
            "evidence": json.loads(row["evidence_json"]),
            "diagnosis": json.loads(row["diagnosis_json"]),
            "recommendations": json.loads(row["recommendations_json"]),
            "similar_incidents": json.loads(row["similar_incidents_json"]),
            "counterfactuals": json.loads(row["counterfactuals_json"]),
            "telemetry_summary": json.loads(row["telemetry_summary_json"]),
            "integrations_status": json.loads(row["integrations_status_json"]),
            "verification": json.loads(row["verification_json"])
            if row["verification_json"]
            else None,
        }
