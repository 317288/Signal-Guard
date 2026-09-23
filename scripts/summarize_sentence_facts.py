"""Separate actual anomaly detection from uncertain manual-review routing."""
import hashlib
import json
from collections import Counter
from math import ceil
from acceptance_benchmark import ROOT, OUT, REVIEW, dump


def main():
    rows = [json.loads(x) for x in (OUT/'core-ollama.jsonl').read_text(encoding='utf-8').splitlines()]
    assert len(rows)==120 and len({r['id'] for r in rows})==120
    previous=[json.loads(x) for x in (ROOT/'data/runtime/recall-20260921/final/core-ollama.jsonl').read_text(encoding='utf-8').splitlines()]
    old={r['id']:r for r in previous}
    assert all((r['text'],r['expected_candidate'])==(old[r['id']]['text'],old[r['id']]['expected_candidate']) for r in rows)
    assert len({r['source_hash'] for r in rows})==1
    assert all(r['review_sha256']==hashlib.sha256(REVIEW.read_bytes()).hexdigest() for r in rows)
    pos=[r for r in rows if r['expected_candidate'] is True]
    neg=[r for r in rows if r['expected_candidate'] is False]
    traces=[t for r in rows for t in r['traces'] if t['stage']=='TriageAgent']
    detected=[r for r in pos if r.get('confirmed_anomaly') is True]
    missed=[r for r in pos if r.get('confirmed_anomaly') is not True]
    false_positive=[r for r in neg if r.get('predicted_candidate') is True]
    duration=sorted(r['seconds'] for r in rows)
    samples=[s for p in OUT.glob('gpu-core-ollama-*.json') for s in json.loads(p.read_text(encoding='utf-8'))]
    by_phase=Counter(t.get('prompt_version','unknown') for t in traces)
    data=dict(cases=len(rows),positive=len(pos),negative=len(neg),ambiguous=12,
        detected_abnormal=len(detected),recall=len(detected)/len(pos),
        routed_candidates=sum(r.get('predicted_candidate') is True for r in pos),
        pending_only_ids=[r['id'] for r in rows if r.get('pending_review_only')],
        false_positive_ids=[r['id'] for r in false_positive],
        missed_ids=[r['id'] for r in missed],
        recovered_ids=[r['id'] for r in detected if not old[r['id']]['predicted_candidate']],
        regressed_ids=[r['id'] for r in missed if old[r['id']]['predicted_candidate']],
        runtime_errors=[r['id'] for r in rows if r['error']],
        invalid_evidence=[r['id'] for r in rows if r.get('evidence_valid') is False],
        calls_by_phase=dict(by_phase), model_calls=len(traces),
        failed_model_calls=sum(t['status']=='failed' for t in traces),
        total_seconds=sum(duration),p95_seconds=duration[ceil(len(duration)*.95)-1],
        peak_gpu_mib=max((s['mib'] for s in samples),default=None),
        source_hash=rows[0]['source_hash'],review_sha256=rows[0]['review_sha256'],
        limits=['Regression dataset, not unseen holdout.',
                'Anomaly candidate recall, not full classification accuracy or P1 alert recall.',
                'Uncertain review-only items are excluded from anomaly recall.',
                'Whole GPU measurement includes other processes.'])
    dump(OUT/'sentence-summary.json',data)
    dump(OUT/'remaining-misses.json',missed)
    dump(OUT/'false-positives.json',false_positive)
    print(json.dumps(data,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
