"""SQLite metadata plus ChromaDB vector memory and RRF hybrid retrieval."""

from __future__ import annotations

import json
import hashlib
import math
import re
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4
from .durability import TransactionConnection

from .chroma_index import CPUEmbedder, ChromaIndex
from .models import (
    AlertDecision,
    AgentMessage,
    ContextManifest,
    FeedbackEvent,
    FeedbackLabel,
    IncidentCandidate,
    IncidentState,
    MemoryKind,
    MemoryHit,
    OutboxEvent,
    RawItem,
    RetrievalSnapshot,
    RunState,
    SemanticChunk,
    ToolCall,
    ToolResult,
    TraceEvent,
    VerificationState,
)

RRF_K = 60


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat()


def _dt(value: str) -> datetime:
    result = datetime.fromisoformat(value)
    return result if result.tzinfo else result.replace(tzinfo=timezone.utc)


class MemoryStore:
    def __init__(self, db_path: Path, chroma_path: Path, embedding_model: str):
        db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.connection = sqlite3.connect(
            db_path, check_same_thread=False, factory=TransactionConnection, timeout=30
        )
        self.connection.row_factory = sqlite3.Row
        self.fts_available = True
        self._create_schema()
        self.connection.execute("PRAGMA journal_mode=WAL")
        try:
            self.embedder = CPUEmbedder(embedding_model)
            self.chroma = ChromaIndex(chroma_path, self.embedder)
            self._rehydrate_vector_index()
        except BaseException:
            try:
                if hasattr(self, 'chroma'):
                    self.chroma.close()
            finally:
                self.connection.close()
            raise

    def close(self) -> None:
        with self._lock:
            self.chroma.close()
            self.connection.close()

    @staticmethod
    def _batches(items: list[Any], size: int = 64):
        for index in range(0, len(items), size):
            yield items[index : index + size]

    def _rehydrate_vector_index(self) -> None:
        """Rebuild a newly namespaced Chroma index from SQLite source data.

        SQLite is intentionally the source of truth. This makes an embedding
        model/dimension change recoverable without deleting old vector files or
        silently losing historical incidents.
        """
        if not self.chroma.is_empty():
            return
        with self._lock:
            chunk_rows = self.connection.execute(
                "SELECT payload_json FROM chunks ORDER BY chunk_id"
            ).fetchall()
            incident_rows = self.connection.execute(
                "SELECT payload_json, summary FROM incidents ORDER BY created_at"
            ).fetchall()
            knowledge_rows = self.connection.execute(
                """SELECT knowledge_id, product, text, knowledge_type
                FROM knowledge_items ORDER BY created_at"""
            ).fetchall()
        chunks = [
            SemanticChunk.model_validate_json(row["payload_json"]) for row in chunk_rows
        ]
        incidents = [
            (AlertDecision.model_validate_json(row["payload_json"]), row["summary"])
            for row in incident_rows
        ]
        knowledge = [dict(row) for row in knowledge_rows]
        for batch in self._batches(chunks):
            self.chroma.upsert_chunks(batch)
        for decision, summary in incidents:
            self.chroma.upsert_incident(decision, summary)
        for item in knowledge:
            self.chroma.upsert_knowledge(
                item["knowledge_id"],
                item["product"],
                item["text"],
                item["knowledge_type"],
            )

    def _create_schema(self) -> None:
        with self._lock:
            self.connection.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS raw_items (
                    id TEXT PRIMARY KEY, product TEXT NOT NULL, source TEXT NOT NULL,
                    created_at TEXT NOT NULL, version TEXT NOT NULL, rating REAL,
                    text TEXT NOT NULL, url TEXT NOT NULL, is_competitor INTEGER NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS chunks (
                    chunk_id TEXT PRIMARY KEY, raw_item_ids_json TEXT NOT NULL,
                    product TEXT NOT NULL, text TEXT NOT NULL, token_count INTEGER NOT NULL,
                    payload_json TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS candidates (
                    candidate_id TEXT PRIMARY KEY, payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS incidents (
                    decision_id TEXT PRIMARY KEY, candidate_id TEXT NOT NULL,
                    product TEXT NOT NULL, severity TEXT NOT NULL, summary TEXT NOT NULL,
                    fingerprint TEXT NOT NULL, payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_incident_fingerprint
                ON incidents(fingerprint);
                CREATE TABLE IF NOT EXISTS evidence_links (
                    decision_id TEXT NOT NULL, evidence_id TEXT NOT NULL,
                    PRIMARY KEY(decision_id, evidence_id)
                );
                CREATE TABLE IF NOT EXISTS feedback (
                    feedback_id TEXT PRIMARY KEY, decision_id TEXT NOT NULL,
                    label TEXT NOT NULL, reward REAL NOT NULL, payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_feedback_decision_created
                ON feedback(decision_id, created_at);
                CREATE TABLE IF NOT EXISTS current_feedback (
                    decision_id TEXT PRIMARY KEY, feedback_id TEXT NOT NULL UNIQUE,
                    label TEXT NOT NULL, reward REAL NOT NULL, payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY(feedback_id) REFERENCES feedback(feedback_id)
                );
                CREATE TABLE IF NOT EXISTS traces (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, trace_id TEXT NOT NULL,
                    stage TEXT NOT NULL, status TEXT NOT NULL, payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS agent_messages (
                    message_id TEXT PRIMARY KEY, correlation_id TEXT, trace_id TEXT NOT NULL,
                    batch_id TEXT NOT NULL, sender TEXT NOT NULL, recipient TEXT NOT NULL,
                    message_type TEXT NOT NULL, status TEXT NOT NULL,
                    payload_json TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS alerts (
                    fingerprint TEXT PRIMARY KEY, decision_id TEXT NOT NULL,
                    status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                    last_error TEXT NOT NULL DEFAULT '', payload_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS policy_state (
                    name TEXT PRIMARY KEY, payload_json TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS runs (
                    batch_id TEXT PRIMARY KEY, trace_id TEXT NOT NULL,
                    state TEXT NOT NULL, config_json TEXT NOT NULL DEFAULT '{}',
                    last_error TEXT NOT NULL DEFAULT '', retry_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS run_state_transitions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id TEXT NOT NULL,
                    from_state TEXT, to_state TEXT NOT NULL, trigger_id TEXT NOT NULL DEFAULT '',
                    reason TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS run_items (
                    batch_id TEXT NOT NULL, raw_item_id TEXT NOT NULL,
                    PRIMARY KEY(batch_id, raw_item_id)
                );
                CREATE TABLE IF NOT EXISTS incident_states (
                    candidate_id TEXT PRIMARY KEY, batch_id TEXT NOT NULL,
                    state TEXT NOT NULL, reason TEXT NOT NULL DEFAULT '', updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS outbox_events (
                    event_id TEXT PRIMARY KEY, event_type TEXT NOT NULL,
                    aggregate_id TEXT NOT NULL, idempotency_key TEXT NOT NULL UNIQUE,
                    payload_json TEXT NOT NULL, status TEXT NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT NOT NULL DEFAULT '',
                    available_at TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS tool_calls (
                    tool_call_id TEXT PRIMARY KEY, trace_id TEXT NOT NULL,
                    batch_id TEXT NOT NULL, agent TEXT NOT NULL, tool_name TEXT NOT NULL,
                    status TEXT NOT NULL, call_json TEXT NOT NULL, result_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS retrieval_snapshots (
                    snapshot_id TEXT PRIMARY KEY, trace_id TEXT NOT NULL,
                    batch_id TEXT NOT NULL, query TEXT NOT NULL, product TEXT NOT NULL,
                    payload_json TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS context_manifests (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, trace_id TEXT NOT NULL,
                    payload_json TEXT NOT NULL, created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS memory_records (
                    document_id TEXT PRIMARY KEY, memory_kind TEXT NOT NULL,
                    verification_state TEXT NOT NULL, source TEXT NOT NULL DEFAULT '',
                    expires_at TEXT, updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS knowledge_items (
                    knowledge_id TEXT PRIMARY KEY, product TEXT NOT NULL,
                    knowledge_type TEXT NOT NULL, text TEXT NOT NULL,
                    payload_json TEXT NOT NULL, created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )
            try:
                self.connection.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS raw_items_fts "
                    "USING fts5(id UNINDEXED, product UNINDEXED, text, tokenize='unicode61')"
                )
                self.connection.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS incidents_fts "
                    "USING fts5(id UNINDEXED, product UNINDEXED, text, tokenize='unicode61')"
                )
                self.connection.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS knowledge_fts "
                    "USING fts5(id UNINDEXED, product UNINDEXED, text, tokenize='unicode61')"
                )
            except sqlite3.OperationalError:
                self.fts_available = False
            # Upgrade older databases without discarding their append-only audit log.
            # The newest historic row becomes the single active feedback per decision.
            self.connection.execute(
                """INSERT OR IGNORE INTO current_feedback
                (decision_id, feedback_id, label, reward, payload_json, updated_at)
                SELECT f.decision_id, f.feedback_id, f.label, f.reward,
                       f.payload_json, f.created_at
                FROM feedback f
                WHERE NOT EXISTS (
                    SELECT 1 FROM feedback newer
                    WHERE newer.decision_id=f.decision_id AND (
                        newer.created_at > f.created_at OR
                        (newer.created_at=f.created_at AND newer.feedback_id > f.feedback_id)
                    )
                )"""
            )
            self.connection.commit()

    def save_raw_items(self, items: list[RawItem]) -> None:
        for item in items:
            existing = self.get_raw_items([item.id])
            if existing and any(
                getattr(existing[0], name) != getattr(item, name)
                for name in ("text", "product", "version", "source", "created_at")
            ):
                raise ValueError(f"immutable evidence conflict: {item.id}")
        with self._lock:
            for item in items:
                self.connection.execute(
                    """
                    INSERT INTO raw_items
                    (id, product, source, created_at, version, rating, text, url,
                     is_competitor, payload_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET product=excluded.product,
                      source=excluded.source, created_at=excluded.created_at,
                      version=excluded.version, rating=excluded.rating, text=excluded.text,
                      url=excluded.url, is_competitor=excluded.is_competitor,
                      payload_json=excluded.payload_json
                    """,
                    (
                        item.id,
                        item.product,
                        item.source.value,
                        _iso(item.created_at),
                        item.version,
                        item.rating,
                        item.text,
                        item.url,
                        int(item.is_competitor),
                        item.model_dump_json(),
                    ),
                )
                if self.fts_available:
                    self.connection.execute(
                        "DELETE FROM raw_items_fts WHERE id=?", (item.id,)
                    )
                    self.connection.execute(
                        "INSERT INTO raw_items_fts(id, product, text) VALUES (?, ?, ?)",
                        (item.id, item.product, item.text),
                    )
                self.connection.execute(
                    """INSERT INTO memory_records
                    (document_id, memory_kind, verification_state, source, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(document_id) DO UPDATE SET
                      memory_kind=CASE WHEN memory_records.verification_state='verified'
                        THEN memory_records.memory_kind ELSE excluded.memory_kind END,
                      verification_state=CASE WHEN memory_records.verification_state='verified'
                        THEN memory_records.verification_state ELSE excluded.verification_state END,
                      source=excluded.source, updated_at=excluded.updated_at""",
                    (
                        f"raw:{item.id}",
                        MemoryKind.SHORT_TERM.value,
                        VerificationState.UNVERIFIED.value,
                        item.source.value,
                        _iso(datetime.now(timezone.utc)),
                    ),
                )
            self.connection.commit()

    def save_chunks(self, chunks: list[SemanticChunk]) -> None:
        with self._lock:
            self.connection.executemany(
                """INSERT OR REPLACE INTO chunks
                (chunk_id, raw_item_ids_json, product, text, token_count, payload_json)
                VALUES (?, ?, ?, ?, ?, ?)""",
                [
                    (
                        item.chunk_id,
                        json.dumps(item.raw_item_ids, ensure_ascii=False),
                        item.product,
                        item.text,
                        item.token_count,
                        item.model_dump_json(),
                    )
                    for item in chunks
                ],
            )
            self.connection.commit()
            self.chroma.upsert_chunks(chunks)

    def save_knowledge(
        self,
        knowledge_id: str,
        *,
        product: str,
        text: str,
        knowledge_type: str = "known_bug",
        verified: bool = True,
    ) -> None:
        """Write stable product knowledge through an explicit verification gate."""
        now = _iso(datetime.now(timezone.utc))
        payload = {
            "knowledge_id": knowledge_id,
            "product": product,
            "knowledge_type": knowledge_type,
            "text": text,
            "verified": verified,
        }
        with self._lock:
            self.connection.execute(
                """INSERT OR REPLACE INTO knowledge_items
                (knowledge_id, product, knowledge_type, text, payload_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?,
                  COALESCE((SELECT created_at FROM knowledge_items WHERE knowledge_id=?), ?), ?)""",
                (
                    knowledge_id,
                    product,
                    knowledge_type,
                    text,
                    json.dumps(payload, ensure_ascii=False),
                    knowledge_id,
                    now,
                    now,
                ),
            )
            if self.fts_available:
                self.connection.execute(
                    "DELETE FROM knowledge_fts WHERE id=?", (knowledge_id,)
                )
                self.connection.execute(
                    "INSERT INTO knowledge_fts(id, product, text) VALUES (?, ?, ?)",
                    (knowledge_id, product, text),
                )
            self.connection.execute(
                """INSERT OR REPLACE INTO memory_records
                (document_id, memory_kind, verification_state, source, updated_at)
                VALUES (?, ?, ?, ?, ?)""",
                (
                    f"knowledge:{knowledge_id}",
                    MemoryKind.SEMANTIC.value,
                    (
                        VerificationState.VERIFIED.value
                        if verified
                        else VerificationState.UNVERIFIED.value
                    ),
                    knowledge_type,
                    now,
                ),
            )
            self.connection.commit()
        self.chroma.upsert_knowledge(knowledge_id, product, text, knowledge_type)

    def get_raw_items(self, ids: list[str]) -> list[RawItem]:
        if not ids:
            return []
        with self._lock:
            placeholders = ",".join("?" for _ in ids)
            rows = self.connection.execute(
                f"SELECT payload_json FROM raw_items WHERE id IN ({placeholders})", ids
            ).fetchall()
        items = [RawItem.model_validate_json(row["payload_json"]) for row in rows]
        by_id = {item.id: item for item in items}
        return [by_id[item_id] for item_id in ids if item_id in by_id]

    def list_raw_items(self) -> list[RawItem]:
        with self._lock:
            rows = self.connection.execute(
                "SELECT payload_json FROM raw_items ORDER BY created_at"
            ).fetchall()
        return [RawItem.model_validate_json(row["payload_json"]) for row in rows]

    def save_candidate(self, candidate: IncidentCandidate) -> None:
        with self._lock:
            self.connection.execute(
                "INSERT OR REPLACE INTO candidates(candidate_id, payload_json, created_at) "
                "VALUES (?, ?, ?)",
                (
                    candidate.candidate_id,
                    candidate.model_dump_json(),
                    _iso(candidate.last_seen),
                ),
            )
            self.connection.commit()

    def get_candidate(self, candidate_id: str) -> IncidentCandidate | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT payload_json FROM candidates WHERE candidate_id=?",
                (candidate_id,),
            ).fetchone()
        return (
            IncidentCandidate.model_validate_json(row["payload_json"]) if row else None
        )

    def save_decision(self, decision: AlertDecision, summary: str) -> bool:
        with self._lock:
            if self.decision_exists(decision.fingerprint):
                return False
            self.connection.execute(
                """INSERT INTO incidents
                (decision_id, candidate_id, product, severity, summary, fingerprint,
                 payload_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    decision.decision_id,
                    decision.candidate_id,
                    decision.product,
                    decision.severity.value,
                    summary,
                    decision.fingerprint,
                    decision.model_dump_json(),
                    _iso(decision.created_at),
                ),
            )
            self.connection.executemany(
                "INSERT OR IGNORE INTO evidence_links(decision_id, evidence_id) VALUES (?, ?)",
                [
                    (decision.decision_id, evidence_id)
                    for evidence_id in decision.evidence_ids
                ],
            )
            if self.fts_available:
                self.connection.execute(
                    "INSERT INTO incidents_fts(id, product, text) VALUES (?, ?, ?)",
                    (decision.decision_id, decision.product, summary),
                )
            self.connection.execute(
                """INSERT OR REPLACE INTO memory_records
                (document_id, memory_kind, verification_state, source, updated_at)
                VALUES (?, ?, ?, ?, ?)""",
                (
                    f"incident:{decision.decision_id}",
                    MemoryKind.SHORT_TERM.value,
                    VerificationState.INFERRED.value,
                    "agent_decision",
                    _iso(datetime.now(timezone.utc)),
                ),
            )
            self.connection.commit()
            self.chroma.upsert_incident(decision, summary)
            return True

    def list_decisions(self, limit: int = 100) -> list[AlertDecision]:
        with self._lock:
            rows = self.connection.execute(
                "SELECT payload_json FROM incidents ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        return [AlertDecision.model_validate_json(row["payload_json"]) for row in rows]

    def get_decision(self, decision_id: str) -> AlertDecision | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT payload_json FROM incidents WHERE decision_id=?",
                (decision_id,),
            ).fetchone()
        return AlertDecision.model_validate_json(row["payload_json"]) if row else None

    def episode_fingerprint(self, base: str, first_seen: datetime) -> str:
        """Reuse an episode until explicitly resolved; never erase past history.

        The successor derives from the resolution feedback, so reruns of the
        same new episode still deduplicate. Old/window-overlapping evidence
        cannot reopen a resolved episode.
        """
        current = base
        with self._lock:
            for _ in range(100):
                row = self.connection.execute(
                    "SELECT decision_id FROM incidents WHERE fingerprint=?", (current,)
                ).fetchone()
                if row is None:
                    return current
                feedback = self.get_current_feedback(row["decision_id"])
                if not feedback or feedback.label != FeedbackLabel.RESOLVED or first_seen <= feedback.created_at:
                    return current
                current = hashlib.sha256(
                    f"{current}|after-resolution|{feedback.feedback_id}".encode()
                ).hexdigest()[:24]
        raise ValueError("incident episode chain exceeds safe limit; manual review required")

    def decision_exists(self, fingerprint: str) -> bool:
        with self._lock:
            return (
                self.connection.execute(
                    "SELECT 1 FROM incidents WHERE fingerprint=?", (fingerprint,)
                ).fetchone()
                is not None
            )

    def get_current_feedback(self, decision_id: str) -> FeedbackEvent | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT payload_json FROM current_feedback WHERE decision_id=?",
                (decision_id,),
            ).fetchone()
        return FeedbackEvent.model_validate_json(row["payload_json"]) if row else None

    def list_feedback_history(self, decision_id: str) -> list[FeedbackEvent]:
        with self._lock:
            rows = self.connection.execute(
                """SELECT payload_json FROM feedback WHERE decision_id=?
                ORDER BY created_at DESC, feedback_id DESC""",
                (decision_id,),
            ).fetchall()
        return [FeedbackEvent.model_validate_json(row["payload_json"]) for row in rows]

    def list_current_feedback(self) -> list[FeedbackEvent]:
        with self._lock:
            rows = self.connection.execute(
                "SELECT payload_json FROM current_feedback ORDER BY updated_at"
            ).fetchall()
        return [FeedbackEvent.model_validate_json(row["payload_json"]) for row in rows]

    def save_feedback(
        self, feedback: FeedbackEvent
    ) -> tuple[FeedbackEvent | None, bool]:
        """Append an audit event and atomically replace the active annotation.

        Returns ``(previous, changed)``. Re-submitting the active label is
        idempotent and does not create another history row.
        """
        with self._lock:
            row = self.connection.execute(
                "SELECT payload_json FROM current_feedback WHERE decision_id=?",
                (feedback.decision_id,),
            ).fetchone()
            previous = (
                FeedbackEvent.model_validate_json(row["payload_json"]) if row else None
            )
            if previous and previous.label == feedback.label:
                return previous, False
            self.connection.execute(
                """INSERT INTO feedback
                (feedback_id, decision_id, label, reward, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    feedback.feedback_id,
                    feedback.decision_id,
                    feedback.label.value,
                    feedback.reward,
                    feedback.model_dump_json(),
                    _iso(feedback.created_at),
                ),
            )
            self.connection.execute(
                """INSERT INTO current_feedback
                (decision_id, feedback_id, label, reward, payload_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(decision_id) DO UPDATE SET
                  feedback_id=excluded.feedback_id, label=excluded.label,
                  reward=excluded.reward, payload_json=excluded.payload_json,
                  updated_at=excluded.updated_at""",
                (
                    feedback.decision_id,
                    feedback.feedback_id,
                    feedback.label.value,
                    feedback.reward,
                    feedback.model_dump_json(),
                    _iso(feedback.created_at),
                ),
            )
            if feedback.label in {FeedbackLabel.VALID, FeedbackLabel.RESOLVED}:
                self.connection.execute(
                    """UPDATE memory_records SET memory_kind=?, verification_state=?,
                    updated_at=? WHERE document_id=?""",
                    (
                        MemoryKind.LONG_TERM.value,
                        VerificationState.VERIFIED.value,
                        _iso(datetime.now(timezone.utc)),
                        f"incident:{feedback.decision_id}",
                    ),
                )
            elif feedback.label in {
                FeedbackLabel.FALSE_POSITIVE,
                FeedbackLabel.DUPLICATE,
            }:
                self.connection.execute(
                    """UPDATE memory_records SET memory_kind=?, verification_state=?, updated_at=?
                    WHERE document_id=?""",
                    (
                        MemoryKind.SHORT_TERM.value,
                        VerificationState.REJECTED.value,
                        _iso(datetime.now(timezone.utc)),
                        f"incident:{feedback.decision_id}",
                    ),
                )
            else:
                # A severity correction is not an endorsement. In particular it
                # must undo a previous VALID feedback's verified long-term state.
                self.connection.execute(
                    """UPDATE memory_records SET memory_kind=?, verification_state=?,
                    updated_at=? WHERE document_id=?""",
                    (
                        MemoryKind.SHORT_TERM.value,
                        VerificationState.INFERRED.value,
                        _iso(datetime.now(timezone.utc)),
                        f"incident:{feedback.decision_id}",
                    ),
                )
            self.connection.commit()
            return previous, True

    def create_run(
        self, batch_id: str, trace_id: str, config: dict[str, Any] | None = None
    ) -> None:
        """Create a durable workflow record without resetting an existing run."""
        now = _iso(datetime.now(timezone.utc))
        with self._lock:
            cursor = self.connection.execute(
                """INSERT OR IGNORE INTO runs
                (batch_id, trace_id, state, config_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)""",
                (
                    batch_id,
                    trace_id,
                    RunState.CREATED.value,
                    json.dumps(config or {}, ensure_ascii=False),
                    now,
                    now,
                ),
            )
            if cursor.rowcount:
                self.connection.execute(
                    """INSERT INTO run_state_transitions
                    (batch_id, from_state, to_state, reason, created_at)
                    VALUES (?, NULL, ?, 'run created', ?)""",
                    (batch_id, RunState.CREATED.value, now),
                )
            self.connection.commit()

    def get_run_state(self, batch_id: str) -> RunState | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT state FROM runs WHERE batch_id=?", (batch_id,)
            ).fetchone()
        return RunState(row["state"]) if row else None

    def link_run_items(self, batch_id: str, items: list[RawItem]) -> None:
        with self._lock:
            self.connection.executemany(
                "INSERT OR IGNORE INTO run_items(batch_id, raw_item_id) VALUES (?, ?)",
                [(batch_id, item.id) for item in items],
            )
            self.connection.commit()

    def load_run(self, batch_id: str) -> tuple[list[RawItem], dict[str, Any]]:
        with self._lock:
            run = self.connection.execute(
                "SELECT config_json FROM runs WHERE batch_id=?", (batch_id,)
            ).fetchone()
            rows = self.connection.execute(
                """SELECT r.payload_json FROM run_items ri
                JOIN raw_items r ON r.id=ri.raw_item_id WHERE ri.batch_id=?
                ORDER BY r.created_at""",
                (batch_id,),
            ).fetchall()
        if not run:
            raise KeyError(f"unknown run {batch_id}")
        return (
            [RawItem.model_validate_json(row["payload_json"]) for row in rows],
            json.loads(run["config_json"]),
        )

    def transition_run(
        self,
        batch_id: str,
        from_state: RunState,
        to_state: RunState,
        *,
        trigger_id: str = "",
        reason: str = "",
    ) -> bool:
        """Compare-and-swap a state so duplicate workers cannot advance twice."""
        now = _iso(datetime.now(timezone.utc))
        with self._lock:
            cursor = self.connection.execute(
                """UPDATE runs SET state=?, updated_at=?, last_error=?
                WHERE batch_id=? AND state=?""",
                (
                    to_state.value,
                    now,
                    (
                        reason
                        if to_state in {RunState.FAILED, RunState.RETRY_WAIT}
                        else ""
                    ),
                    batch_id,
                    from_state.value,
                ),
            )
            if cursor.rowcount != 1:
                return False
            self.connection.execute(
                """INSERT INTO run_state_transitions
                (batch_id, from_state, to_state, trigger_id, reason, created_at)
                VALUES (?, ?, ?, ?, ?, ?)""",
                (batch_id, from_state.value, to_state.value, trigger_id, reason, now),
            )
            self.connection.commit()
            return True

    def list_recoverable_runs(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.connection.execute(
                "SELECT * FROM runs WHERE state NOT IN (?, ?) ORDER BY updated_at",
                (RunState.COMPLETED.value, RunState.FAILED.value),
            ).fetchall()
        return [dict(row) for row in rows]

    def set_incident_state(
        self, candidate_id: str, batch_id: str, state: IncidentState, reason: str = ""
    ) -> None:
        with self._lock:
            self.connection.execute(
                """INSERT INTO incident_states(candidate_id, batch_id, state, reason, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(candidate_id) DO UPDATE SET state=excluded.state,
                  reason=excluded.reason, updated_at=excluded.updated_at""",
                (
                    candidate_id,
                    batch_id,
                    state.value,
                    reason,
                    _iso(datetime.now(timezone.utc)),
                ),
            )
            self.connection.commit()

    def incident_batch(self, candidate_id: str) -> str | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT batch_id FROM incident_states WHERE candidate_id=?",
                (candidate_id,),
            ).fetchone()
        return row["batch_id"] if row else None

    def get_incident_state(self, candidate_id: str) -> IncidentState | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT state FROM incident_states WHERE candidate_id=?",
                (candidate_id,),
            ).fetchone()
        return IncidentState(row["state"]) if row else None

    def pending_review_count(self, batch_id: str) -> int:
        with self._lock:
            row = self.connection.execute(
                "SELECT COUNT(*) count FROM incident_states WHERE batch_id=? AND state=?",
                (batch_id, IncidentState.HUMAN_REVIEW.value),
            ).fetchone()
        return int(row["count"])

    def enqueue_outbox(self, event: OutboxEvent) -> bool:
        with self._lock:
            cursor = self.connection.execute(
                """INSERT OR IGNORE INTO outbox_events
                (event_id, event_type, aggregate_id, idempotency_key, payload_json,
                 status, attempts, last_error, available_at, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    event.event_id,
                    event.event_type,
                    event.aggregate_id,
                    event.idempotency_key,
                    json.dumps(event.payload, ensure_ascii=False),
                    event.status,
                    event.attempts,
                    event.last_error,
                    _iso(event.available_at),
                    _iso(event.created_at),
                    _iso(event.updated_at),
                ),
            )
            if cursor.rowcount == 0 and event.status == "pending":
                self.connection.execute(
                    "UPDATE outbox_events SET status='pending',payload_json=?,aggregate_id=?,attempts=0,last_error='' WHERE idempotency_key=? AND (status='preview' OR (status='failed' AND last_error='cancelled by human feedback'))",
                    (
                        json.dumps(event.payload, ensure_ascii=False),
                        event.aggregate_id,
                        event.idempotency_key,
                    ),
                )
            self.connection.commit()
            return cursor.rowcount == 1

    def update_outbox(
        self, event_id: str, *, status: str, attempts: int, last_error: str = ""
    ) -> None:
        with self._lock:
            self.connection.execute(
                """UPDATE outbox_events SET status=?, attempts=?, last_error=?, updated_at=?
                WHERE event_id=?""",
                (
                    status,
                    attempts,
                    last_error,
                    _iso(datetime.now(timezone.utc)),
                    event_id,
                ),
            )
            self.connection.commit()

    def list_outbox(
        self, statuses: tuple[str, ...] = ("pending", "retry_wait"), limit: int = 100
    ) -> list[OutboxEvent]:
        placeholders = ",".join("?" for _ in statuses)
        with self._lock:
            rows = self.connection.execute(
                f"SELECT * FROM outbox_events WHERE status IN ({placeholders}) "
                "AND available_at<=? ORDER BY created_at LIMIT ?",
                [*statuses, _iso(datetime.now(timezone.utc)), limit],
            ).fetchall()
        return [
            OutboxEvent(
                event_id=row["event_id"],
                event_type=row["event_type"],
                aggregate_id=row["aggregate_id"],
                idempotency_key=row["idempotency_key"],
                payload=json.loads(row["payload_json"]),
                status=row["status"],
                attempts=row["attempts"],
                last_error=row["last_error"],
                available_at=_dt(row["available_at"]),
                created_at=_dt(row["created_at"]),
                updated_at=_dt(row["updated_at"]),
            )
            for row in rows
        ]

    def save_tool_execution(self, call: ToolCall, result: ToolResult) -> None:
        with self._lock:
            self.connection.execute(
                """INSERT OR REPLACE INTO tool_calls
                (tool_call_id, trace_id, batch_id, agent, tool_name, status,
                 call_json, result_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    call.tool_call_id,
                    call.trace_id,
                    call.batch_id,
                    call.agent.value,
                    call.tool_name,
                    result.status,
                    call.model_dump_json(),
                    result.model_dump_json(),
                    _iso(result.created_at),
                ),
            )
            self.connection.commit()

    def save_context_manifest(self, manifest: ContextManifest) -> None:
        with self._lock:
            self.connection.execute(
                "INSERT INTO context_manifests(trace_id, payload_json, created_at) VALUES (?, ?, ?)",
                (
                    manifest.trace_id,
                    manifest.model_dump_json(),
                    _iso(manifest.created_at),
                ),
            )
            self.connection.commit()

    def save_retrieval_snapshot(self, snapshot: RetrievalSnapshot) -> None:
        with self._lock:
            self.connection.execute(
                """INSERT OR REPLACE INTO retrieval_snapshots
                (snapshot_id, trace_id, batch_id, query, product, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    snapshot.snapshot_id,
                    snapshot.trace_id,
                    snapshot.batch_id,
                    snapshot.query,
                    snapshot.product,
                    snapshot.model_dump_json(),
                    _iso(snapshot.created_at),
                ),
            )
            self.connection.commit()

    def audit_chain(self, batch_id: str, candidate_id: str = "") -> dict[str, Any]:
        """Return the correlated message/tool/retrieval/context/model audit chain."""
        with self._lock:
            messages = self.connection.execute(
                """SELECT payload_json, status FROM agent_messages
                WHERE batch_id=? ORDER BY created_at""",
                (batch_id,),
            ).fetchall()
            tools = self.connection.execute(
                """SELECT call_json, result_json FROM tool_calls
                WHERE batch_id=? ORDER BY created_at""",
                (batch_id,),
            ).fetchall()
            retrievals = self.connection.execute(
                """SELECT payload_json FROM retrieval_snapshots
                WHERE batch_id=? ORDER BY created_at""",
                (batch_id,),
            ).fetchall()
            manifests = self.connection.execute(
                "SELECT payload_json FROM context_manifests ORDER BY id"
            ).fetchall()
            traces = self.connection.execute(
                """SELECT payload_json FROM traces
                WHERE json_extract(payload_json, '$.batch_id')=? ORDER BY id""",
                (batch_id,),
            ).fetchall()
            decisions = (
                self.connection.execute(
                    """SELECT payload_json FROM incidents
                WHERE candidate_id=? ORDER BY created_at""",
                    (candidate_id,),
                ).fetchall()
                if candidate_id
                else []
            )
        manifest_payloads = [json.loads(row["payload_json"]) for row in manifests]
        candidate = self.get_candidate(candidate_id) if candidate_id else None
        evidence_ids = set(candidate.evidence_ids) if candidate else set()
        manifest_payloads = [
            item
            for item in manifest_payloads
            if item.get("batch_id") == batch_id
            and (
                not candidate_id
                or item.get("candidate_id") == candidate_id
                or (
                    item.get("agent") == "triage"
                    and bool(evidence_ids & set(item.get("included_evidence_ids", [])))
                )
            )
        ]
        invocation_ids = {
            item.get("invocation_id")
            for item in manifest_payloads
            if item.get("invocation_id")
        }
        trace_payloads = [json.loads(row["payload_json"]) for row in traces]
        if candidate_id:
            trace_payloads = [
                item
                for item in trace_payloads
                if item.get("trace_id") in invocation_ids
            ]
            messages = [
                row
                for row in messages
                if (
                    json.loads(row["payload_json"]).get("message_id") in invocation_ids
                    or json.loads(row["payload_json"]).get("correlation_id")
                    in invocation_ids
                )
            ]
            tools = [
                row
                for row in tools
                if json.loads(row["call_json"]).get("trace_id") in invocation_ids
            ]
            retrievals = [
                row
                for row in retrievals
                if json.loads(row["payload_json"]).get("trace_id") in invocation_ids
            ]
        return {
            "batch_id": batch_id,
            "candidate_id": candidate_id,
            "scope_note": "Triage Map calls can contain sibling chunks; only related invocation IDs are included. Shared Map input is not candidate-exclusive.",
            "messages": [
                {"status": row["status"], **json.loads(row["payload_json"])}
                for row in messages
            ],
            "tool_calls": [
                {
                    "call": json.loads(row["call_json"]),
                    "result": json.loads(row["result_json"]),
                }
                for row in tools
            ],
            "retrieval_snapshots": [
                json.loads(row["payload_json"]) for row in retrievals
            ],
            "context_manifests": manifest_payloads,
            "model_traces": trace_payloads,
            "decisions": [json.loads(row["payload_json"]) for row in decisions],
        }

    def operational_snapshot(self) -> dict[str, Any]:
        """Small SQLite-backed health view suitable for Streamlit and CLI."""
        with self._lock:
            run_rows = self.connection.execute(
                "SELECT state, COUNT(*) count FROM runs GROUP BY state"
            ).fetchall()
            outbox_rows = self.connection.execute(
                "SELECT status, COUNT(*) count FROM outbox_events GROUP BY status"
            ).fetchall()
            message_rows = self.connection.execute(
                "SELECT status, COUNT(*) count FROM agent_messages GROUP BY status"
            ).fetchall()
            counts = {
                "tool_calls": self.connection.execute(
                    "SELECT COUNT(*) FROM tool_calls"
                ).fetchone()[0],
                "retrieval_snapshots": self.connection.execute(
                    "SELECT COUNT(*) FROM retrieval_snapshots"
                ).fetchone()[0],
                "context_manifests": self.connection.execute(
                    "SELECT COUNT(*) FROM context_manifests"
                ).fetchone()[0],
                "dead_letters": self.connection.execute(
                    "SELECT COUNT(*) FROM agent_messages WHERE status='dead_letter'"
                ).fetchone()[0],
            }
        return {
            "runs": {row["state"]: row["count"] for row in run_rows},
            "outbox": {row["status"]: row["count"] for row in outbox_rows},
            "messages": {row["status"]: row["count"] for row in message_rows},
            "vector_index": {
                "model": self.embedder.model_name,
                "backend": self.embedder.backend,
                "dimension": self.embedder.dimension,
                "namespace": self.chroma.namespace,
                "raw_vectors": self.chroma.raw.count(),
                "incident_vectors": self.chroma.incidents.count(),
                "knowledge_vectors": self.chroma.known_bugs.count(),
            },
            **counts,
        }

    def run_transitions(self, batch_id: str) -> list[dict[str, Any]]:
        with self._lock:
            rows = self.connection.execute(
                """SELECT from_state, to_state, trigger_id, reason, created_at
                FROM run_state_transitions WHERE batch_id=? ORDER BY id""",
                (batch_id,),
            ).fetchall()
        return [dict(row) for row in rows]

    def save_trace(self, trace: TraceEvent) -> None:
        with self._lock:
            self.connection.execute(
                "INSERT INTO traces(trace_id, stage, status, payload_json, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    trace.trace_id,
                    trace.stage,
                    trace.status,
                    trace.model_dump_json(),
                    _iso(trace.created_at),
                ),
            )
            self.connection.commit()

    def save_message(self, message: AgentMessage, status: str) -> None:
        with self._lock:
            self.connection.execute(
                """INSERT OR REPLACE INTO agent_messages
                (message_id, correlation_id, trace_id, batch_id, sender, recipient,
                 message_type, status, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    message.message_id,
                    message.correlation_id,
                    message.trace_id,
                    message.batch_id,
                    message.sender.value,
                    message.recipient.value,
                    message.message_type.value,
                    status,
                    message.model_dump_json(),
                    _iso(message.created_at),
                ),
            )
            self.connection.commit()

    @staticmethod
    def _keyword_tokens(query: str) -> list[str]:
        tokens = re.findall(r"[A-Za-z0-9_]{2,}", query.lower())
        for sequence in re.findall(r"[\u3400-\u9fff]{2,}", query):
            if len(sequence) == 2:
                tokens.append(sequence)
            else:
                tokens.extend(
                    sequence[index : index + 2] for index in range(len(sequence) - 1)
                )
        return list(dict.fromkeys(tokens))[:12]

    def _keyword_ranks(self, query: str, product: str, limit: int) -> list[str]:
        tokens = self._keyword_tokens(query)
        if not tokens:
            return []
        expression = " OR ".join(f'"{token}"' for token in tokens)
        ranked: list[tuple[str, float]] = []
        with self._lock:
            if self.fts_available:
                try:
                    for table, prefix in (
                        ("raw_items_fts", "raw"),
                        ("incidents_fts", "incident"),
                        ("knowledge_fts", "knowledge"),
                    ):
                        rows = self.connection.execute(
                            f"SELECT id, bm25({table}) rank FROM {table} "
                            f"WHERE {table} MATCH ? AND product=? ORDER BY rank LIMIT ?",
                            (expression, product, limit),
                        ).fetchall()
                        ranked.extend(
                            (f"{prefix}:{row['id']}", float(row["rank"]))
                            for row in rows
                        )
                    ranked.sort(key=lambda item: item[1])
                    if ranked:
                        return [identifier for identifier, _ in ranked[:limit]]
                except sqlite3.OperationalError:
                    self.fts_available = False
            clauses = " OR ".join("text LIKE ?" for _ in tokens)
            raw_rows = self.connection.execute(
                f"SELECT id, text FROM raw_items WHERE product=? AND ({clauses})",
                [product, *[f"%{token}%" for token in tokens]],
            ).fetchall()
            incident_clauses = " OR ".join("summary LIKE ?" for _ in tokens)
            incident_rows = self.connection.execute(
                f"SELECT decision_id id, summary text FROM incidents "
                f"WHERE product=? AND ({incident_clauses})",
                [product, *[f"%{token}%" for token in tokens]],
            ).fetchall()
            knowledge_rows = self.connection.execute(
                f"SELECT knowledge_id id, text FROM knowledge_items "
                f"WHERE product=? AND ({clauses})",
                [product, *[f"%{token}%" for token in tokens]],
            ).fetchall()
        ranked_rows = [
            (f"{prefix}:{row['id']}", sum(token in row["text"] for token in tokens))
            for prefix, rows in (
                ("raw", raw_rows),
                ("incident", incident_rows),
                ("knowledge", knowledge_rows),
            )
            for row in rows
        ]
        ranked_rows.sort(key=lambda item: item[1], reverse=True)
        return [identifier for identifier, _ in ranked_rows[:limit]]

    def _document_payload(self, document_id: str) -> dict[str, Any] | None:
        kind, identifier = document_id.split(":", 1)
        with self._lock:
            if kind == "raw":
                row = self.connection.execute(
                    "SELECT * FROM raw_items WHERE id=?", (identifier,)
                ).fetchone()
                if not row:
                    return None
                return {
                    "document_type": "raw_item",
                    "product": row["product"],
                    "text": row["text"],
                    "created_at": _dt(row["created_at"]),
                    "evidence_ids": [identifier],
                }
            if kind == "knowledge":
                row = self.connection.execute(
                    "SELECT * FROM knowledge_items WHERE knowledge_id=?", (identifier,)
                ).fetchone()
                if not row:
                    return None
                return {
                    "document_type": "knowledge",
                    "product": row["product"],
                    "text": row["text"],
                    "created_at": _dt(row["created_at"]),
                    "evidence_ids": [],
                }
            row = self.connection.execute(
                """SELECT i.*, GROUP_CONCAT(e.evidence_id) evidence_ids
                FROM incidents i LEFT JOIN evidence_links e ON e.decision_id=i.decision_id
                WHERE i.decision_id=? GROUP BY i.decision_id""",
                (identifier,),
            ).fetchone()
        if not row:
            return None
        return {
            "document_type": "incident",
            "product": row["product"],
            "text": row["summary"],
            "created_at": _dt(row["created_at"]),
            "evidence_ids": (
                (row["evidence_ids"] or "").split(",") if row["evidence_ids"] else []
            ),
        }

    def retrieve(
        self,
        query: str,
        *,
        product: str,
        top_k: int = 5,
        as_of: datetime | None = None,
        trace_id: str = "",
        batch_id: str = "",
    ) -> list[MemoryHit]:
        from .execution import check_cancelled, ExecutionExpired
        check_cancelled()
        search_limit = max(20, top_k * 4)
        vector_error = ""
        try:
            vector_ids = self.chroma.search(query, product, search_limit)
        except ExecutionExpired:
            raise
        except Exception as exc:
            # Chroma/HNSW may be briefly unavailable during a Windows file or
            # segment transition. Keyword retrieval remains an independent,
            # auditable fallback instead of failing the whole Agent pipeline.
            vector_ids = []
            vector_error = f"{type(exc).__name__}: {exc}"[:1000]
        check_cancelled()
        keyword_ids = self._keyword_ranks(query, product, search_limit)
        vector_ranks = {
            identifier: rank for rank, identifier in enumerate(vector_ids, 1)
        }
        keyword_ranks = {
            identifier: rank for rank, identifier in enumerate(keyword_ids, 1)
        }
        now = datetime.now(timezone.utc)
        hits: list[MemoryHit] = []
        for identifier in set(vector_ranks) | set(keyword_ranks):
            payload = self._document_payload(identifier)
            if not payload or payload["product"] != product:
                continue
            if as_of and payload["created_at"].astimezone(
                timezone.utc
            ) >= as_of.astimezone(timezone.utc):
                continue
            vector_component = RRF_K + 1
            keyword_component = RRF_K + 1
            vector_score = 0.0
            keyword_score = 0.0
            if identifier in vector_ranks:
                vector_component = RRF_K + vector_ranks[identifier]
                vector_score = (RRF_K + 1) / vector_component
            if identifier in keyword_ranks:
                keyword_component = RRF_K + keyword_ranks[identifier]
                keyword_score = (RRF_K + 1) / keyword_component
            rrf = (1.0 / vector_component if identifier in vector_ranks else 0.0) + (
                1.0 / keyword_component if identifier in keyword_ranks else 0.0
            )
            rrf_normalized = min(1.0, rrf / (2.0 / (RRF_K + 1)))
            age_days = max(
                0.0,
                (now - payload["created_at"].astimezone(timezone.utc)).total_seconds()
                / 86400,
            )
            recency = math.exp(-age_days / 90.0)
            score = min(1.0, 0.9 * rrf_normalized + 0.1 * recency)
            with self._lock:
                metadata = self.connection.execute(
                    """SELECT memory_kind, verification_state FROM memory_records
                    WHERE document_id=?""",
                    (identifier,),
                ).fetchone()
            if metadata and metadata["verification_state"] in {
                VerificationState.REJECTED.value,
                VerificationState.EXPIRED.value,
            }:
                continue
            hits.append(
                MemoryHit(
                    document_id=identifier,
                    document_type=payload["document_type"],
                    product=payload["product"],
                    text=payload["text"],
                    score=score,
                    vector_score=vector_score,
                    keyword_score=keyword_score,
                    recency_score=recency,
                    evidence_ids=payload["evidence_ids"],
                    created_at=payload["created_at"],
                    memory_kind=(
                        MemoryKind(metadata["memory_kind"])
                        if metadata
                        else MemoryKind.SHORT_TERM
                    ),
                    verification_state=(
                        VerificationState(metadata["verification_state"])
                        if metadata
                        else VerificationState.UNVERIFIED
                    ),
                )
            )
        fused = sorted(hits, key=lambda item: item.score, reverse=True)
        selected = fused[:top_k]
        check_cancelled()
        self.save_retrieval_snapshot(
            RetrievalSnapshot(
                snapshot_id=f"retrieval-{uuid4().hex[:16]}",
                trace_id=trace_id,
                batch_id=batch_id,
                query=query,
                product=product,
                top_k=top_k,
                as_of=as_of,
                vector_ranking=vector_ids,
                keyword_ranking=keyword_ids,
                fused_ranking=[item.document_id for item in fused],
                selected_ids=[item.document_id for item in selected],
                filters={
                    "product": product,
                    "as_of": _iso(as_of) if as_of else None,
                    "vector_status": "failed" if vector_error else "ok",
                    "vector_error": vector_error,
                },
            )
        )
        return selected

    def save_policy_state(self, name: str, payload: dict[str, Any]) -> None:
        with self._lock:
            self.connection.execute(
                """INSERT INTO policy_state(name, payload_json, updated_at) VALUES (?, ?, ?)
                ON CONFLICT(name) DO UPDATE SET payload_json=excluded.payload_json,
                  updated_at=excluded.updated_at""",
                (
                    name,
                    json.dumps(payload, ensure_ascii=False),
                    _iso(datetime.now(timezone.utc)),
                ),
            )
            self.connection.commit()

    def load_policy_state(self, name: str) -> dict[str, Any] | None:
        with self._lock:
            row = self.connection.execute(
                "SELECT payload_json FROM policy_state WHERE name=?", (name,)
            ).fetchone()
        return json.loads(row["payload_json"]) if row else None

    def upsert_alert(
        self,
        decision: AlertDecision,
        payload: dict[str, Any],
        *,
        status: str,
        attempts: int,
        last_error: str = "",
    ) -> None:
        with self._lock:
            self.connection.execute(
                """INSERT INTO alerts
                (fingerprint, decision_id, status, attempts, last_error, payload_json, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(fingerprint) DO UPDATE SET status=excluded.status,
                  attempts=excluded.attempts, last_error=excluded.last_error,
                  payload_json=excluded.payload_json, updated_at=excluded.updated_at""",
                (
                    decision.fingerprint,
                    decision.decision_id,
                    status,
                    attempts,
                    last_error,
                    json.dumps(payload, ensure_ascii=False),
                    _iso(datetime.now(timezone.utc)),
                ),
            )
            self.connection.commit()
