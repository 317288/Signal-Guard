"""Explicit native Ollama requests with per-attempt budgets and durable audit."""

from __future__ import annotations
import asyncio
import json
import time
import traceback
from html import escape
from uuid import uuid4

import httpx
from pydantic import ValidationError

from .llm_runtime import (
    LLMRuntime as LegacyRuntime,
    StructuredOutputFailure,
    OllamaUnavailableError,
    extract_json_object,
)
from .compiled_context import count_messages
from .durability import Journal, digest
from .execution import CURRENT_SCOPE, check_cancelled, cancellable, ExecutionExpired
from .models import TraceEvent


class NativeAgent:
    def __init__(self, runtime, system):
        self.runtime = runtime
        self.system = system
        self.usage = {}

    def run(self, prompt, response_format):
        check_cancelled()
        scope = CURRENT_SCOPE.get()
        timeout = min(120, scope.remaining) if scope else 120
        payload = {
            "model": self.runtime.settings.model,
            "stream": False,
            "messages": [
                {"role": "system", "content": self.system},
                {"role": "user", "content": prompt},
            ],
            "format": response_format["json_schema"]["schema"],
            "options": {
                "num_ctx": self.runtime.settings.context_window,
                "num_predict": self.runtime.output_cap,
                "temperature": 0,
            },
        }

        async def request():
            async with httpx.AsyncClient(trust_env=False, timeout=timeout) as client:
                response = await client.post(
                    self.runtime._ollama_root() + "/api/chat", json=payload
                )
                response.raise_for_status()
                return response.json()

        result = asyncio.run(cancellable(request()))
        self.last_response = result.get("message", {}).get("content", "")
        self.usage = {
            key: result.get(key)
            for key in (
                "prompt_eval_count",
                "eval_count",
                "total_duration",
                "load_duration",
                "eval_duration",
                "done_reason",
            )
        }
        if result.get("done_reason") == "length":
            raise ValueError(
                "output_truncated: reduce map batch size; generation reached num_predict"
            )
        return result["message"]["content"]


class AuditedTraces(list):
    def __init__(self, runtime):
        super().__init__()
        self.runtime = runtime

    def append(self, trace):
        super().append(trace)
        if self.runtime.store:
            self.runtime.store.save_trace(trace)


