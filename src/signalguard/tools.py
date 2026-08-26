"""Least-privilege tool registry and audited execution boundary."""

from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from dataclasses import dataclass
from typing import Any, Callable
from uuid import uuid4

from pydantic import BaseModel, ValidationError

from .memory import MemoryStore
from .models import AgentName, ToolCall, ToolResult, ToolSpec


class ToolExecutionError(RuntimeError):
    pass


@dataclass(frozen=True)
class RegisteredTool:
    spec: ToolSpec
    input_model: type[BaseModel]
    handler: Callable[[BaseModel], dict[str, Any]]


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, RegisteredTool] = {}

    def register(
        self,
        spec: ToolSpec,
        input_model: type[BaseModel],
        handler: Callable[[BaseModel], dict[str, Any]],
    ) -> None:
        if spec.name in self._tools:
            raise ValueError(f"tool already registered: {spec.name}")
        self._tools[spec.name] = RegisteredTool(spec, input_model, handler)

    def get(self, name: str) -> RegisteredTool:
        try:
            return self._tools[name]
        except KeyError as exc:
            raise ToolExecutionError(f"unknown tool: {name}") from exc

    def specs_for(self, agent: AgentName) -> list[ToolSpec]:
        return [item.spec for item in self._tools.values() if agent in item.spec.allowed_agents]


class ToolExecutor:
    """Validates permissions and arguments before running ordinary Python code."""

    def __init__(self, registry: ToolRegistry, store: MemoryStore, workers: int = 4):
        self.registry = registry
        self.store = store
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="sg-tool")

    def close(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)

    def execute(self, call: ToolCall) -> ToolResult:
        started = time.perf_counter()
        attempts = 0
        try:
            tool = self.registry.get(call.tool_name)
        except ToolExecutionError as exc:
            return self._record(call, "denied", started, 1, error=str(exc))
        if call.agent not in tool.spec.allowed_agents:
            return self._record(
                call,
                "denied",
                started,
                1,
                error=f"{call.agent.value} lacks {tool.spec.required_permission}",
            )
        try:
            arguments = tool.input_model.model_validate(call.arguments)
        except ValidationError as exc:
            return self._record(call, "failed", started, 1, error=str(exc)[:2000])

        for attempts in range(1, tool.spec.max_retries + 2):
            future = self._pool.submit(tool.handler, arguments)
            try:
                output = future.result(timeout=tool.spec.timeout_seconds)
                return self._record(call, "success", started, attempts, output=output)
            except FutureTimeout:
                future.cancel()
                if attempts > tool.spec.max_retries:
                    return self._record(
                        call, "timeout", started, attempts,
                        error=f"tool exceeded {tool.spec.timeout_seconds}s",
                    )
            except Exception as exc:
                if attempts > tool.spec.max_retries:
                    return self._record(call, "failed", started, attempts, error=str(exc)[:2000])
        raise AssertionError("unreachable")

    def call(
        self,
        *,
        agent: AgentName,
        tool_name: str,
        arguments: dict[str, Any],
        trace_id: str = "",
        batch_id: str = "",
        idempotency_key: str | None = None,
    ) -> ToolResult:
        return self.execute(ToolCall(
            tool_call_id=f"tool-{uuid4().hex[:16]}", trace_id=trace_id,
            batch_id=batch_id, agent=agent, tool_name=tool_name,
            arguments=arguments, idempotency_key=idempotency_key,
        ))

    def _record(
        self,
        call: ToolCall,
        status: str,
        started: float,
        attempts: int,
        *,
        output: dict[str, Any] | None = None,
        error: str = "",
    ) -> ToolResult:
        result = ToolResult(
            tool_call_id=call.tool_call_id,
            tool_name=call.tool_name,
            status=status,
            output=output or {},
            duration_ms=(time.perf_counter() - started) * 1000,
            attempts=attempts,
            error=error,
        )
        self.store.save_tool_execution(call, result)
        return result


class SearchMemoryInput(BaseModel):
    query: str
    product: str
    top_k: int = 5
    as_of: str | None = None
    trace_id: str = ""
    batch_id: str = ""


class LoadEvidenceInput(BaseModel):
    evidence_ids: list[str]


class ExistingIncidentInput(BaseModel):
    fingerprint: str


def build_default_tooling(store: MemoryStore) -> tuple[ToolRegistry, ToolExecutor]:
    registry = ToolRegistry()

    def search_memory(args: SearchMemoryInput) -> dict[str, Any]:
        from datetime import datetime

        as_of = datetime.fromisoformat(args.as_of) if args.as_of else None
        hits = store.retrieve(
            args.query,
            product=args.product,
            top_k=args.top_k,
            as_of=as_of,
            trace_id=args.trace_id,
            batch_id=args.batch_id,
        )
        return {"hits": [item.model_dump(mode="json") for item in hits]}

    registry.register(
        ToolSpec(
            name="search_memory", description="Hybrid Chroma/FTS5/RRF search",
            required_permission="memory:read", allowed_agents=[AgentName.EVIDENCE],
            timeout_seconds=30, max_retries=1,
        ),
        SearchMemoryInput,
        search_memory,
    )
    registry.register(
        ToolSpec(
            name="load_raw_evidence", description="Load source records by immutable IDs",
            required_permission="evidence:read", allowed_agents=[AgentName.EVIDENCE],
        ),
        LoadEvidenceInput,
        lambda args: {
            "items": [item.model_dump(mode="json") for item in store.get_raw_items(args.evidence_ids)]
        },
    )
    registry.register(
        ToolSpec(
            name="check_existing_incident", description="Check alert fingerprint idempotency",
            required_permission="incident:read", allowed_agents=[AgentName.EVIDENCE],
        ),
        ExistingIncidentInput,
        lambda args: {"exists": store.decision_exists(args.fingerprint)},
    )
    return registry, ToolExecutor(registry, store)
