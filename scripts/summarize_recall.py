"""Audit candidate recall against the unchanged approved v0.1 binary labels."""
import hashlib
import json
import math
from collections import Counter
from pathlib import Path
from acceptance_benchmark import OUT, ROOT, REVIEW, dump


def main():
    rows = [json.loads(x) for x in (OUT / "core-ollama.jsonl").read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 120 and len({r["id"] for r in rows}) == 120, "Not a complete benchmark"
    label_hash = hashlib.sha256(REVIEW.read_bytes()).hexdigest()
    assert all(r["review_sha256"] == label_hash for r in rows)
    assert len({r["source_hash"] for r in rows}) == 1
    positive = [r for r in rows if r["expected_candidate"] is True]
    negative = [r for r in rows if r["expected_candidate"] is False]
    misses = [r for r in positive if r.get("predicted_candidate") is not True]
    fp = [r for r in negative if r.get("predicted_candidate") is True]
    traces = [t for r in rows for t in r["traces"] if t["stage"] == "TriageAgent"]
    reasons = Counter()
    for r in misses:
        if r["error"]:
            reason = "runtime_error"
        elif not any(t.get("output_json", {}).get("insights") for t in r["traces"] if t["stage"] == "TriageAgent"):
            reason = "model_empty"
        elif not r["map_candidates"]:
            reason = "map_validation"
        else:
            reason = "reduce_gate"
        reasons[reason] += 1
    baseline_path = ROOT / "data/runtime/fixes-20260920/revision2/core-ollama.jsonl"
    baseline = [json.loads(x) for x in baseline_path.read_text(encoding="utf-8").splitlines()]
    baseline_by_id = {r["id"]: r for r in baseline}
    assert {r["id"]: (r["text"], r["expected_candidate"]) for r in rows} == {
        r["id"]: (r["text"], r["expected_candidate"]) for r in baseline}
    durations = sorted(r["seconds"] for r in rows)
    samples = [s for p in OUT.glob("gpu-core-ollama-*.json") for s in json.loads(p.read_text(encoding="utf-8"))]
    data = dict(cases=len(rows), positive=len(positive), negative=len(negative),
        ambiguous=len(rows)-len(positive)-len(negative), retained=len(positive)-len(misses),
        recall=(len(positive)-len(misses))/len(positive), false_positives=len(fp),
        errors=[r["id"] for r in rows if r["error"]],
        missed_ids=[r["id"] for r in misses], false_positive_ids=[r["id"] for r in fp],
        miss_stages=dict(reasons), source_hash=rows[0]["source_hash"], review_sha256=label_hash,
        baseline_retained=sum(r["expected_candidate"] is True and r.get("predicted_candidate") is True for r in baseline),
        recovered_ids=[r["id"] for r in positive if r.get("predicted_candidate") is True
                       and baseline_by_id[r["id"]].get("predicted_candidate") is not True],
        regressed_ids=[r["id"] for r in misses if baseline_by_id[r["id"]].get("predicted_candidate") is True],
        json_completed=sum(t["status"] == "completed" for t in traces), model_calls=len(traces),
        empty_rechecks=sum(":empty-check" in t["trace_id"] for t in traces),
        seconds=sum(durations), p95_seconds=durations[math.ceil(len(durations)*.95)-1],
        peak_gpu_mib=max((s["mib"] for s in samples), default=None),
        invalid_candidate_evidence=[r["id"] for r in rows if r.get("evidence_valid") is False],
        input_tokens_max=max((t.get("input_tokens", 0) for t in traces), default=0),
        notes=["Candidate recall only, not P0/P1 recall or full semantic accuracy.",
               "Frozen input text and labels match prior evaluation. New timestamps fixed; prior run timestamps varied.",
               "Previously examined cases are regression data, not an unseen holdout.",
               "Whole-GPU memory includes other processes; this is not isolated model memory."])
    for language in ("zh", "en"):
        subset = [r for r in positive if r["language"] == language]
        data[language] = dict(positive=len(subset), retained=sum(r.get("predicted_candidate") is True for r in subset))
    dump(OUT / "recall-summary.json", data)
    dump(OUT / "remaining-misses.json", misses)
    dump(OUT / "false-positives.json", fp)
    print(json.dumps(data, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
