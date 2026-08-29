"""A single background event-loop thread safe across Streamlit reruns."""

from __future__ import annotations

import asyncio
import threading
from concurrent.futures import Future
from dataclasses import dataclass, field

from .config import Settings
from .models import AlertDecision, FeedbackLabel, ProductConfig, RawItem, RunReport
from .pipeline import SignalGuardPipeline


class PipelineService:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(
            target=self._thread_main,
            name="signalguard-async-runtime",
            daemon=True,
        )
        self.ready = threading.Event()
        self.pipeline: SignalGuardPipeline | None = None
        self.startup_error: BaseException | None = None
        self.thread.start()
        if not self.ready.wait(timeout=120):
            raise TimeoutError("SignalGuard background event loop did not start")
        if self.startup_error:
            raise RuntimeError("SignalGuard background service failed") from self.startup_error

    def _thread_main(self) -> None:
        asyncio.set_event_loop(self.loop)
        try:
            self.pipeline = SignalGuardPipeline(self.settings)
            self.loop.run_until_complete(self.pipeline.start())
        except BaseException as exc:
            self.startup_error = exc
            self.ready.set()
            return
        self.ready.set()
        self.loop.run_forever()

    def submit(
        self, items: list[RawItem], config: ProductConfig, *, batch_id: str | None = None
    ) -> RunReport:
        if not self.pipeline or not self.thread.is_alive():
            raise RuntimeError("SignalGuard background service is not running")
        future: Future[RunReport] = asyncio.run_coroutine_threadsafe(
            self.pipeline.run_async(items, config, batch_id=batch_id), self.loop
        )
        return future.result(timeout=self.settings.agent_timeout_seconds * 4)

    def record_feedback(
        self, decision: AlertDecision, label: FeedbackLabel, comment: str = ""
    ):
        if not self.pipeline:
            raise RuntimeError("SignalGuard background service is not running")

        async def call():
            return self.pipeline.record_feedback(decision, label, comment)

        return asyncio.run_coroutine_threadsafe(call(), self.loop).result(timeout=30)

    def recoverable_runs(self) -> list[dict]:
        if not self.pipeline:
            return []
        return self.pipeline.fsm.recoverable()

    def resume(self, batch_id: str) -> RunReport:
        if not self.pipeline or not self.thread.is_alive():
            raise RuntimeError("SignalGuard background service is not running")
        future: Future[RunReport] = asyncio.run_coroutine_threadsafe(
            self.pipeline.resume_async(batch_id), self.loop
        )
        return future.result(timeout=self.settings.agent_timeout_seconds * 4)

    def policy_snapshot(self) -> dict:
        if not self.pipeline:
            return {}
        return self.pipeline.policy.snapshot()

    def current_feedback(self, decision_id: str):
        if not self.pipeline:
            return None
        return self.pipeline.store.get_current_feedback(decision_id)

    def feedback_history(self, decision_id: str):
        if not self.pipeline:
            return []
        return self.pipeline.store.list_feedback_history(decision_id)

    def operational_snapshot(self) -> dict:
        if not self.pipeline:
            return {}

        async def collect() -> dict:
            snapshot = self.pipeline.store.operational_snapshot()
            snapshot["queues"] = {
                "ingress": self.pipeline.bus.ingress.qsize(),
                "dead_letters": self.pipeline.bus.dead_letters.qsize(),
                **{
                    f"{name.value}_mailbox": queue.qsize()
                    for name, queue in self.pipeline.bus.mailboxes.items()
                },
            }
            return snapshot

        return asyncio.run_coroutine_threadsafe(collect(), self.loop).result(timeout=30)

    def run_transitions(self, batch_id: str) -> list[dict]:
        if not self.pipeline:
            return []
        return self.pipeline.store.run_transitions(batch_id)

    def audit_chain(self, batch_id: str, candidate_id: str = "") -> dict:
        if not self.pipeline:
            return {}
        return self.pipeline.store.audit_chain(batch_id, candidate_id)

    @property
    def identity(self) -> tuple:
        return (
            str(self.settings.db_path.resolve()),
            str(self.settings.chroma_path.resolve()),
            self.settings.model,
            self.settings.llm_mode,
            self.settings.ollama_base_url,
            self.settings.context_window,
            self.settings.embedding_model,
            self.settings.policy_mode,
            self.settings.queue_maxsize,
            self.settings.agent_timeout_seconds,
            self.settings.message_max_retries,
            self.settings.feishu_webhook,
            self.settings.allow_real_alerts,
        )

    def close(self) -> None:
        if not self.thread.is_alive():
            return
        if self.pipeline:
            try:
                asyncio.run_coroutine_threadsafe(
                    self.pipeline.shutdown(), self.loop
                ).result(timeout=30)
            finally:
                self.loop.call_soon_threadsafe(self.loop.stop)
                self.thread.join(timeout=30)


@dataclass
class PipelineServiceHolder:
    """A cached holder owns at most one service even when UI settings change."""

    service: PipelineService | None = None
    lock: threading.Lock = field(default_factory=threading.Lock)

    def get(self, settings: Settings) -> PipelineService:
        desired = (
            str(settings.db_path.resolve()), str(settings.chroma_path.resolve()),
            settings.model, settings.llm_mode, settings.ollama_base_url,
            settings.context_window, settings.embedding_model, settings.policy_mode,
            settings.queue_maxsize, settings.agent_timeout_seconds,
            settings.message_max_retries,
            settings.feishu_webhook, settings.allow_real_alerts,
        )
        with self.lock:
            if self.service is not None and self.service.identity != desired:
                self.service.close()
                self.service = None
            if self.service is None:
                self.service = PipelineService(settings)
            return self.service

    def close(self) -> None:
        with self.lock:
            if self.service is not None:
                self.service.close()
                self.service = None
