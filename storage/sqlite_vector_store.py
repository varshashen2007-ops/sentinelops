from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np

from embeddings.vector_store import VectorMatch, VectorRecord


class SQLiteVectorStore:
    """
    Persistent SQLite-backed vector store for incident embeddings.

    Stores JSON-encoded embedding vectors alongside metadata, dimensions,
    and embedding model identifier so stored and query vectors remain consistent
    across application restarts.
    """

    def __init__(
        self,
        database_path: str | Path,
        dimensions: int,
        embedding_model: str = "deterministic-hash-v1",
    ) -> None:
        if dimensions <= 0:
            raise ValueError("dimensions must be greater than zero")

        self.database_path = str(database_path)
        self.dimensions = dimensions
        self.embedding_model = embedding_model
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
                CREATE TABLE IF NOT EXISTS incident_vectors (
                    record_id TEXT PRIMARY KEY,
                    dimensions INTEGER NOT NULL,
                    embedding_model TEXT NOT NULL,
                    vector_json TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.commit()

    def add(
        self,
        record_id: str,
        vector: list[float],
        metadata: dict[str, Any] | None = None,
    ) -> None:
        self._validate_vector(vector)
        now = datetime.now(timezone.utc).isoformat()
        clean_metadata = dict(metadata or {})
        clean_metadata.setdefault("embedding_model", self.embedding_model)

        with self._connect() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO incident_vectors (
                    record_id,
                    dimensions,
                    embedding_model,
                    vector_json,
                    metadata_json,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    record_id,
                    self.dimensions,
                    self.embedding_model,
                    json.dumps([float(v) for v in vector]),
                    json.dumps(clean_metadata, default=str),
                    now,
                ),
            )
            conn.commit()

    def add_many(self, records: list[VectorRecord]) -> None:
        if not records:
            return
        now = datetime.now(timezone.utc).isoformat()
        rows = []
        for record in records:
            self._validate_vector(record.vector)
            clean_metadata = dict(record.metadata or {})
            clean_metadata.setdefault("embedding_model", self.embedding_model)
            rows.append(
                (
                    record.record_id,
                    self.dimensions,
                    self.embedding_model,
                    json.dumps([float(v) for v in record.vector]),
                    json.dumps(clean_metadata, default=str),
                    now,
                )
            )
        with self._connect() as conn:
            conn.executemany(
                """
                INSERT OR REPLACE INTO incident_vectors (
                    record_id,
                    dimensions,
                    embedding_model,
                    vector_json,
                    metadata_json,
                    updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            conn.commit()

    def search(
        self,
        query_vector: list[float],
        top_k: int = 5,
        metadata_filter: dict[str, Any] | None = None,
    ) -> list[VectorMatch]:
        self._validate_vector(query_vector)
        if top_k <= 0:
            raise ValueError("top_k must be greater than zero")

        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT record_id, dimensions, embedding_model, vector_json, metadata_json
                FROM incident_vectors
                """
            ).fetchall()

        if not rows:
            return []

        query = np.asarray(query_vector, dtype=np.float32)
        query_norm = float(np.linalg.norm(query))
        if query_norm == 0.0:
            return []

        matches: list[VectorMatch] = []
        for row in rows:
            if int(row["dimensions"]) != self.dimensions:
                continue
            if row["embedding_model"] != self.embedding_model:
                continue

            metadata = json.loads(row["metadata_json"])
            if metadata_filter and any(
                metadata.get(k) != v for k, v in metadata_filter.items()
            ):
                continue

            stored_vec = np.asarray(json.loads(row["vector_json"]), dtype=np.float32)
            stored_norm = float(np.linalg.norm(stored_vec))
            if stored_norm == 0.0:
                similarity = 0.0
            else:
                similarity = float(np.dot(query, stored_vec) / (query_norm * stored_norm))

            matches.append(
                VectorMatch(
                    record_id=row["record_id"],
                    similarity_score=round(similarity, 4),
                    metadata=metadata,
                )
            )

        matches.sort(key=lambda m: m.similarity_score, reverse=True)
        return matches[:top_k]

    def get(self, record_id: str) -> VectorRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT record_id, vector_json, metadata_json
                FROM incident_vectors
                WHERE record_id = ?
                """,
                (record_id,),
            ).fetchone()

        if row is None:
            return None

        return VectorRecord(
            record_id=row["record_id"],
            vector=json.loads(row["vector_json"]),
            metadata=json.loads(row["metadata_json"]),
        )

    def delete(self, record_ids: list[str]) -> None:
        if not record_ids:
            return
        with self._connect() as conn:
            conn.executemany(
                "DELETE FROM incident_vectors WHERE record_id = ?",
                [(rid,) for rid in record_ids],
            )
            conn.commit()

    def count(self) -> int:
        with self._connect() as conn:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM incident_vectors").fetchone()
        return int(row["cnt"]) if row else 0

    def clear(self) -> None:
        with self._connect() as conn:
            conn.execute("DELETE FROM incident_vectors")
            conn.commit()

    def _validate_vector(self, vector: list[float]) -> None:
        if not isinstance(vector, list):
            raise TypeError("vector must be a list")
        if len(vector) != self.dimensions:
            raise ValueError(
                f"expected vector with {self.dimensions} dimensions, got {len(vector)}"
            )
        if not all(isinstance(v, (int, float)) for v in vector):
            raise TypeError("vector values must be numeric")