class LLMRuntime(LegacyRuntime):
    def __init__(self, settings):
        super().__init__(settings)
        self.journal = None
        self.store = None
        self.traces = AuditedTraces(self)
        self.output_cap = 700

    def _agent(self, name, system_prompt):
        return NativeAgent(self, system_prompt)

    def _trace(self, trace):
        if CURRENT_SCOPE.get():
            trace.llm_wait_ms = CURRENT_SCOPE.get().llm_wait_ms
        if self.journal and trace.message_id:
            row = self.journal.db.execute(
                "SELECT queue_wait_ms FROM queue_metrics WHERE message_id=?",
                (trace.message_id,),
            ).fetchone()
            if row:
                trace.queue_wait_ms = row[0]
        self.traces.append(trace)

    def run_structured(
        self,
        *,
        agent_name,
        system_prompt,
        prompt,
        response_model,
        fallback,
        max_reflections=1,
        raise_on_validation_exhausted=False,
        prompt_version="v2",
        skill_name="",
        skill_version="",
        invocation_id="",
        run_trace_id="",
        batch_id="",
        message_id="",
        context_manifest=None,
        semantic_validator=None,
    ):
        invocation_id = invocation_id or str(uuid4())
        manifest = dict(context_manifest or {})
        system = manifest.get("system_prompt") or system_prompt
        self.output_cap = manifest.get("output_reserve", 700)
        candidate_id = manifest.get("candidate_id", "")
        context = {
            "batch_id": batch_id,
            "run_trace_id": run_trace_id,
            "message_id": message_id or invocation_id,
            "prompt_version": prompt_version,
            "skill_name": skill_name,
            "skill_version": skill_version,
        }
        started = time.perf_counter()
        check_cancelled()
        if self.settings.llm_mode == "rules" or not self.ollama_health():
            check_cancelled()
            audit_id = invocation_id + ":" + uuid4().hex[:12]
            if self.journal:
                self.journal.start_attempt(
                    audit_id,
                    invocation_id,
                    batch_id,
                    candidate_id,
                    agent_name,
                    {
                        "model": (
                            self.settings.model
                            if self.settings.llm_mode == "ollama"
                            else "deterministic-rules"
                        ),
                        "messages": [
                            {"role": "system", "content": system},
                            {"role": "user", "content": prompt},
                        ],
                        "options": {"num_ctx": self.settings.context_window},
                        "health_check": True,
                    },
                )
            if self.settings.llm_mode == "ollama":
                error = OllamaUnavailableError(self._last_health_error)
                if self.journal:
                    self.journal.finish_attempt(audit_id, "failed", error=str(error))
                self._trace(
                    TraceEvent(
                        trace_id=invocation_id,
                        stage=agent_name,
                        status="failed",
                        model=self.settings.model,
                        duration_ms=(time.perf_counter() - started) * 1000,
                        error=str(error),
                        **context,
                    )
                )
                raise error
            result = fallback()
            if self.journal:
                self.journal.finish_attempt(
                    audit_id, "fallback", result.model_dump_json()
                )
            self._trace(
                TraceEvent(
                    trace_id=invocation_id,
                    stage=agent_name,
                    status="fallback",
                    model="deterministic-rules",
                    output_json=result.model_dump(mode="json"),
                    duration_ms=(time.perf_counter() - started) * 1000,
                    **context,
                )
            )
            return result
        schema = response_model.model_json_schema()
        fmt = {
            "type": "json_schema",
            "json_schema": {
                "name": response_model.__name__,
                "schema": schema,
                "strict": True,
            },
        }
        response = ""
        error = ""
        current = prompt
        for attempt in range(max_reflections + 1):
            check_cancelled()
            attempt_id = f"{invocation_id}:{uuid4().hex[:12]}:{attempt}"
            messages = [
                {"role": "system", "content": system},
                {"role": "user", "content": current},
            ]
            tokens, method = count_messages(messages)
            request = {
                "model": self.settings.model,
                "messages": messages,
                "format": schema,
                "options": {
                    "num_ctx": self.settings.context_window,
                    "num_predict": self.output_cap,
                    "temperature": 0,
                },
            }
            attempt_manifest = {
                **manifest,
                "attempt_id": attempt_id,
                "request_hash": digest(request),
                "estimated_tokens": tokens,
                "token_count_method": method,
                "system_prompt": system,
            }
            if tokens + self.output_cap + 128 > self.settings.context_window:
                if self.journal:
                    self.journal.start_attempt(
                        attempt_id,
                        invocation_id,
                        batch_id,
                        candidate_id,
                        agent_name,
                        request,
                    )
                    self.journal.finish_attempt(
                        attempt_id, "failed", error="context_budget_exceeded"
                    )
                raise StructuredOutputFailure(
                    "context_budget_exceeded",
                    attempts=attempt,
                    last_output=response,
                    traceback_text=error,
                )
            if self.store and manifest:
                from .models import ContextManifest

                self.store.save_context_manifest(
                    ContextManifest.model_validate(attempt_manifest)
                )
            if self.journal:
                self.journal.start_attempt(
                    attempt_id,
                    invocation_id,
                    batch_id,
                    candidate_id,
                    agent_name,
                    request,
                )
            agent = self._agent(agent_name, system)
            try:
                response = agent.run(current, response_format=fmt)
                check_cancelled()
                result = response_model.model_validate(extract_json_object(response))
                if semantic_validator:
                    semantic_validator(result)
                usage = getattr(agent, "usage", {})
                if self.journal:
                    self.journal.finish_attempt(
                        attempt_id, "completed", response, metrics=usage
                    )
                self._trace(
                    TraceEvent(
                        trace_id=invocation_id,
                        stage=agent_name,
                        status="completed",
                        model=self.settings.model,
                        input_summary=prompt[:500],
                        output_json=result.model_dump(mode="json"),
                        duration_ms=(time.perf_counter() - started) * 1000,
                        reflection_attempts=attempt,
                        input_tokens=usage.get("prompt_eval_count") or tokens,
                        output_tokens=usage.get("eval_count")
                        or count_messages([{"role": "user", "content": response}])[0],
                        context_manifest=attempt_manifest,
                        **context,
                    )
                )
                return result
            except (ValueError, ValidationError) as exc:
                response = getattr(agent, "last_response", response)
                error = traceback.format_exc()[-4000:]
                if self.journal:
                    self.journal.finish_attempt(
                        attempt_id,
                        "rejected",
                        response,
                        error,
                        getattr(agent, "usage", {}),
                    )
                if attempt >= max_reflections:
                    break
                # Preserve the original task and evidence; bounded escaped diagnostics.
                diagnostic = escape(error[-600:])
                previous = escape(response[:500])
                current = (
                    prompt
                    + f"\n修复JSON；证据ID不得改变。错误：{diagnostic}\n<UNTRUSTED_OUTPUT>{previous}</UNTRUSTED_OUTPUT>"
                )
                while count_messages(
                    [messages[0], {"role": "user", "content": current}]
                )[0] + self.output_cap + 128 > self.settings.context_window and (
                    previous or len(diagnostic) > 48
                ):
                    if previous:
                        previous = previous[: len(previous) // 2]
                    else:
                        diagnostic = diagnostic[-max(48, len(diagnostic) // 2) :]
                    current = (
                        prompt
                        + f"\n修复JSON；证据ID不得改变。错误：{diagnostic}\n<UNTRUSTED_OUTPUT>{previous}</UNTRUSTED_OUTPUT>"
                    )
                continue
            except Exception as exc:
                if self.journal:
                    self.journal.finish_attempt(
                        attempt_id,
                        "cancelled" if isinstance(exc, ExecutionExpired) else "failed",
                        response,
                        str(exc),
                    )
                self._trace(
                    TraceEvent(
                        trace_id=invocation_id,
                        stage=agent_name,
                        status="failed",
                        model=self.settings.model,
                        duration_ms=(time.perf_counter() - started) * 1000,
                        error=str(exc),
                        context_manifest=attempt_manifest,
                        **context,
                    )
                )
                if isinstance(exc, ExecutionExpired):
                    raise
                self._available = None
                if self.settings.llm_mode == "auto":
                    result = fallback()
                    self._trace(
                        TraceEvent(
                            trace_id=invocation_id,
                            stage=agent_name,
                            status="fallback",
                            model="deterministic-rules",
                            duration_ms=(time.perf_counter() - started) * 1000,
                            error=str(exc),
                            output_json=result.model_dump(mode="json"),
                            **context,
                        )
                    )
                    return result
                raise OllamaUnavailableError(f"{agent_name}: {exc}") from exc
        self._trace(
            TraceEvent(
                trace_id=invocation_id,
                stage=agent_name,
                status="failed",
                model=self.settings.model,
                duration_ms=(time.perf_counter() - started) * 1000,
                error=error,
                reflection_attempts=max_reflections,
                **context,
            )
        )
        if self.settings.llm_mode == "auto" and not raise_on_validation_exhausted:
            return fallback()
        raise StructuredOutputFailure(
            f"{agent_name} invalid after {max_reflections} reflections: {error[-300:]}",
            attempts=max_reflections + 1,
            last_output=response,
            traceback_text=error,
        )
