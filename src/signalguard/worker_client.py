"""Authenticated loopback client. The UI never owns queues, models or workers."""

from __future__ import annotations
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import httpx
from .config import Settings
from .models import RunReport, FeedbackEvent
from .durability import RuntimeLock

RUNTIME = Path(__file__).resolve().parents[2] / "data" / "runtime" / "worker"
PORT = 8911


def ensure_worker():
    RUNTIME.mkdir(parents=True, exist_ok=True)
    with_lock = RuntimeLock(RUNTIME / "launch.lock").acquire()
    try:
        token_path = RUNTIME / "token"
        if not token_path.exists():
            import secrets

            token_path.write_text(secrets.token_urlsafe(32), encoding="utf-8")
        token = token_path.read_text(encoding="utf-8")

        def alive():
            try:
                with httpx.Client(trust_env=False, timeout=2) as c:
                    r = c.get(
                        f"http://127.0.0.1:{PORT}/health",
                        headers={"Authorization": f"Bearer {token}"},
                    )
                    return (
                        r.status_code == 200
                        and r.json().get("service") == "SignalGuard-v2"
                    )
            except (httpx.HTTPError, ValueError):
                return False

        if not alive():
            log = (RUNTIME / "worker.log").open("ab")
            try:
                subprocess.Popen(
                    [sys.executable, "-m", "signalguard.worker"],
                    cwd=Path(__file__).resolve().parents[2],
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=log,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                )
            finally:
                log.close()
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline:
                if alive():
                    break
                time.sleep(0.25)
            else:
                raise RuntimeError(
                    f"独立Worker启动失败，请查看 {RUNTIME/'worker.log'}；检查8911端口"
                )
        return token
    finally:
        with_lock.close()


class RemoteService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.token = ensure_worker()

    def _call(self, method, **arguments):
        # Never send this token or Webhook to a non-loopback server.
        settings = self.settings.model_dump(mode="json")
        settings["db_path"] = str(self.settings.db_path.resolve())
        settings["chroma_path"] = str(self.settings.chroma_path.resolve())
        with httpx.Client(trust_env=False, timeout=4 * 3600) as client:
            response = client.post(
                f"http://127.0.0.1:{PORT}/rpc",
                headers={"Authorization": f"Bearer {self.token}"},
                json={"method": method, "settings": settings, "arguments": arguments},
            )
            response.raise_for_status()
            payload = response.json()
            if not payload["ok"]:
                raise RuntimeError(payload["error"])
            return payload["result"]

    def submit(self, items, config, *, batch_id=None):
        return RunReport.model_validate(
            self._call(
                "submit",
                items=[x.model_dump(mode="json") for x in items],
                config=config.model_dump(mode="json"),
                batch_id=batch_id,
            )
        )

    def resume(self, batch_id):
        return RunReport.model_validate(self._call("resume", batch_id=batch_id))

    def record_feedback(self, decision, label, comment="", expected_revision=None):
        return FeedbackEvent.model_validate(
            self._call(
                "record_feedback",
                decision=decision.model_dump(mode="json"),
                label=label.value,
                comment=comment,
                expected_revision=expected_revision,
            )
        )

    def current_feedback(self, decision_id):
        result = self._call("current_feedback", decision_id=decision_id)
        return FeedbackEvent.model_validate(result) if result else None

    def feedback_history(self, decision_id):
        return [
            FeedbackEvent.model_validate(x)
            for x in self._call("feedback_history", decision_id=decision_id)
        ]

    def operational_snapshot(self):
        return self._call("operational_snapshot")

    def recoverable_runs(self):
        return self._call("recoverable_runs")

    def policy_snapshot(self):
        return self._call("policy_snapshot")

    def run_transitions(self, batch_id):
        return self._call("run_transitions", batch_id=batch_id)

    def audit_chain(self, batch_id, candidate_id=""):
        return self._call("audit_chain", batch_id=batch_id, candidate_id=candidate_id)

    def collect(self, app_id, product):
        self._require_window_worker()
        return self._call("collect", app_id=app_id, product=product)

    def collect_pending(self, app_id, product, limit=20):
        self._require_window_worker()
        return self._call("collect_pending", app_id=app_id, product=product, limit=limit)

    def _require_window_worker(self):
        with httpx.Client(trust_env=False, timeout=5) as client:
            r = client.get(f'http://127.0.0.1:{PORT}/health', headers={'Authorization': f'Bearer {self.token}'})
            r.raise_for_status()
            if 'window-monitor-v1' not in r.json().get('capabilities', []):
                raise RuntimeError('旧版独立Worker仍在运行；请先完成当前任务并重启Worker，不能用旧20条逻辑执行窗口监控')


class PipelineServiceHolder:
    def get(self, settings):
        return RemoteService(settings)

    def close(self):
        pass  # Browser shutdown must not terminate durable work.
