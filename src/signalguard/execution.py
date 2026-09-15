"""Cancellation/deadline scope propagated from asyncio workers into read-only work."""

import asyncio
import contextvars
import threading
import time
from dataclasses import dataclass, field


class ExecutionExpired(RuntimeError):
    pass


@dataclass
class ExecutionScope:
    deadline: float
    cancelled: threading.Event = field(default_factory=threading.Event)
    llm_wait_ms: float = 0

    def check(self):
        if self.cancelled.is_set() or time.time() >= self.deadline:
            raise ExecutionExpired(
                "execution cancelled or deadline expired; result must not commit"
            )

    @property
    def remaining(self):
        self.check()
        return max(0.01, self.deadline - time.time())


CURRENT_SCOPE = contextvars.ContextVar("signalguard_execution_scope", default=None)


def check_cancelled():
    scope = CURRENT_SCOPE.get()
    if scope:
        scope.check()


async def cancellable(awaitable):
    task = asyncio.create_task(awaitable)
    try:
        while not task.done():
            check_cancelled()
            await asyncio.wait({task}, timeout=0.05)
        check_cancelled()
        return await task
    finally:
        if not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
