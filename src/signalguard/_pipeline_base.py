"""Internal shared Agent construction, typed handlers and feedback operations."""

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
from .runtime_v2 import LLMRuntime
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
    Severity,
)
from .policy import FixedRoutingPolicy, LinUCBPolicy
from .tools import build_default_tooling


class SignalGuardPipeline:
    def __init__(self, settings: Settings | None = None):
        self.sync_tasks = set()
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
        if self.sync_tasks:
            await asyncio.gather(*self.sync_tasks, return_exceptions=True)
        self.tool_executor.close()
        self.store.close()
        self._started = False
        self._closed = True

    async def _blocking(self, function, *args, **kwargs):
        task = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
        self.sync_tasks.add(task)
        task.add_done_callback(self.sync_tasks.discard)
        return await asyncio.shield(task)

    async def _handle_triage(self, payload):
        if not isinstance(payload, ChunkBatch):
            raise TypeError("TriageAgent only accepts ChunkBatch")
        envelope = current_agent_message()
        from .execution import CURRENT_SCOPE, check_cancelled

        waiting = time.perf_counter()
        async with self.llm_semaphore:
            check_cancelled()
            if CURRENT_SCOPE.get():
                CURRENT_SCOPE.get().llm_wait_ms = 1000 * (time.perf_counter() - waiting)
            candidates = await self._blocking(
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
        from .execution import CURRENT_SCOPE, check_cancelled

        waiting = time.perf_counter()
        async with self.llm_semaphore:
            check_cancelled()
            if CURRENT_SCOPE.get():
                CURRENT_SCOPE.get().llm_wait_ms = 1000 * (time.perf_counter() - waiting)
            return await self._blocking(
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
        from .execution import CURRENT_SCOPE, check_cancelled

        waiting = time.perf_counter()
        async with self.llm_semaphore:
            check_cancelled()
            if CURRENT_SCOPE.get():
                CURRENT_SCOPE.get().llm_wait_ms = 1000 * (time.perf_counter() - waiting)
            return await self._blocking(
                self.decision_agent.run,
                payload,
                invocation_id=envelope.message_id if envelope else "",
                run_trace_id=envelope.trace_id if envelope else payload.trace_id,
                batch_id=envelope.batch_id if envelope else payload.batch_id,
            )

    @staticmethod
    def _merge_candidates(
        candidates: list[IncidentCandidate],
    ) -> list[IncidentCandidate]:
        if candidates and all(item.insights for item in candidates):
            return TriageAgent._reduce_insights(
                sorted(
                    [
                        insight
                        for candidate in candidates
                        for insight in candidate.insights
                    ],
                    key=lambda item: (item.chunk_id, item.extracted_fact),
                ),
                apply_gate=False,
            ).candidates
        grouped: dict[tuple[str, object, str, str, str], list[IncidentCandidate]] = {}
        for candidate in candidates:
            key = (
                candidate.product,
                candidate.category,
                candidate.feature,
                candidate.symptom,
                candidate.version,
            )
            grouped.setdefault(key, []).append(candidate)
        merged: list[IncidentCandidate] = []
        for key, members in grouped.items():
            evidence_ids = list(
                dict.fromkeys(
                    evidence for member in members for evidence in member.evidence_ids
                )
            )
            base = max(members, key=lambda item: item.confidence)
            merged.append(
                base.model_copy(
                    update={
                        "candidate_id": f"cand-{uuid4().hex[:16]}",
                        "evidence_ids": evidence_ids,
                        "occurrence_count": len(evidence_ids),
                        "first_seen": min(item.first_seen for item in members),
                        "last_seen": max(item.last_seen for item in members),
                        "confidence": min(
                            0.98,
                            max(item.confidence for item in members)
                            + 0.02 * (len(members) - 1),
                        ),
                        "summary": (
                            f"{key[0]} {key[4] or '未知版本'}："
                            f"{key[2].value}出现{key[3].value}，"
                            f"共{len(evidence_ids)}条证据"
                        ),
                    }
                )
            )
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
        self.fsm.set_incident(
            candidate.candidate_id, batch_id, IncidentState.DISCOVERED
        )
        self.fsm.set_incident(
            candidate.candidate_id,
            batch_id,
            IncidentState.EVIDENCE_PENDING,
            previous=IncidentState.DISCOVERED,
        )
        if self.settings.policy_mode == "fixed":
            pack = await self._request_evidence(
                candidate, "local_deep", batch_id, trace_id, as_of
            )
            choice = self.policy.select(candidate, pack)
            self.fsm.set_incident(
                candidate.candidate_id,
                batch_id,
                IncidentState.EVIDENCE_READY,
                previous=IncidentState.EVIDENCE_PENDING,
            )
            return pack, choice
        preliminary = await self._request_evidence(
            candidate, "local_shallow", batch_id, trace_id, as_of
        )
        choice = self.policy.select(candidate, preliminary)
        pack = (
            preliminary
            if choice.action == "local_shallow"
            else await self._request_evidence(
                candidate, choice.action, batch_id, trace_id, as_of
            )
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
        decision = decision.model_copy(
            update={
                "strategy": choice.action,
                "policy_features": choice.features,
            }
        )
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
        episode = self.store.episode_fingerprint(decision.fingerprint, pack.candidate.first_seen)
        if episode != decision.fingerprint:
            decision = decision.model_copy(update={
                "fingerprint": episode,
                "requires_human_review": True,
                "reason": decision.reason + "；旧事件已解决，新证据形成复发轮次，需人工复核",
            })
        if self.store.decision_exists(decision.fingerprint):
            decision = decision.model_copy(
                update={
                    "should_alert": False,
                    "reason": decision.reason + "；事件指纹已存在，禁止重复发送",
                }
            )
            incident_state = IncidentState.SUPPRESSED
        else:
            self.store.save_decision(decision, pack.candidate.summary)
            incident_state = (
                IncidentState.HUMAN_REVIEW
                if decision.requires_human_review
                else (
                    IncidentState.ALERT_PENDING
                    if decision.should_alert
                    else IncidentState.SUPPRESSED
                )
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
            revision=(len(self.store.list_feedback_history(decision.decision_id)) + 1),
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
            policy_previous = policy_previous.model_copy(
                update={
                    "strategy": decision.strategy,
                    "policy_features": decision.policy_features,
                }
            )
        self.policy.replace_feedback(policy_previous, feedback)
        batch_id = self.store.incident_batch(decision.candidate_id)
        if batch_id:
            current_incident_state = self.store.get_incident_state(
                decision.candidate_id
            )
            if label in {FeedbackLabel.FALSE_POSITIVE, FeedbackLabel.DUPLICATE}:
                if current_incident_state == IncidentState.ALERTED:
                    self.fsm.set_incident(
                        decision.candidate_id,
                        batch_id,
                        IncidentState.RESOLVED,
                        previous=current_incident_state,
                        reason=f"human feedback: {label.value}",
                    )
                elif current_incident_state in {
                    IncidentState.HUMAN_REVIEW,
                    IncidentState.ALERT_PENDING,
                    IncidentState.DECIDED,
                }:
                    self.fsm.set_incident(
                        decision.candidate_id,
                        batch_id,
                        IncidentState.SUPPRESSED,
                        previous=current_incident_state,
                        reason=f"human feedback: {label.value}",
                    )
            elif label == FeedbackLabel.RESOLVED:
                if current_incident_state in {
                    IncidentState.HUMAN_REVIEW,
                    IncidentState.ALERT_PENDING,
                }:
                    self.fsm.set_incident(
                        decision.candidate_id,
                        batch_id,
                        IncidentState.SUPPRESSED,
                        previous=current_incident_state,
                        reason="closed before dispatch",
                    )
                    current_incident_state = IncidentState.SUPPRESSED
                self.fsm.set_incident(
                    decision.candidate_id,
                    batch_id,
                    IncidentState.RESOLVED,
                    previous=current_incident_state,
                    reason="human marked resolved",
                )
            elif (
                label == FeedbackLabel.VALID
                and decision.requires_human_review
                and current_incident_state
                in {
                    IncidentState.HUMAN_REVIEW,
                    IncidentState.SUPPRESSED,
                }
            ):
                if decision.severity not in {Severity.P0, Severity.P1}:
                    self.fsm.set_incident(
                        decision.candidate_id,
                        batch_id,
                        IncidentState.SUPPRESSED,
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
                        decision.candidate_id,
                        batch_id,
                        IncidentState.ALERT_PENDING,
                        previous=current_incident_state,
                        reason="human approved alert",
                    )
                    approved = decision.model_copy(
                        update={
                            "requires_human_review": False,
                            "should_alert": True,
                        }
                    )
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
                    status, _ = self.notifier.enqueue(approved, pack)
                    if status == "sent":
                        self.fsm.set_incident(
                            decision.candidate_id,
                            batch_id,
                            IncidentState.ALERTED,
                            previous=IncidentState.ALERT_PENDING,
                            reason="approved alert sent",
                        )
            if (
                self.store.pending_review_count(batch_id) == 0
                and self.store.get_run_state(batch_id) == RunState.WAITING_REVIEW
            ):
                self.fsm.transition(
                    batch_id, RunState.COMPLETED, reason="human review complete"
                )
        return feedback
