from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4


def compute_action_hash(
    *,
    action_type: str,
    resource_type: str,
    namespace: str,
    resource_name: str,
    parameters: dict[str, Any],
) -> str:
    """Compute a deterministic SHA-256 hash binding an approval to an exact action."""
    canonical = {
        "action_type": action_type.strip().lower(),
        "resource_type": resource_type.strip().lower(),
        "namespace": namespace.strip(),
        "resource_name": resource_name.strip(),
        "parameters": parameters or {},
    }
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass
class StoredApprovalRequest:
    request_id: str
    incident_id: str | None
    action_type: str
    resource_type: str
    namespace: str
    resource_name: str
    parameters: dict[str, Any]
    action_hash: str
    status: str
    requested_by: str
    requested_at: datetime
    expires_at: datetime
    decided_by: str | None = None
    decided_at: datetime | None = None
    reason: str | None = None
    idempotency_key: str | None = None
    executed_at: datetime | None = None
    execution_result: dict[str, Any] | None = None
    before_state: dict[str, Any] | None = None
    after_state: dict[str, Any] | None = None
    verification: dict[str, Any] | None = None

    def is_expired(self, now: datetime | None = None) -> bool:
        current = now or datetime.now(timezone.utc)
        return current > self.expires_at

    def to_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "incident_id": self.incident_id,
            "action_type": self.action_type,
            "resource_type": self.resource_type,
            "namespace": self.namespace,
            "resource_name": self.resource_name,
            "parameters": dict(self.parameters),
            "action_hash": self.action_hash,
            "status": "expired"
            if self.status in {"pending", "approved"} and self.is_expired()
            else self.status,
            "requested_by": self.requested_by,
            "requested_at": self.requested_at.isoformat(),
            "expires_at": self.expires_at.isoformat(),
            "decided_by": self.decided_by,
            "decided_at": self.decided_at.isoformat() if self.decided_at else None,
            "reason": self.reason,
            "idempotency_key": self.idempotency_key,
            "executed_at": self.executed_at.isoformat() if self.executed_at else None,
            "execution_result": self.execution_result,
            "before_state": self.before_state,
            "after_state": self.after_state,
            "verification": self.verification,
        }


