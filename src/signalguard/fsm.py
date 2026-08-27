"""Durable finite-state control plane for SignalGuard workflows."""

from __future__ import annotations

from dataclasses import dataclass

from .memory import MemoryStore
from .models import IncidentState, RunState


RUN_TRANSITIONS: dict[RunState, set[RunState]] = {
    RunState.CREATED: {RunState.INGESTED, RunState.FAILED},
    RunState.INGESTED: {RunState.CHUNKED, RunState.RETRY_WAIT, RunState.FAILED},
    RunState.CHUNKED: {RunState.TRIAGING, RunState.RETRY_WAIT, RunState.FAILED},
    RunState.TRIAGING: {RunState.EVIDENCE_SEARCHING, RunState.RETRY_WAIT, RunState.FAILED},
    RunState.EVIDENCE_SEARCHING: {RunState.DECIDING, RunState.RETRY_WAIT, RunState.FAILED},
    RunState.DECIDING: {RunState.GUARDING, RunState.RETRY_WAIT, RunState.FAILED},
    RunState.GUARDING: {
        RunState.DISPATCHING,
        RunState.WAITING_REVIEW,
        RunState.COMPLETED,
        RunState.FAILED,
    },
    RunState.DISPATCHING: {
        RunState.WAITING_REVIEW,
        RunState.COMPLETED,
        RunState.RETRY_WAIT,
        RunState.FAILED,
    },
    RunState.WAITING_REVIEW: {RunState.DISPATCHING, RunState.COMPLETED, RunState.FAILED},
    RunState.RETRY_WAIT: {
        RunState.INGESTED,
        RunState.TRIAGING,
        RunState.EVIDENCE_SEARCHING,
        RunState.DECIDING,
        RunState.DISPATCHING,
        RunState.FAILED,
    },
    RunState.COMPLETED: set(),
    RunState.FAILED: set(),
}


INCIDENT_TRANSITIONS: dict[IncidentState, set[IncidentState]] = {
    IncidentState.DISCOVERED: {IncidentState.EVIDENCE_PENDING},
    IncidentState.EVIDENCE_PENDING: {IncidentState.EVIDENCE_READY, IncidentState.HUMAN_REVIEW},
    IncidentState.EVIDENCE_READY: {IncidentState.DECISION_PENDING, IncidentState.HUMAN_REVIEW},
    IncidentState.DECISION_PENDING: {IncidentState.DECIDED, IncidentState.HUMAN_REVIEW},
    IncidentState.DECIDED: {
        IncidentState.SUPPRESSED,
        IncidentState.ALERT_PENDING,
        IncidentState.HUMAN_REVIEW,
    },
    IncidentState.ALERT_PENDING: {
        IncidentState.ALERTED,
        IncidentState.HUMAN_REVIEW,
        IncidentState.SUPPRESSED,
    },
    IncidentState.HUMAN_REVIEW: {
        IncidentState.SUPPRESSED,
        IncidentState.ALERT_PENDING,
        IncidentState.RESOLVED,
    },
    IncidentState.ALERTED: {IncidentState.RESOLVED},
    # A reviewer may correct an accidental rejection and reopen a P0/P1 alert.
    IncidentState.SUPPRESSED: {IncidentState.ALERT_PENDING, IncidentState.RESOLVED},
    IncidentState.RESOLVED: set(),
}


class InvalidTransition(RuntimeError):
    pass


@dataclass
class WorkflowStateManager:
    store: MemoryStore

    def create(self, batch_id: str, trace_id: str, config: dict | None = None) -> RunState:
        self.store.create_run(batch_id, trace_id, config)
        return self.store.get_run_state(batch_id) or RunState.CREATED

    def transition(
        self,
        batch_id: str,
        to_state: RunState,
        *,
        trigger_id: str = "",
        reason: str = "",
    ) -> RunState:
        current = self.store.get_run_state(batch_id)
        if current is None:
            raise InvalidTransition(f"unknown run {batch_id}")
        if current == to_state:
            return current
        if to_state not in RUN_TRANSITIONS[current]:
            raise InvalidTransition(f"run {batch_id}: {current.value} -> {to_state.value} denied")
        if not self.store.transition_run(
            batch_id, current, to_state, trigger_id=trigger_id, reason=reason
        ):
            actual = self.store.get_run_state(batch_id)
            raise InvalidTransition(
                f"run {batch_id} changed concurrently: expected {current.value}, got {actual}"
            )
        return to_state

    def fail(self, batch_id: str, error: str) -> RunState:
        current = self.store.get_run_state(batch_id)
        if current in {None, RunState.COMPLETED, RunState.FAILED}:
            return current or RunState.FAILED
        target = RunState.RETRY_WAIT if RunState.RETRY_WAIT in RUN_TRANSITIONS[current] else RunState.FAILED
        return self.transition(batch_id, target, reason=error[:2000])

    def set_incident(
        self,
        candidate_id: str,
        batch_id: str,
        state: IncidentState,
        *,
        previous: IncidentState | None = None,
        reason: str = "",
    ) -> None:
        actual = self.store.get_incident_state(candidate_id)
        if actual is None:
            if state != IncidentState.DISCOVERED:
                raise InvalidTransition(
                    f"incident {candidate_id}: initial state must be discovered, got {state.value}"
                )
            self.store.set_incident_state(candidate_id, batch_id, state, reason)
            return
        if actual == state:
            return
        if previous is not None and actual != previous:
            raise InvalidTransition(
                f"incident {candidate_id}: expected {previous.value}, got {actual.value}"
            )
        if state not in INCIDENT_TRANSITIONS[actual]:
            raise InvalidTransition(
                f"incident {candidate_id}: {actual.value} -> {state.value} denied"
            )
        self.store.set_incident_state(candidate_id, batch_id, state, reason)

    def recoverable(self) -> list[dict]:
        """Return durable run records that require resume or operator action."""
        return self.store.list_recoverable_runs()
