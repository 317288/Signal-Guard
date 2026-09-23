"""Report runtime completion separately from actual-model and business checks."""
import json
from acceptance_benchmark import OUT, dump


def main():
    rows = [json.loads(line) for line in (OUT / 'integration-native.jsonl').read_text(encoding='utf-8').splitlines()]
    assert len(rows) == 23 and len({r['id'] for r in rows}) == 23
    all_three, failures, summaries = [], [], []
    for row in rows:
        report = row.get('report', {})
        native = [t for t in report.get('traces', []) if t.get('model', '').startswith('qwen')]
        stages = {t['stage'] for t in native if t['status'] == 'completed'}
        if {'TriageAgent', 'EvidenceAgent', 'DecisionAgent'} <= stages:
            all_three.append(row['id'])
        if row.get('binary_match') is False:
            failures.append(row['id'])
        summaries.append(dict(id=row['id'], error=row['error'],
            binary_match=row.get('binary_match'), model_stages=sorted(stages),
            candidate_count=len(report.get('candidates', [])),
            decisions=[{k: d.get(k) for k in ['severity', 'should_alert', 'requires_human_review', 'evidence_ids', 'reason']}
                       for d in report.get('decisions', [])],
            seconds=row['seconds'], high_sent=row.get('high_sent')))
    data = dict(cases=len(rows), runtime_errors=[r['id'] for r in rows if r['error']],
        binary_mismatch=failures, all_three_native_ids=all_three,
        binary_graded=sum(r.get('binary_match') is not None for r in rows),
        binary_passed=sum(r.get('binary_match') is True for r in rows),
        sent=sum(r.get('high_sent', 0) for r in rows),
        model_failed_traces=sum(t['status'] == 'failed' for r in rows for t in r.get('report', {}).get('traces', [])
                                if t.get('model', '').startswith('qwen')),
        total_seconds=sum(r['seconds'] for r in rows), details=summaries,
        limits=['Completion is not severity correctness.', 'No actual external messages sent.',
                'Candidate presence is only a binary assertion; it does not grade all approved prose.'])
    dump(OUT / 'integration-audit.json', data)
    print(json.dumps({k: v for k, v in data.items() if k != 'details'}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