class SQLiteApprovalStore:
    """Persistent SQLite storage for remediation approval requests & execution state."""

    def __init__(
        self,
        database_path: str | Path,
        default_ttl_seconds: int = 900,
    ) -> None:
        self.database_path = str(database_path)
        self.default_ttl_seconds = default_ttl_seconds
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
                CREATE TABLE IF NOT EXISTS remediation_approvals (
                    request_id TEXT PRIMARY KEY,
                    incident_id TEXT,
                    action_type TEXT NOT NULL,
                    resource_type TEXT NOT NULL,
                    namespace TEXT NOT NULL,
                    resource_name TEXT NOT NULL,
                    parameters_json TEXT NOT NULL,
                    action_hash TEXT NOT NULL,
                    status TEXT NOT NULL,
                    requested_by TEXT NOT NULL,
                    requested_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    decided_by TEXT,
                    decided_at TEXT,
                    reason TEXT,
                    idempotency_key TEXT UNIQUE,
                    executed_at TEXT,
                    execution_result_json TEXT,
                    before_state_json TEXT,
                    after_state_json TEXT,
                    verification_json TEXT
                )
                """
            )
            conn.commit()

    def create(
        self,
        *,
        incident_id: str | None,
        action_type: str,
        resource_type: str,
        namespace: str,
        resource_name: str,
        parameters: dict[str, Any],
        requested_by: str,
        reason: str | None = None,
        ttl_seconds: int | None = None,
        request_id: str | None = None,
    ) -> StoredApprovalRequest:
        now = datetime.now(timezone.utc)
        ttl = ttl_seconds if ttl_seconds is not None else self.default_ttl_seconds
        expires_at = now + timedelta(seconds=max(1, ttl))
        rid = request_id or f"APR-{uuid4().hex[:10].upper()}"
        action_hash = compute_action_hash(
            action_type=action_type,
            resource_type=resource_type,
            namespace=namespace,
            resource_name=resource_name,
            parameters=parameters,
        )

        record = StoredApprovalRequest(
            request_id=rid,
            incident_id=incident_id,
            action_type=action_type,
            resource_type=resource_type,
            namespace=namespace,
            resource_name=resource_name,
            parameters=dict(parameters),
            action_hash=action_hash,
            status="pending",
            requested_by=requested_by,
            requested_at=now,
            expires_at=expires_at,
            reason=reason,
        )

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO remediation_approvals (
                    request_id, incident_id, action_type, resource_type,
                    namespace, resource_name, parameters_json, action_hash,
                    status, requested_by, requested_at, expires_at, reason
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    record.request_id,
                    record.incident_id,
                    record.action_type,
                    record.resource_type,
                    record.namespace,
                    record.resource_name,
                    json.dumps(record.parameters),
                    record.action_hash,
                    record.status,
                    record.requested_by,
                    record.requested_at.isoformat(),
                    record.expires_at.isoformat(),
                    record.reason,
                ),
            )
            conn.commit()

        return record

    def get(self, request_id: str) -> StoredApprovalRequest | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM remediation_approvals WHERE request_id = ?",
                (request_id,),
            ).fetchone()
        return self._from_row(row) if row else None

    def get_by_idempotency_key(self, idempotency_key: str) -> StoredApprovalRequest | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM remediation_approvals WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
        return self._from_row(row) if row else None

    def list(self, incident_id: str | None = None) -> list[StoredApprovalRequest]:
        with self._connect() as conn:
            if incident_id:
                rows = conn.execute(
                    "SELECT * FROM remediation_approvals WHERE incident_id = ? ORDER BY requested_at DESC",
                    (incident_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM remediation_approvals ORDER BY requested_at DESC"
                ).fetchall()
        return [self._from_row(row) for row in rows]

    def decide(
        self,
        *,
        request_id: str,
        decision: str,
        decided_by: str,
        reason: str | None = None,
    ) -> StoredApprovalRequest:
        normalized = decision.strip().lower()
        if normalized not in {"approved", "rejected"}:
            raise ValueError("Decision must be 'approved' or 'rejected'.")
        if not decided_by or not decided_by.strip():
            raise ValueError("decided_by must not be empty.")

        record = self.get(request_id)
        if record is None:
            raise KeyError(f"Approval request '{request_id}' not found.")

        now = datetime.now(timezone.utc)
        if record.is_expired(now):
            self._update_status(request_id, "expired")
            raise ValueError(f"Approval request '{request_id}' has expired.")

        if record.status != "pending":
            raise ValueError(
                f"Approval request '{request_id}' is '{record.status}' and cannot be decided."
            )

        with self._connect() as conn:
            conn.execute(
                """
                UPDATE remediation_approvals
                SET status = ?, decided_by = ?, decided_at = ?, reason = ?
                WHERE request_id = ?
                """,
                (
                    normalized,
                    decided_by.strip(),
                    now.isoformat(),
                    reason,
                    request_id,
                ),
            )
            conn.commit()

        updated = self.get(request_id)
        assert updated is not None
        return updated

    def validate_for_execution(
        self,
        *,
        request_id: str,
        action_type: str,
        resource_type: str,
        namespace: str,
        resource_name: str,
        parameters: dict[str, Any],
    ) -> StoredApprovalRequest:
        record = self.get(request_id)
        if record is None:
            raise KeyError(f"Approval request '{request_id}' not found.")

        now = datetime.now(timezone.utc)
        if record.status in {"pending", "approved"} and record.is_expired(now):
            self._update_status(request_id, "expired")
            raise PermissionError(f"Approval request '{request_id}' has expired.")

        expected_hash = compute_action_hash(
            action_type=action_type,
            resource_type=resource_type,
            namespace=namespace,
            resource_name=resource_name,
            parameters=parameters,
        )
        if record.action_hash != expected_hash:
            raise PermissionError(
                "Approval does not match the exact action, target, or parameters."
            )

        if record.status == "executed":
            return record

        if record.status != "approved":
            raise PermissionError(
                f"Approval request '{request_id}' has status '{record.status}', not 'approved'."
            )

        return record

    def record_execution(
        self,
        *,
        request_id: str,
        execution_result: dict[str, Any],
        before_state: dict[str, Any] | None = None,
        after_state: dict[str, Any] | None = None,
        verification: dict[str, Any] | None = None,
        idempotency_key: str | None = None,
    ) -> StoredApprovalRequest:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.execute(
                """
                UPDATE remediation_approvals
                SET status = 'executed',
                    executed_at = ?,
                    idempotency_key = COALESCE(?, idempotency_key),
                    execution_result_json = ?,
                    before_state_json = ?,
                    after_state_json = ?,
                    verification_json = ?
                WHERE request_id = ?
                """,
                (
                    now,
                    idempotency_key,
                    json.dumps(execution_result, default=str),
                    json.dumps(before_state, default=str) if before_state is not None else None,
                    json.dumps(after_state, default=str) if after_state is not None else None,
                    json.dumps(verification, default=str) if verification is not None else None,
                    request_id,
                ),
            )
            conn.commit()
        updated = self.get(request_id)
        assert updated is not None
        return updated

    def _update_status(self, request_id: str, status: str) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE remediation_approvals SET status = ? WHERE request_id = ?",
                (status, request_id),
            )
            conn.commit()

    @staticmethod
    def _from_row(row: sqlite3.Row) -> StoredApprovalRequest:
        return StoredApprovalRequest(
            request_id=row["request_id"],
            incident_id=row["incident_id"],
            action_type=row["action_type"],
            resource_type=row["resource_type"],
            namespace=row["namespace"],
            resource_name=row["resource_name"],
            parameters=json.loads(row["parameters_json"]),
            action_hash=row["action_hash"],
            status=row["status"],
            requested_by=row["requested_by"],
            requested_at=datetime.fromisoformat(row["requested_at"]),
            expires_at=datetime.fromisoformat(row["expires_at"]),
            decided_by=row["decided_by"],
            decided_at=datetime.fromisoformat(row["decided_at"]) if row["decided_at"] else None,
            reason=row["reason"],
            idempotency_key=row["idempotency_key"],
            executed_at=datetime.fromisoformat(row["executed_at"]) if row["executed_at"] else None,
            execution_result=json.loads(row["execution_result_json"]) if row["execution_result_json"] else None,
            before_state=json.loads(row["before_state_json"]) if row["before_state_json"] else None,
            after_state=json.loads(row["after_state_json"]) if row["after_state_json"] else None,
            verification=json.loads(row["verification_json"]) if row["verification_json"] else None,
        )
