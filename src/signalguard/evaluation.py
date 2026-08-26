"""Deterministic golden-set evaluation and boundary reporting."""

from __future__ import annotations

import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

from .config import Settings
from .memory import MemoryStore
from .models import (
    EvaluationResult,
    EvidencePack,
    IncidentCandidate,
    ProductConfig,
    Severity,
)
from .service import PipelineService
from .policy import ACTIONS, LinUCBPolicy
from .sample_data import build_gold_cases


def _macro_f1(expected: list[str], predicted: list[str]) -> float:
    labels = [severity.value for severity in Severity]
    f1_scores: list[float] = []
    for label in labels:
        tp = sum(e == label and p == label for e, p in zip(expected, predicted))
        fp = sum(e != label and p == label for e, p in zip(expected, predicted))
        fn = sum(e == label and p != label for e, p in zip(expected, predicted))
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        f1_scores.append(
            2 * precision * recall / (precision + recall)
            if precision + recall
            else 0.0
        )
    return sum(f1_scores) / len(f1_scores)


def run_golden_evaluation(limit: int | None = None) -> EvaluationResult:
    started = time.perf_counter()
    cases = build_gold_cases()
    if limit:
        cases = cases[:limit]
    expected_labels: list[str] = []
    predicted_labels: list[str] = []
    p01_total = 0
    p01_found = 0
    structured = 0
    traceable = 0
    duplicate_total = 0
    duplicate_blocked = 0
    details = []
    with tempfile.TemporaryDirectory(prefix="signalguard-eval-") as temp_dir:
        base = Path(temp_dir)
        for case in cases:
            case_dir = base / case.case_id
            settings = Settings(
                db_path=case_dir / "eval.db",
                chroma_path=case_dir / "chroma",
                llm_mode="rules",
                embedding_model="hashing",
                policy_mode="fixed",
            )
            service = PipelineService(settings)
            try:
                report = service.submit(
                    case.items,
                    ProductConfig(
                        own_product="星河App",
                        competitors=["远航App", "光速App"],
                    ),
                    batch_id=case.case_id,
                )
                structured += 1
                matching = [
                    decision
                    for decision, pack in zip(report.decisions, report.evidence_packs)
                    if pack.candidate.category == case.expected_category
                ]
                decision = (
                    matching[0]
                    if matching
                    else report.decisions[0] if report.decisions else None
                )
                if decision:
                    predicted = decision.severity.value
                    evidence_set = {item.id for item in case.items}
                    if decision.evidence_ids and set(decision.evidence_ids).issubset(
                        evidence_set
                    ):
                        traceable += 1
                else:
                    predicted = Severity.P3.value
                    if not case.expected_alert:
                        traceable += 1
                expected_labels.append(case.expected_severity.value)
                predicted_labels.append(predicted)
                if case.expected_severity in {Severity.P0, Severity.P1}:
                    p01_total += 1
                    if decision and decision.severity in {Severity.P0, Severity.P1}:
                        p01_found += 1
                if case.duplicate_replay:
                    duplicate_total += 1
                    replay = service.submit(
                        case.items,
                        ProductConfig(
                            own_product="星河App",
                            competitors=["远航App", "光速App"],
                        ),
                        batch_id=case.case_id + "-replay",
                    )
                    if replay.decisions and all(
                        not item.should_alert for item in replay.decisions
                    ):
                        duplicate_blocked += 1
                details.append(
                    {
                        "case_id": case.case_id,
                        "description": case.description,
                        "expected": case.expected_severity.value,
                        "predicted": predicted,
                        "boundary_type": case.boundary_type,
                        "passed": predicted == case.expected_severity.value,
                    }
                )
            finally:
                service.close()
    total = len(cases)
    return EvaluationResult(
        total_cases=total,
        structured_success_rate=structured / total if total else 0.0,
        p01_recall=p01_found / p01_total if p01_total else 1.0,
        severity_macro_f1=_macro_f1(expected_labels, predicted_labels),
        duplicate_block_rate=(
            duplicate_blocked / duplicate_total if duplicate_total else 1.0
        ),
        evidence_trace_rate=traceable / total if total else 0.0,
        elapsed_seconds=time.perf_counter() - started,
        details=details,
    )


def run_policy_replay(epochs: int = 30) -> dict[str, float | int | list[int]]:
    """Compare learned routing with the fixed always-shallow baseline."""
    now = datetime.now(timezone.utc)
    scenarios: list[tuple[IncidentCandidate, EvidencePack, list[float]]] = []
    specs = [
        # negative, volume, sources, duplicate, conflict, confidence, core
        ("low", 0.0, 1, 0.1, False, 0.95, "产品体验", [2.2, 1.7, 1.4]),
        ("medium", 1.0, 5, 0.3, True, 0.70, "消息", [-1.0, 2.0, 1.0]),
        ("high", 1.0, 8, 0.1, True, 0.45, "支付", [-2.0, 0.5, 1.8]),
    ]
    for name, negative, count, duplicate, conflict, confidence, feature, rewards in specs:
        candidate = IncidentCandidate(
            candidate_id=f"replay-{name}",
            product="星河App",
            category="bug",
            feature=feature,
            symptom="测试事件",
            sentiment="negative" if negative else "neutral",
            confidence=confidence,
            evidence_ids=[f"evidence-{name}"],
            occurrence_count=count,
            first_seen=now,
            last_seen=now,
            summary=f"策略回放{name}",
        )
        pack = EvidencePack(
            candidate=candidate,
            raw_evidence=[],
            historical_hits=[],
            duplicate_probability=duplicate,
            source_count=2 if name != "low" else 1,
            has_conflict=conflict,
            sufficient=True,
            retrieval_strategy="local_shallow",
        )
        scenarios.append((candidate, pack, rewards))

    with tempfile.TemporaryDirectory(prefix="signalguard-policy-") as temp_dir:
        base = Path(temp_dir)
        store = MemoryStore(
            base / "policy.db",
            base / "chroma",
            "hashing",
        )
        policy = LinUCBPolicy(store, alpha=0.8)
        for _ in range(epochs):
            for candidate, pack, rewards in scenarios:
                choice = policy.select(candidate, pack)
                policy.update(
                    choice.action,
                    choice.features,
                    rewards[choice.action_index],
                )
        learned_reward = 0.0
        baseline_reward = 0.0
        for candidate, pack, rewards in scenarios:
            choice = policy.select(candidate, pack)
            learned_reward += rewards[choice.action_index]
            baseline_reward += rewards[0]
        snapshot = policy.snapshot()
        store.close()
    return {
        "epochs": epochs,
        "learned_reward": learned_reward,
        "fixed_shallow_reward": baseline_reward,
        "improvement": learned_reward - baseline_reward,
        "action_counts": snapshot["counts"],
    }


def main() -> None:
    print(run_golden_evaluation().model_dump_json(indent=2))


if __name__ == "__main__":
    main()
