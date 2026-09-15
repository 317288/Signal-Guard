"""Typed asyncio.Queue message bus used by all three Agent workers."""

from __future__ import annotations

import asyncio
import contextvars
import traceback
import time
import threading
from .execution import ExecutionScope, CURRENT_SCOPE, ExecutionExpired
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from pydantic import BaseModel

from .memory import MemoryStore
from .models import (
    AgentError,
    AgentMessage,
    AgentName,
    AgentPayload,
    MessageType,
)

Handler = Callable[[AgentPayload], Awaitable[AgentPayload]]

_CURRENT_AGENT_MESSAGE: contextvars.ContextVar[AgentMessage | None] = (
    contextvars.ContextVar("signalguard_current_agent_message", default=None)
)


def current_agent_message() -> AgentMessage | None:
    """Return the invocation envelope currently handled by this async worker."""
    return _CURRENT_AGENT_MESSAGE.get()


class MessageBusError(RuntimeError):
    pass


class AsyncMessageBus:
    """One central router plus a bounded mailbox for every Agent."""

    def __init__(
        self,
        store: MemoryStore,
        *,
        maxsize: int = 32,
        timeout: float = 300.0,
        max_retries: int = 1,
    ):
        self.store = store
        self.timeout = timeout
        self.max_retries = max_retries
        self.ingress: asyncio.Queue[AgentMessage] = asyncio.Queue(maxsize=maxsize)
        self.dead_letters: asyncio.Queue[AgentMessage] = asyncio.Queue(maxsize=maxsize)
        self.mailboxes = {
            AgentName.TRIAGE: asyncio.Queue(maxsize=maxsize),
            AgentName.EVIDENCE: asyncio.Queue(maxsize=maxsize),
            AgentName.DECISION: asyncio.Queue(maxsize=maxsize),
        }
        self.handlers: dict[AgentName, Handler] = {}
        self.pending: dict[str, asyncio.Future[AgentPayload]] = {}
        self.tasks: list[asyncio.Task] = []
        self.started = False
        self.scopes = {}
        self.enqueued = {}

    def register(self, name: AgentName, handler: Handler) -> None:
        if name not in self.mailboxes:
            raise ValueError(f"{name} is not a worker mailbox")
        self.handlers[name] = handler

    async def start(self) -> None:
        if self.started:
            return
        missing = set(self.mailboxes) - set(self.handlers)
        if missing:
            raise RuntimeError(
                f"missing message handlers: {sorted(item.value for item in missing)}"
            )
        self.started = True
        self.tasks.append(
            asyncio.create_task(self._router(), name="signalguard-router")
        )
        for name in self.mailboxes:
            self.tasks.append(
                asyncio.create_task(
                    self._worker(name), name=f"signalguard-{name.value}-worker"
                )
            )

    async def stop(self) -> None:
        if not self.started:
            return
        self.started = False
        for task in self.tasks:
            task.cancel()
        for scope in self.scopes.values():
            scope.cancelled.set()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()
        for future in self.pending.values():
            if not future.done():
                future.cancel()
        self.pending.clear()

    async def publish(self, message: AgentMessage) -> None:
        self.enqueued.setdefault(message.message_id, time.perf_counter())
        self.store.save_message(message, "published")
        await self.ingress.put(message)

    async def request(
        self,
        *,
        batch_id: str,
        trace_id: str,
        recipient: AgentName,
        message_type: MessageType,
        payload: AgentPayload,
    ) -> AgentPayload:
        if not self.started:
            await self.start()
        message_id = f"msg-{uuid4().hex[:16]}"
        future: asyncio.Future[AgentPayload] = (
            asyncio.get_running_loop().create_future()
        )
        self.pending[message_id] = future
        message = AgentMessage(
            message_id=message_id,
            trace_id=trace_id,
            batch_id=batch_id,
            sender=AgentName.SYSTEM,
            recipient=recipient,
            message_type=message_type,
            payload=payload,
            deadline_at=datetime.now(timezone.utc) + timedelta(seconds=self.timeout),
        )
        scope = ExecutionScope(message.deadline_at.timestamp(), threading.Event())
        self.scopes[message_id] = scope
        try:
            await asyncio.wait_for(self.publish(message), timeout=self.timeout)
            return await asyncio.wait_for(future, timeout=self.timeout)
        finally:
            scope.cancelled.set()
            self.pending.pop(message_id, None)
            self.scopes.pop(message_id, None)
            self.enqueued.pop(message_id, None)

    async def record_dead_letter(self, message: AgentMessage) -> None:
        self.store.save_message(message, "dead_letter")
        if self.dead_letters.full():
            self.dead_letters.get_nowait()
            self.dead_letters.task_done()
        self.dead_letters.put_nowait(message)

    async def _router(self) -> None:
        while True:
            message = await self.ingress.get()
            try:
                if message.recipient == AgentName.SYSTEM:
                    correlation = message.correlation_id or ""
                    future = self.pending.get(correlation)
                    if future and not future.done():
                        if isinstance(message.payload, AgentError):
                            future.set_exception(
                                MessageBusError(
                                    f"{message.payload.error_type}: {message.payload.message}"
                                )
                            )
                        else:
                            future.set_result(message.payload)
                    self.store.save_message(message, "resolved")
                    self.enqueued.pop(message.message_id, None)
                elif message.recipient in self.mailboxes:
                    await self.mailboxes[message.recipient].put(message)
                    self.store.save_message(message, "routed")
                else:
                    await self.record_dead_letter(message)
            finally:
                self.ingress.task_done()

    async def _worker(self, name: AgentName) -> None:
        mailbox = self.mailboxes[name]
        handler = self.handlers[name]
        while True:
            message = await mailbox.get()
            context_token = _CURRENT_AGENT_MESSAGE.set(message)
            scope = self.scopes.get(message.message_id) or ExecutionScope(
                (
                    message.deadline_at.timestamp()
                    if message.deadline_at
                    else time.time() + self.timeout
                ),
                threading.Event(),
            )
            scope_token = CURRENT_SCOPE.set(scope)
            try:
                scope.check()
                self.store.save_message(message, "executing")
                if hasattr(self, "journal"):
                    with self.journal.lock, self.journal.db:
                        self.journal.db.execute(
                            "INSERT OR REPLACE INTO queue_metrics VALUES(?,?,?,?)",
                            (
                                message.message_id,
                                message.batch_id,
                                name.value,
                                1000
                                * (
                                    time.perf_counter()
                                    - self.enqueued.get(
                                        message.message_id, time.perf_counter()
                                    )
                                ),
                            ),
                        )
                result = await handler(message.payload)
                scope.check()
                response_type = {
                    AgentName.TRIAGE: MessageType.TRIAGE_RESULT,
                    AgentName.EVIDENCE: MessageType.EVIDENCE_RESULT,
                    AgentName.DECISION: (
                        MessageType.DECISION_FAILURE
                        if result.__class__.__name__ == "DecisionFailure"
                        else MessageType.DECISION_RESULT
                    ),
                }[name]
                response = AgentMessage(
                    message_id=f"msg-{uuid4().hex[:16]}",
                    correlation_id=message.message_id,
                    trace_id=message.trace_id,
                    batch_id=message.batch_id,
                    sender=name,
                    recipient=AgentName.SYSTEM,
                    message_type=response_type,
                    payload=result,
                    attempt=message.attempt,
                )
                self.store.save_message(message, "completed")
                await self.publish(response)
            except Exception as exc:
                error = AgentError(
                    error_type=type(exc).__name__,
                    message=str(exc),
                    traceback_text=traceback.format_exc(limit=12)[-4000:],
                )
                if (
                    message.attempt < self.max_retries
                    and not isinstance(exc, ExecutionExpired)
                    and not scope.cancelled.is_set()
                ):
                    retry = message.model_copy(update={"attempt": message.attempt + 1})
                    self.store.save_message(message, "retrying")
                    await asyncio.sleep(min(1.0, 0.1 * (2**message.attempt)))
                    await self.publish(retry)
                else:
                    failed = message.model_copy(
                        update={"payload": error, "attempt": message.attempt + 1}
                    )
                    await self.record_dead_letter(failed)
                    await self.publish(
                        AgentMessage(
                            message_id=f"msg-{uuid4().hex[:16]}",
                            correlation_id=message.message_id,
                            trace_id=message.trace_id,
                            batch_id=message.batch_id,
                            sender=name,
                            recipient=AgentName.SYSTEM,
                            message_type=MessageType.ERROR,
                            payload=error,
                            attempt=message.attempt + 1,
                        )
                    )
            finally:
                CURRENT_SCOPE.reset(scope_token)
                _CURRENT_AGENT_MESSAGE.reset(context_token)
                mailbox.task_done()
                if message.message_id not in self.pending:
                    self.scopes.pop(message.message_id, None)
                    self.enqueued.pop(message.message_id, None)
