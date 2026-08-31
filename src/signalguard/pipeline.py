"""Asynchronous Queue-based orchestration for the three SignalGuard Agents."""

from __future__ import annotations

import asyncio
import time
from datetime import datetime, timezone
from uuid import uuid4

from .agents import DecisionAgent, EvidenceAgent, TriageAgent, apply_hard_rules
from .alerts import FeishuNotifier
from .config import Settings
from .context import ContextCompiler
from .fsm import WorkflowStateManager
from .ingestion import deduplicate_items, make_map_batches, make_semantic_chunks
from .llm_runtime import LLMRuntime
from .memory import MemoryStore
from .message_bus import AsyncMessageBus, current_agent_message
from .models import (
    AgentMessage,
    AgentName,
    AlertDecision,
    CandidateBatch,
    ChunkBatch,
    DecisionFailure,
    EvidencePack,
    EvidenceRequest,
    FeedbackEvent,
    FeedbackLabel,
    IncidentCandidate,
    IncidentState,
    MessageType,
    ProductConfig,
    RawItem,
    RunReport,
    RunState,
    TraceEvent,
)
from .policy import FixedRoutingPolicy, LinUCBPolicy
from .tools import build_default_tooling


class SignalGuardPipeline:
    def __init__(self, settings: Settings | None = None):
        self.settings = settings or Settings.from_env()
        self.store = MemoryStore(
            self.settings.db_path,
            self.settings.chroma_path,
            self.settings.embedding_model,
        )
        self.runtime = LLMRuntime(self.settings)
        self.tool_registry, self.tool_executor = build_default_tooling(self.store)
        self.fsm = WorkflowStateManager(self.store)
        self.triage_agent = TriageAgent(
            self.runtime,
            ContextCompiler(self.settings.context_window),
            self.store,
        )
        self.evidence_agent = EvidenceAgent(
            self.runtime, self.store, tool_executor=self.tool_executor
        )
        self.decision_agent = DecisionAgent(
            self.runtime, ContextCompiler(self.settings.context_window), self.store
        )
        self.policy = (
            LinUCBPolicy(self.store, enabled=True)
            if self.settings.policy_mode == "linucb"
            else FixedRoutingPolicy(self.store)
        )
        self.notifier = FeishuNotifier(self.settings, self.store)
        self.bus = AsyncMessageBus(
            self.store,
            maxsize=self.settings.queue_maxsize,
            timeout=self.settings.agent_timeout_seconds,
            max_retries=self.settings.message_max_retries,
        )
        self.llm_semaphore = asyncio.Semaphore(1)
        self._started = False
        self._closed = False

    async def start(self) -> None:
        if self._started:
            return
        self.bus.register(AgentName.TRIAGE, self._handle_triage)
        self.bus.register(AgentName.EVIDENCE, self._handle_evidence)
        self.bus.register(AgentName.DECISION, self._handle_decision)
        await self.bus.start()
        self._started = True

    async def shutdown(self) -> None:
        if self._closed:
            return
        await self.bus.stop()
        self.tool_executor.close()
        self.store.close()
        self._started = False
        self._closed = True

    async def _handle_triage(self, payload):
        if not isinstance(payload, ChunkBatch):
            raise TypeError("TriageAgent only accepts ChunkBatch")
        envelope = current_agent_message()
        async with self.llm_semaphore:
            candidates = await asyncio.to_thread(
                self.triage_agent.run,
                payload.chunks,
                invocation_id=envelope.message_id if envelope else "",
                run_trace_id=envelope.trace_id if envelope else "",
                batch_id=envelope.batch_id if envelope else "",
            )
        return CandidateBatch(candidates=candidates)

    async def _handle_evidence(self, payload):
        if not isinstance(payload, EvidenceRequest):
            raise TypeError("EvidenceAgent only accepts EvidenceRequest")
        envelope = current_agent_message()
        async with self.llm_semaphore:
            return await asyncio.to_thread(
                self.evidence_agent.run,
                payload.candidate,
                strategy=payload.strategy,
                as_of=payload.as_of,
                trace_id=payload.trace_id,
                batch_id=payload.batch_id,
                invocation_id=envelope.message_id if envelope else "",
                run_trace_id=envelope.trace_id if envelope else payload.trace_id,
            )

    async def _handle_decision(self, payload):
        if not isinstance(payload, EvidencePack):
            raise TypeError("DecisionAgent only accepts EvidencePack")
        envelope = current_agent_message()
        async with self.llm_semaphore:
            return await asyncio.to_thread(
                self.decision_agent.run,
                payload,
                invocation_id=envelope.message_id if envelope else "",
                run_trace_id=envelope.trace_id if envelope else payload.trace_id,
                batch_id=envelope.batch_id if envelope else payload.batch_id,
            )

    @staticmethod
    def _merge_candidates(candidates: list[IncidentCandidate]) -> list[IncidentCandidate]:
        grouped: dict[tuple[str, object, str, str, str], list[IncidentCandidate]] = {}
        for candidate in candidates:
            key = (
                candidate.product, candidate.category, candidate.feature,
                candidate.symptom, candidate.version,
            )
            grouped.setdefault(key, []).append(candidate)
        merged: list[IncidentCandidate] = []
        for key, members in grouped.items():
            evidence_ids = list(dict.fromkeys(
                evidence for member in members for evidence in member.evidence_ids
            ))
            base = max(members, key=lambda item: item.confidence)
            merged.append(base.model_copy(update={
                "candidate_id": f"cand-{uuid4().hex[:16]}",
                "evidence_ids": evidence_ids,
                "occurrence_count": len(evidence_ids),
                "first_seen": min(item.first_seen for item in members),
                "last_seen": max(item.last_seen for item in members),
                "confidence": min(0.98, max(item.confidence for item in members) + 0.02 * (len(members) - 1)),
                "summary": (
                    f"{key[0]} {key[4] or '未知版本'}："
                    f"{key[2].value}出现{key[3].value}，"
                    f"共{len(evidence_ids)}条证据"
                ),
            }))
        return merged

    async def _request_evidence(
        self,
        candidate: IncidentCandidate,
        strategy: str,
        batch_id: str,
        trace_id: str,
        as_of: datetime,
    ) -> EvidencePack:
        result = await self.bus.request(
            batch_id=batch_id,
            trace_id=trace_id,
            recipient=AgentName.EVIDENCE,
            message_type=MessageType.EVIDENCE_REQUEST,
            payload=EvidenceRequest(
                candidate=candidate,
                strategy=strategy,
                as_of=as_of,
                trace_id=trace_id,
                batch_id=batch_id,
            ),
        )
        if not isinstance(result, EvidencePack):
            raise TypeError("EvidenceAgent returned an invalid payload")
        return result

    async def _collect_evidence(
        self,
        candidate: IncidentCandidate,
        batch_id: str,
        trace_id: str,
        as_of: datetime,
    ) -> tuple[EvidencePack, object]:
        self.store.save_candidate(candidate)
        self.fsm.set_incident(candidate.candidate_id, batch_id, IncidentState.DISCOVERED)
        self.fsm.set_incident(
            candidate.candidate_id,
            batch_id,
            IncidentState.EVIDENCE_PENDING,
            previous=IncidentState.DISCOVERED,
        )
        preliminary = await self._request_evidence(
            candidate, "local_shallow", batch_id, trace_id, as_of
        )
        choice = self.policy.select(candidate, preliminary)
        pack = preliminary if choice.action == "local_shallow" else await self._request_evidence(
            candidate, choice.action, batch_id, trace_id, as_of
        )
        self.fsm.set_incident(
            candidate.candidate_id,
            batch_id,
            IncidentState.EVIDENCE_READY,
            previous=IncidentState.EVIDENCE_PENDING,
        )
        return pack, choice

    async def _decide_candidate(
        self, pack: EvidencePack, choice: object, batch_id: str, trace_id: str
    ) -> tuple[EvidencePack, AlertDecision, object]:
        self.fsm.set_incident(
            pack.candidate.candidate_id,
            batch_id,
            IncidentState.DECISION_PENDING,
            previous=IncidentState.EVIDENCE_READY,
        )
        result = await self.bus.request(
            batch_id=batch_id,
            trace_id=trace_id,
            recipient=AgentName.DECISION,
            message_type=MessageType.DECISION_REQUEST,
            payload=pack,
        )
        if isinstance(result, DecisionFailure):
            failed_message = AgentMessage(
                message_id=f"msg-{uuid4().hex[:16]}",
                trace_id=trace_id,
                batch_id=batch_id,
                sender=AgentName.DECISION,
                recipient=AgentName.OUTPUT,
                message_type=MessageType.DECISION_FAILURE,
                payload=result,
                attempt=result.attempts,
            )
            await self.bus.record_dead_letter(failed_message)
            decision = self.decision_agent.manual_fallback(pack, result)
        elif isinstance(result, AlertDecision):
            decision = result
        else:
            raise TypeError("DecisionAgent returned an invalid payload")
        decision = decision.model_copy(update={
            "strategy": choice.action,
            "policy_features": choice.features,
        })
        self.fsm.set_incident(
            pack.candidate.candidate_id,
            batch_id,
            IncidentState.DECIDED,
            previous=IncidentState.DECISION_PENDING,
        )
        return pack, decision, choice

    def _guard_candidate(
        self, pack: EvidencePack, decision: AlertDecision, batch_id: str
    ) -> tuple[EvidencePack, AlertDecision, dict]:
        decision = apply_hard_rules(decision, pack)
        if self.store.decision_exists(decision.fingerprint):
            decision = decision.model_copy(update={
                "should_alert": False,
                "reason": decision.reason + "；事件指纹已存在，禁止重复发送",
            })
            incident_state = IncidentState.SUPPRESSED
        else:
            self.store.save_decision(decision, pack.candidate.summary)
            incident_state = (
                IncidentState.HUMAN_REVIEW
                if decision.requires_human_review
                else IncidentState.ALERT_PENDING
                if decision.should_alert
                else IncidentState.SUPPRESSED
            )
        self.fsm.set_incident(
            pack.candidate.candidate_id,
            batch_id,
            incident_state,
            previous=IncidentState.DECIDED,
            reason=decision.reason,
        )
        notification_decision = (
            decision.model_copy(update={"should_alert": False})
            if decision.requires_human_review
            else decision
        )
        _, preview = self.notifier.enqueue(notification_decision, pack)
        return pack, decision, preview

    async def run_async(
        self,
        items: list[RawItem],
        product_config: ProductConfig,
        *,
        batch_id: str | None = None,
    ) -> RunReport:
        await self.start()
        started = time.perf_counter()
        run_started_at = datetime.now(timezone.utc)
        batch_id = batch_id or f"batch-{uuid4().hex[:12]}"
        trace_id = f"trace-{uuid4().hex[:16]}"
        initial_state = self.fsm.create(
            batch_id,
            trace_id,
            {"product_config": product_config.model_dump(mode="json"),
             "model": self.settings.model, "context_window": self.settings.context_window},
        )
        if initial_state not in {RunState.CREATED, RunState.RETRY_WAIT}:
            raise RuntimeError(
                f"run {batch_id} is {initial_state.value}; use a new batch id or resume a retryable run"
            )
        trace_start = len(self.runtime.traces)
        try:
            clean_items, _ = deduplicate_items(items)
            self.store.save_raw_items(clean_items)
            self.store.link_run_items(batch_id, clean_items)
            self.fsm.transition(batch_id, RunState.INGESTED)
            chunks = make_semantic_chunks(clean_items)
            self.store.save_chunks(chunks)
            self.fsm.transition(batch_id, RunState.CHUNKED)
            self.fsm.transition(batch_id, RunState.TRIAGING)

            triage_requests = [
                self.bus.request(
                    batch_id=batch_id,
                    trace_id=trace_id,
                    recipient=AgentName.TRIAGE,
                    message_type=MessageType.TRIAGE_REQUEST,
                    payload=ChunkBatch(chunks=batch),
                )
                for batch in make_map_batches(chunks)
            ]
            triage_results = await asyncio.gather(*triage_requests) if triage_requests else []
            partial_candidates = [
                candidate
                for result in triage_results
                if isinstance(result, CandidateBatch)
                for candidate in result.candidates
            ]
            merged_candidates = self._merge_candidates(partial_candidates)
            gated = TriageAgent.gate_candidates(
                merged_candidates,
                input_insight_count=sum(
                    candidate.occurrence_count for candidate in partial_candidates
                ),
            )
            candidates = gated.candidates
            self.runtime.traces.append(TraceEvent(
                trace_id=trace_id,
                stage="TriageReduce",
                status="completed",
                input_summary=(
                    f"{len(partial_candidates)} partial candidates from "
                    f"{len(triage_results)} map batches"
                ),
                output_json={
                    "partial_candidates": len(partial_candidates),
                    "merged_candidates": len(merged_candidates),
                    "accepted_candidates": len(candidates),
                    "filtered_candidates": gated.filtered_candidate_count,
                    "gate_reasons": gated.gate_reasons,
                },
                duration_ms=0,
                model="deterministic-python",
                batch_id=batch_id,
                run_trace_id=trace_id,
                prompt_version="triage-reduce-v1",
                skill_name="triage_incident",
                skill_version="1.0.0",
            ))

            self.fsm.transition(batch_id, RunState.EVIDENCE_SEARCHING)
            evidence_results = await asyncio.gather(*[
                self._collect_evidence(candidate, batch_id, trace_id, run_started_at)
                for candidate in candidates
            ]) if candidates else []

            self.fsm.transition(batch_id, RunState.DECIDING)
            decision_results = await asyncio.gather(*[
                self._decide_candidate(pack, choice, batch_id, trace_id)
                for pack, choice in evidence_results
            ]) if evidence_results else []

            self.fsm.transition(batch_id, RunState.GUARDING)
            processed = [
                self._guard_candidate(pack, decision, batch_id)
                for pack, decision, _choice in decision_results
            ]
            packs = [item[0] for item in processed]
            decisions = [item[1] for item in processed]
            previews = [item[2] for item in processed]

            has_dispatch = any(
                item.should_alert and not item.requires_human_review for item in decisions
            )
            has_review = any(item.requires_human_review for item in decisions)
            if has_dispatch:
                self.fsm.transition(batch_id, RunState.DISPATCHING)
                if self.settings.allow_real_alerts and self.settings.feishu_webhook:
                    dispatch_results = await asyncio.to_thread(self.notifier.dispatch_pending)
                    for decision in decisions:
                        if dispatch_results.get(decision.decision_id) == "sent":
                            self.fsm.set_incident(
                                decision.candidate_id,
                                batch_id,
                                IncidentState.ALERTED,
                                previous=IncidentState.ALERT_PENDING,
                                reason="outbox dispatched",
                            )
                self.fsm.transition(
                    batch_id,
                    RunState.WAITING_REVIEW if has_review else RunState.COMPLETED,
                )
            elif has_review:
                self.fsm.transition(batch_id, RunState.WAITING_REVIEW)
            else:
                self.fsm.transition(batch_id, RunState.COMPLETED)

            traces = self.runtime.traces[trace_start:]
            for trace in traces:
                self.store.save_trace(trace.model_copy(update={
                    "batch_id": trace.batch_id or batch_id,
                    "run_trace_id": trace.run_trace_id or trace_id,
                }))
            final_state = self.store.get_run_state(batch_id) or RunState.COMPLETED
            return RunReport(
                batch_id=batch_id,
                imported_count=len(items),
                deduplicated_count=len(clean_items),
                chunk_count=len(chunks),
                candidates=candidates,
                evidence_packs=packs,
                decisions=decisions,
                traces=traces,
                elapsed_seconds=time.perf_counter() - started,
                alert_previews=previews,
                final_state=final_state,
            )
        except Exception as exc:
            self.fsm.fail(batch_id, f"{type(exc).__name__}: {exc}")
            raise

    async def resume_async(self, batch_id: str) -> RunReport:
        """Re-run a persisted retryable batch using its original normalized inputs."""
        state = self.store.get_run_state(batch_id)
        if state is None:
            raise KeyError(f"unknown run {batch_id}")
        if state not in {RunState.RETRY_WAIT}:
            state = self.fsm.fail(batch_id, "operator requested durable resume")
        if state != RunState.RETRY_WAIT:
            raise RuntimeError(f"run {batch_id} is not retryable: {state.value}")
        items, config = self.store.load_run(batch_id)
        product_config = ProductConfig.model_validate(config.get("product_config", {}))
        return await self.run_async(items, product_config, batch_id=batch_id)

    def record_feedback(
        self, decision: AlertDecision, label: FeedbackLabel, comment: str = ""
    ) -> FeedbackEvent:
        previous = self.store.get_current_feedback(decision.decision_id)
        if previous and previous.label == label:
            return previous
        reward = self.policy.reward_for(label, decision.strategy)
        feedback = FeedbackEvent(
            feedback_id=f"feedback-{uuid4().hex[:16]}",
            decision_id=decision.decision_id,
            label=label,
            reward=reward,
            comment=comment,
            strategy=decision.strategy,
            policy_features=decision.policy_features,
            supersedes_feedback_id=(previous.feedback_id if previous else ""),
            revision=(
                len(self.store.list_feedback_history(decision.decision_id)) + 1
            ),
            created_at=datetime.now(timezone.utc),
        )
        stored_previous, changed = self.store.save_feedback(feedback)
        if not changed:
            return stored_previous or feedback
        policy_previous = stored_previous
        if policy_previous and (
            not policy_previous.strategy or not policy_previous.policy_features
        ):
            # Feedback rows written before the revision schema did not retain
            # routing features. The incident still has the exact original input.
            policy_previous = policy_previous.model_copy(update={
                "strategy": decision.strategy,
                "policy_features": decision.policy_features,
            })
        self.policy.replace_feedback(policy_previous, feedback)
        batch_id = self.store.incident_batch(decision.candidate_id)
        if batch_id:
            current_incident_state = self.store.get_incident_state(decision.candidate_id)
            if label in {FeedbackLabel.FALSE_POSITIVE, FeedbackLabel.DUPLICATE}:
                if current_incident_state == IncidentState.ALERTED:
                    self.fsm.set_incident(
                        decision.candidate_id, batch_id, IncidentState.RESOLVED,
                        previous=current_incident_state,
                        reason=f"human feedback: {label.value}",
                    )
                elif current_incident_state in {
                    IncidentState.HUMAN_REVIEW,
                    IncidentState.ALERT_PENDING,
                    IncidentState.DECIDED,
                }:
                    self.fsm.set_incident(
                        decision.candidate_id, batch_id, IncidentState.SUPPRESSED,
                        previous=current_incident_state,
                        reason=f"human feedback: {label.value}",
                    )
            elif label == FeedbackLabel.RESOLVED:
                if current_incident_state in {
                    IncidentState.HUMAN_REVIEW,
                    IncidentState.ALERT_PENDING,
                }:
                    self.fsm.set_incident(
                        decision.candidate_id, batch_id, IncidentState.SUPPRESSED,
                        previous=current_incident_state,
                        reason="closed before dispatch",
                    )
                    current_incident_state = IncidentState.SUPPRESSED
                self.fsm.set_incident(
                    decision.candidate_id, batch_id, IncidentState.RESOLVED,
                    previous=current_incident_state,
                    reason="human marked resolved",
                )
            elif (
                label == FeedbackLabel.VALID
                and decision.requires_human_review
                and current_incident_state in {
                    IncidentState.HUMAN_REVIEW,
                    IncidentState.SUPPRESSED,
                }
            ):
                if decision.severity not in {Severity.P0, Severity.P1}:
                    self.fsm.set_incident(
                        decision.candidate_id, batch_id, IncidentState.SUPPRESSED,
                        previous=current_incident_state,
                        reason="human confirmed event; severity does not require instant alert",
                    )
                    candidate = None
                else:
                    candidate = self.store.get_candidate(decision.candidate_id)
                if candidate is None:
                    pass
                else:
                    self.fsm.set_incident(
                        decision.candidate_id, batch_id, IncidentState.ALERT_PENDING,
                        previous=current_incident_state,
                        reason="human approved alert",
                    )
                    approved = decision.model_copy(update={
                        "requires_human_review": False,
                        "should_alert": True,
                    })
                    pack = EvidencePack(
                        candidate=candidate,
                        raw_evidence=self.store.get_raw_items(decision.evidence_ids),
                        historical_hits=[],
                        duplicate_probability=0,
                        source_count=0,
                        sufficient=True,
                        retrieval_strategy="local_deep",
                        batch_id=batch_id,
                    )
                    status, _ = self.notifier.notify(approved, pack)
                    if status == "sent":
                        self.fsm.set_incident(
                            decision.candidate_id, batch_id, IncidentState.ALERTED,
                            previous=IncidentState.ALERT_PENDING,
                            reason="approved alert sent",
                        )
            if (
                self.store.pending_review_count(batch_id) == 0
                and self.store.get_run_state(batch_id) == RunState.WAITING_REVIEW
            ):
                self.fsm.transition(batch_id, RunState.COMPLETED, reason="human review complete")
        return feedback
