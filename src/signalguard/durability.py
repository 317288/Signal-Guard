"""SQLite checkpoints, invocation journal and single-owner local runtime lock."""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

ENGINE_VERSION = "durable-v2"


def digest(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            default=str,
            separators=(",", ":"),
        ).encode()
    ).hexdigest()


class RuntimeLock:
    """OS lock released by the OS after a crash; prevents two SQLite/GPU owners."""

    def __init__(self, path: Path):
        self.path = path
        self.file = None

    def acquire(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.file = self.path.open("a+b")
        try:
            self.file.seek(0)
            if os.fstat(self.file.fileno()).st_size == 0:
                self.file.write(b"0")
                self.file.flush()
            self.file.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.file.close()
            self.file = None
            raise RuntimeError(f"runtime already owned: {self.path}")
        return self

    def close(self):
        if self.file:
            self.file.close()
            self.file = None


class TransactionConnection(sqlite3.Connection):
    transaction_depth = 0

    def commit(self):
        if not self.transaction_depth:
            super().commit()

    @contextlib.contextmanager
    def atomic(self):
        outer = self.transaction_depth == 0
        if outer:
            self.execute("BEGIN IMMEDIATE")
        self.transaction_depth += 1
        try:
            yield
        except BaseException:
            self.transaction_depth -= 1
            if outer:
                self.rollback()
            raise
        else:
            self.transaction_depth -= 1
            if outer:
                super().commit()


class Journal:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self.lock = threading.RLock()
        self._local = threading.local()
        self._connections = []
        self._closed = False
        self.db.executescript(
            """
        CREATE TABLE IF NOT EXISTS queue_metrics(message_id TEXT PRIMARY KEY,run_id TEXT,stage TEXT,queue_wait_ms REAL);
        CREATE TABLE IF NOT EXISTS run_snapshots(
          run_id TEXT PRIMARY KEY, version TEXT NOT NULL, config_json TEXT NOT NULL,
          input_json TEXT NOT NULL, report_json TEXT, created_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS work_units(
          unit_id TEXT PRIMARY KEY, run_id TEXT NOT NULL, stage TEXT NOT NULL,
          candidate_id TEXT NOT NULL, input_hash TEXT NOT NULL, status TEXT NOT NULL,
          attempt INTEGER NOT NULL DEFAULT 0, output_json TEXT, error TEXT,
          started_at REAL, completed_at REAL);
        CREATE TABLE IF NOT EXISTS invocation_attempts(
          attempt_id TEXT PRIMARY KEY, invocation_id TEXT NOT NULL, run_id TEXT NOT NULL,
          candidate_id TEXT NOT NULL, stage TEXT NOT NULL, status TEXT NOT NULL,
          started_at REAL NOT NULL, ended_at REAL, input_json TEXT NOT NULL,
          output_text TEXT, error TEXT, metrics_json TEXT NOT NULL DEFAULT '{}');
        CREATE TABLE IF NOT EXISTS gpu_samples(
          id INTEGER PRIMARY KEY, sampled_at REAL NOT NULL, used_mib REAL,
          scope TEXT NOT NULL, run_id TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS collection_runs(
          id INTEGER PRIMARY KEY, source_key TEXT NOT NULL, started_at REAL NOT NULL,
          ended_at REAL, status TEXT NOT NULL, details_json TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS collection_state(
          source_key TEXT PRIMARY KEY, watermark REAL, cursor TEXT, target REAL,
          pending_json TEXT NOT NULL DEFAULT '[]');
        CREATE TABLE IF NOT EXISTS ingestion_inbox(
          revision_id TEXT PRIMARY KEY, source_key TEXT NOT NULL, payload_json TEXT NOT NULL,
          run_id TEXT, status TEXT NOT NULL DEFAULT 'pending');
        CREATE TABLE IF NOT EXISTS runtime_jobs(
          job_id TEXT PRIMARY KEY, kind TEXT NOT NULL, request_json TEXT NOT NULL,
          state TEXT NOT NULL DEFAULT 'pending', result_json TEXT, error TEXT,
          created_at REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS monitor_rounds(
          run_id TEXT PRIMARY KEY, source_key TEXT NOT NULL, created_at REAL NOT NULL,
          state TEXT NOT NULL, request_json TEXT NOT NULL, progress_json TEXT NOT NULL DEFAULT '{}',
          error TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS review_map_cache(
          revision_id TEXT NOT NULL, contract_hash TEXT NOT NULL, output_json TEXT NOT NULL,
          source_run_id TEXT NOT NULL, completed_at REAL NOT NULL, reason TEXT NOT NULL DEFAULT '',
          PRIMARY KEY(revision_id,contract_hash));
        """
        )
        self.db.commit()
        columns = {r[1] for r in self.db.execute('PRAGMA table_info(collection_state)')}
        for name in ('coverage_since', 'scan_floor', 'last_complete_at', 'scan_invalid'):
            if name not in columns:
                self.db.execute(f'ALTER TABLE collection_state ADD COLUMN {name} REAL')
        self.db.commit()
        if "recovery_status" not in {
            row[1] for row in self.db.execute("PRAGMA table_info(run_snapshots)")
        }:
            self.db.execute(
                "ALTER TABLE run_snapshots ADD COLUMN recovery_status TEXT NOT NULL DEFAULT 'eligible'"
            )
            self.db.commit()

    @property
    def db(self):
        # Never interleave a GPU sampler transaction and an LLM audit read on
        # the same SQLite connection. Such interleaving can cause an immediate
        # SQLITE_BUSY_SNAPSHOT even with a long busy_timeout.
        if self._closed:
            raise RuntimeError("journal closed")
        if not hasattr(self._local, "connection"):
            with self.lock:
                connection = sqlite3.connect(
                    self.path, check_same_thread=False, timeout=30
                )
                connection.row_factory = sqlite3.Row
                connection.execute("PRAGMA journal_mode=WAL")
                self._local.connection = connection
                self._connections.append(connection)
        return self._local.connection

    def close(self):
        with self.lock:
            self._closed = True
            for connection in self._connections:
                connection.close()
            self._connections.clear()

    def recover_interrupted(self):
        with self.lock, self.db:
            self.db.execute(
                "UPDATE work_units SET status='retry_wait', error='process interrupted' WHERE status='running'"
            )
            self.db.execute(
                "UPDATE invocation_attempts SET status='interrupted', ended_at=? WHERE status='started'",
                (time.time(),),
            )
            self.db.execute(
                "UPDATE runtime_jobs SET state='pending' WHERE state='running'"
            )
            if self.db.execute(
                "SELECT 1 FROM sqlite_master WHERE name='outbox_events'"
            ).fetchone():
                self.db.execute(
                    "UPDATE outbox_events SET status='unknown_delivery',last_error='process interrupted during send; human confirmation required' WHERE status='processing'"
                )

    def snapshot(self, run_id: str, config: dict, items: list[dict]):
        with self.lock, self.db:
            row = self.db.execute(
                "SELECT * FROM run_snapshots WHERE run_id=?", (run_id,)
            ).fetchone()
            if row:
                if (
                    row["version"] != ENGINE_VERSION
                    or json.loads(row["config_json"]) != config
                ):
                    raise RuntimeError(
                        "blocked_version: saved model/prompt/config differs from runtime"
                    )
                if digest(json.loads(row["input_json"])) != digest(items):
                    raise ValueError("run input snapshot is immutable")
                return
            self.db.execute(
                "INSERT INTO run_snapshots(run_id,version,config_json,input_json,report_json,created_at) VALUES(?,?,?,?,NULL,?)",
                (
                    run_id,
                    ENGINE_VERSION,
                    json.dumps(config),
                    json.dumps(items, ensure_ascii=False),
                    time.time(),
                ),
            )

    def load_unit(self, unit_id: str, input_hash: str):
        with self.lock:
            row = self.db.execute(
                "SELECT * FROM work_units WHERE unit_id=?", (unit_id,)
            ).fetchone()
        if row and row["input_hash"] != input_hash:
            raise RuntimeError("checkpoint input mismatch")
        if row and row["status"] == "completed":
            return json.loads(row["output_json"])
        return None

    def start_unit(self, unit_id, run_id, stage, candidate_id, input_hash):
        with self.lock, self.db:
            self.db.execute(
                """INSERT INTO work_units(unit_id,run_id,stage,candidate_id,input_hash,status,attempt,started_at)
              VALUES(?,?,?,?,?,'running',1,?) ON CONFLICT(unit_id) DO UPDATE SET
              status='running',attempt=attempt+1,started_at=excluded.started_at""",
                (unit_id, run_id, stage, candidate_id, input_hash, time.time()),
            )

    def finish_unit(self, unit_id, output=None, error=""):
        with self.lock, self.db:
            self.db.execute(
                "UPDATE work_units SET status=?, output_json=?, error=?,completed_at=? WHERE unit_id=?",
                (
                    "retry_wait" if error else "completed",
                    json.dumps(output, ensure_ascii=False),
                    error,
                    time.time(),
                    unit_id,
                ),
            )

    def start_attempt(
        self, attempt_id, invocation_id, run_id, candidate_id, stage, request
    ):
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO invocation_attempts(attempt_id,invocation_id,run_id,candidate_id,stage,status,started_at,input_json) VALUES(?,?,?,?,?,'started',?,?)",
                (
                    attempt_id,
                    invocation_id,
                    run_id,
                    candidate_id,
                    stage,
                    time.time(),
                    json.dumps(request, ensure_ascii=False, default=str),
                ),
            )

    def finish_attempt(self, attempt_id, status, output="", error="", metrics=None):
        with self.lock, self.db:
            self.db.execute(
                "UPDATE invocation_attempts SET status=?,ended_at=?,output_text=?,error=?,metrics_json=? WHERE attempt_id=?",
                (
                    status,
                    time.time(),
                    output,
                    error,
                    json.dumps(metrics or {}),
                    attempt_id,
                ),
            )

    def metrics(self):
        import numpy as np

        with self.lock:
            rows = self.db.execute(
                "SELECT * FROM invocation_attempts ORDER BY started_at DESC LIMIT 10000"
            ).fetchall()
            gpu = self.db.execute(
                "SELECT MAX(used_mib) FROM gpu_samples WHERE sampled_at>?",
                (time.time() - 86400,),
            ).fetchone()[0]
        groups = {}
        for row in rows:
            request = json.loads(row["input_json"])
            key = f"{row['stage']}|{request.get('model','rules')}|{request.get('options',{}).get('num_ctx',0)}"
            group = groups.setdefault(
                key,
                {
                    "n": 0,
                    "durations": [],
                    "statuses": {},
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "missing_usage": 0,
                },
            )
            group["n"] += 1
            group["statuses"][row["status"]] = (
                group["statuses"].get(row["status"], 0) + 1
            )
            if row["ended_at"]:
                group["durations"].append(1000 * (row["ended_at"] - row["started_at"]))
            metrics = json.loads(row["metrics_json"])
            if "prompt_eval_count" not in metrics:
                group["missing_usage"] += 1
            group["input_tokens"] += metrics.get("prompt_eval_count", 0) or 0
            group["output_tokens"] += metrics.get("eval_count", 0) or 0
        for group in groups.values():
            values = group.pop("durations")
            group["p50_ms"] = float(np.percentile(values, 50)) if values else None
            group["p95_ms"] = float(np.percentile(values, 95)) if values else None
        waits = [
            r[0]
            for r in self.db.execute(
                "SELECT queue_wait_ms FROM queue_metrics ORDER BY rowid DESC LIMIT 10000"
            )
        ]
        return {
            "groups": groups,
            "queue_samples": len(waits),
            "queue_wait_p95_ms": float(np.percentile(waits, 95)) if waits else None,
            "gpu_observed_peak_mib_24h": gpu,
            "gpu_scope": "whole-busiest-device",
            "local_api_cost": 0,
            "electricity_cost": None,
        }


class GpuSampler:
    def __init__(self, journal: Journal):
        self.journal = journal
        self.stop_event = threading.Event()
        self.thread = threading.Thread(
            target=self._run, daemon=True, name="signalguard-gpu-sampler"
        )

    def start(self):
        self.thread.start()

    def _run(self):
        from .model_benchmark import _gpu_memory_mib

        while not self.stop_event.wait(2):
            used = _gpu_memory_mib()
            with self.journal.lock, self.journal.db:
                self.journal.db.execute(
                    "INSERT INTO gpu_samples(sampled_at,used_mib,scope) VALUES(?,?,?)",
                    (time.time(), used, "whole-busiest-device"),
                )
                self.journal.db.execute(
                    "DELETE FROM gpu_samples WHERE sampled_at<?",
                    (time.time() - 7 * 86400,),
                )

    def close(self):
        self.stop_event.set()
        self.thread.join(timeout=8)
