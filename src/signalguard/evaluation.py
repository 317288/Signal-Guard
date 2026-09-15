"""Deterministic golden-set evaluation and boundary reporting."""

from __future__ import annotations

import tempfile
import time
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from .config import Settings
from .memory import MemoryStore
from .models import (
    EvaluationResult,
    EvidencePack,
    SymptomType,
    IncidentCandidate,
    ProductConfig,
    Severity,
)
from .service import PipelineService
from .policy import ACTIONS, LinUCBPolicy
from .sample_data import build_gold_cases


def _safe_git_commit() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
            timeout=5,
        ).stdout.strip()
    except Exception:
        return "unknown"


def evaluation_metadata(settings: Settings, suite: str) -> dict:
    return {
        "suite": suite,
        "test_set_version": "golden20-v2",
        "git_commit": _safe_git_commit(),
        "model": settings.model,
        "llm_mode": settings.llm_mode,
        "context_window": settings.context_window,
        "embedding_model": settings.embedding_model,
        "policy_mode": settings.policy_mode,
        "prompt_versions": {
            "triage": "triage-v3",
            "evidence": "evidence-v2",
            "decision": "decision-v3",
        },
        "skill_versions": {
            "triage_incident": "1.0.0",
            "verify_incident_evidence": "1.0.0",
            "decide_alert_severity": "1.0.0",
        },
        "random_seed": 0,
        "peak_gpu_memory_mib": None,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


def persist_evaluation_result(
    payload: dict, output_dir: Path = Path("./data/runtime/evaluations")
) -> Path:
    output_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    suite = str(payload.get("suite", "evaluation")).replace("/", "-")
    path = output_dir / f"{stamp}-{suite}.json"
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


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
            2 * precision * recall / (precision + recall) if precision + recall else 0.0
        )
    return sum(f1_scores) / len(f1_scores)


def run_golden_evaluation(
    limit: int | None = None,
    *,
    settings: Settings | None = None,
    llm_mode: str | None = None,
    persist: bool = False,
    output_dir: Path = Path("./data/runtime/evaluations"),
) -> EvaluationResult:
    """Run the same labeled Golden 20 through rules or the full three-Agent LLM path."""
    started = time.perf_counter()
    cases = build_gold_cases()
    if limit:
        cases = cases[:limit]
    expected_labels: list[str] = []
    predicted_labels: list[str] = []
    p01_total = 0
    p01_found = 0
    base_settings = settings or Settings(
        llm_mode="rules", embedding_model="hashing", policy_mode="fixed"
    )
    mode = llm_mode or base_settings.llm_mode
    structured = 0
    traceable = 0
    duplicate_total = 0
    duplicate_blocked = 0
    details: list[dict] = []
    detection_correct = category_correct = impact_correct = 0
    sentiment_correct = sarcasm_correct = conflict_correct = 0
    semantic_total = conflict_total = 0
    alert_tp = alert_fp = alert_fn = 0
    with tempfile.TemporaryDirectory(prefix="signalguard-eval-") as temp_dir:
        base = Path(temp_dir)
        for case in cases:
            case_dir = base / case.case_id
            case_settings = base_settings.model_copy(
                update={
                    "db_path": case_dir / "eval.db",
                    "chroma_path": case_dir / "chroma",
                    "llm_mode": mode,
                    "embedding_model": "hashing",
                    "policy_mode": "fixed",
                    "allow_real_alerts": False,
                    "feishu_webhook": "",
                }
            )
            service = PipelineService(case_settings)
            try:
                error = ""
                try:
                    report = service.submit(
                        case.items,
                        ProductConfig(
                            own_product="星河App",
                            competitors=["远航App", "光速App"],
                        ),
                        batch_id=case.case_id,
                    )
                except Exception as exc:
                    report = None
                    error = f"{type(exc).__name__}: {exc}"
                if report is not None:
                    if mode == "rules" or (
                        report.traces
                        and all(trace.status == "completed" for trace in report.traces)
                    ):
                        structured += 1
                candidates = report.candidates if report else []
                candidate = next(
                    (
                        item
                        for item in candidates
                        if item.category == case.expected_category
                    ),
                    candidates[0] if candidates else None,
                )
                detected = candidate is not None
                detection_ok = detected == case.expected_detected
                detection_correct += int(detection_ok)
                category_prediction = candidate.category.value if candidate else "none"
                category_ok = (
                    category_prediction == case.expected_category.value
                    if case.expected_detected
                    else not detected
                )
                category_correct += int(category_ok)
                pack = next(
                    (
                        item
                        for item in (report.evidence_packs if report else [])
                        if candidate
                        and item.candidate.candidate_id == candidate.candidate_id
                    ),
                    None,
                )
                decision = next(
                    (
                        item
                        for item in (report.decisions if report else [])
                        if candidate and item.candidate_id == candidate.candidate_id
                    ),
                    None,
                )
                if decision:
                    predicted = decision.severity.value
                    from .ingestion import freeze_items

                    evidence_set = {item.id for item in freeze_items(case.items)}
                    evidence_valid = bool(
                        decision.evidence_ids
                        and set(decision.evidence_ids).issubset(evidence_set)
                    )
                    if evidence_valid:
                        traceable += 1
                else:
                    predicted = Severity.P3.value
                    evidence_valid = not case.expected_detected
                    if evidence_valid:
                        traceable += 1
                expected_labels.append(case.expected_severity.value)
                predicted_labels.append(predicted)
                if case.expected_severity in {Severity.P0, Severity.P1}:
                    p01_total += 1
                    if decision and decision.severity in {Severity.P0, Severity.P1}:
                        p01_found += 1
                predicted_alert = bool(decision and decision.should_alert)
                if predicted_alert and case.expected_alert:
                    alert_tp += 1
                elif predicted_alert and not case.expected_alert:
                    alert_fp += 1
                elif not predicted_alert and case.expected_alert:
                    alert_fn += 1
                if candidate and case.expected_detected:
                    semantic_total += 1
                    impact_ok = candidate.impact == case.expected_impact
                    sentiment_ok = candidate.sentiment == case.expected_sentiment
                    sarcasm_ok = candidate.is_sarcastic == case.expected_sarcastic
                    impact_correct += int(impact_ok)
                    sentiment_correct += int(sentiment_ok)
                    sarcasm_correct += int(sarcasm_ok)
                else:
                    impact_ok = sentiment_ok = sarcasm_ok = not case.expected_detected
                if pack:
                    conflict_total += 1
                    conflict_ok = pack.has_conflict == case.expected_conflict
                    conflict_correct += int(conflict_ok)
                else:
                    conflict_ok = not case.expected_detected
                if case.duplicate_replay and report is not None:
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
                        "expected_severity": case.expected_severity.value,
                        "predicted_severity": predicted,
                        "expected_detected": case.expected_detected,
                        "predicted_detected": detected,
                        "expected_category": case.expected_category.value,
                        "predicted_category": category_prediction,
                        "expected_alert": case.expected_alert,
                        "predicted_alert": predicted_alert,
                        "expected_impact": case.expected_impact.value,
                        "predicted_impact": (
                            candidate.impact.value if candidate else "none"
                        ),
                        "expected_sentiment": case.expected_sentiment,
                        "predicted_sentiment": (
                            candidate.sentiment if candidate else "none"
                        ),
                        "expected_sarcastic": case.expected_sarcastic,
                        "predicted_sarcastic": (
                            candidate.is_sarcastic if candidate else False
                        ),
                        "expected_conflict": case.expected_conflict,
                        "predicted_conflict": pack.has_conflict if pack else False,
                        "evidence_valid": evidence_valid,
                        "boundary_type": case.boundary_type,
                        "passed": bool(
                            detection_ok
                            and category_ok
                            and predicted == case.expected_severity.value
                            and predicted_alert == case.expected_alert
                            and impact_ok
                            and sentiment_ok
                            and sarcasm_ok
                            and conflict_ok
                            and evidence_valid
                        ),
                        "error": error,
                    }
                )
            finally:
                service.close()
    total = len(cases)
    precision = alert_tp / (alert_tp + alert_fp) if alert_tp + alert_fp else 1.0
    recall = alert_tp / (alert_tp + alert_fn) if alert_tp + alert_fn else 1.0
    alert_f1 = (
        2 * precision * recall / (precision + recall) if precision + recall else 0.0
    )
    metadata = evaluation_metadata(
        base_settings.model_copy(update={"llm_mode": mode}),
        f"golden20-{mode}",
    )
    result = EvaluationResult(
        suite=f"golden20-{mode}",
        mode=mode,
        total_cases=total,
        structured_success_rate=structured / total if total else 0.0,
        p01_recall=p01_found / p01_total if p01_total else 1.0,
        severity_macro_f1=_macro_f1(expected_labels, predicted_labels),
        duplicate_block_rate=(
            duplicate_blocked / duplicate_total if duplicate_total else 1.0
        ),
        evidence_trace_rate=traceable / total if total else 0.0,
        detection_accuracy=detection_correct / total if total else 0.0,
        category_accuracy=category_correct / total if total else 0.0,
        alert_precision=precision,
        alert_recall=recall,
        alert_f1=alert_f1,
        impact_accuracy=impact_correct / semantic_total if semantic_total else 1.0,
        sentiment_accuracy=(
            sentiment_correct / semantic_total if semantic_total else 1.0
        ),
        sarcasm_accuracy=sarcasm_correct / semantic_total if semantic_total else 1.0,
        conflict_accuracy=conflict_correct / conflict_total if conflict_total else 1.0,
        agent_metrics={
            "TriageAgent": {
                "detection_accuracy": detection_correct / total if total else 0.0,
                "category_accuracy": category_correct / total if total else 0.0,
                "impact_accuracy": (
                    impact_correct / semantic_total if semantic_total else 1.0
                ),
                "sentiment_accuracy": (
                    sentiment_correct / semantic_total if semantic_total else 1.0
                ),
                "sarcasm_accuracy": (
                    sarcasm_correct / semantic_total if semantic_total else 1.0
                ),
            },
            "EvidenceAgent": {
                "conflict_accuracy": (
                    conflict_correct / conflict_total if conflict_total else 1.0
                ),
                "duplicate_block_rate": (
                    duplicate_blocked / duplicate_total if duplicate_total else 1.0
                ),
            },
            "DecisionAgent": {
                "severity_macro_f1": _macro_f1(expected_labels, predicted_labels),
                "alert_precision": precision,
                "alert_recall": recall,
                "alert_f1": alert_f1,
            },
        },
        metadata=metadata,
        elapsed_seconds=time.perf_counter() - started,
        details=details,
    )
    if persist:
        path = persist_evaluation_result(result.model_dump(mode="json"), output_dir)
        result = result.model_copy(
            update={"metadata": {**result.metadata, "result_path": str(path.resolve())}}
        )
    return result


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
    for (
        name,
        negative,
        count,
        duplicate,
        conflict,
        confidence,
        feature,
        rewards,
    ) in specs:
        candidate = IncidentCandidate(
            candidate_id=f"replay-{name}",
            product="星河App",
            category="bug",
            feature=feature,
            symptom=SymptomType.USER_FEEDBACK,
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
