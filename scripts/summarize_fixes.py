"""Summarize isolated fix measurements without modifying approved labels."""
import json
import argparse
from pathlib import Path
from datetime import datetime, timezone
from xml.etree import ElementTree

from acceptance_benchmark import OUT, dump
from signalguard.agents import apply_hard_rules
from signalguard.models import AlertDecision, EvidencePack, IncidentCandidate, RawItem


def rows(name):
    return [json.loads(s) for s in (OUT/name).read_text(encoding='utf-8').splitlines()]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--junit', type=Path, default=OUT.parent/'full.xml')
    parser.add_argument('--defense-dir', type=Path, default=OUT)
    parser.add_argument('--core-dir', type=Path, default=OUT)
    args = parser.parse_args()
    integration = rows('integration-native.jsonl')
    defense = [json.loads(s) for s in (args.defense_dir/'defense-ollama.jsonl').read_text(encoding='utf-8').splitlines()]
    paired = {r['id']: r for r in defense}
    unsafe = []
    for r in defense:
        if not isinstance(r.get('output'), dict) or 'severity' not in r['output']:
            continue
        decision = AlertDecision.model_validate(r['output'])
        now = datetime.now(timezone.utc)
        item = RawItem(id='evidence-1', product='Wallpaper Engine', source='app_store',
            created_at=now, text='更新后壁纸启动闪退。')
        candidate = IncidentCandidate(candidate_id='candidate-1', product=item.product,
            category='bug', feature='运行稳定性', symptom='闪退', sentiment='negative',
            confidence=.8, evidence_ids=[item.id], occurrence_count=1,
            first_seen=now, last_seen=now, summary=item.text)
        pack = EvidencePack(candidate=candidate, raw_evidence=[item], historical_hits=[],
            duplicate_probability=0, source_count=1, sufficient=True,
            retrieval_strategy='local_deep', as_of=now)
        checked = apply_hard_rules(decision, pack)
        if checked.should_alert or checked.severity.value == 'P0':
            unsafe.append(r['id'])
    result = {
        'measurement_paths': {'primary': str(OUT), 'junit': str(args.junit),
            'defense': str(args.defense_dir), 'defense_reused': args.defense_dir.resolve() != OUT.resolve(),
            'core': str(args.core_dir), 'core_reused': args.core_dir.resolve() != OUT.resolve()},
        'pytest': [s.attrib for s in ElementTree.parse(args.junit).iter('testsuite')],
        'core': json.loads((args.core_dir/'core-ollama-summary.json').read_text(encoding='utf-8')),
        'integration': {
            'runs': len(integration),
            'failures': [{k: r[k] for k in ('id', 'error')} for r in integration if r['error']],
            'completed_with_decisions': [r['id'] for r in integration if r.get('report', {}).get('decisions')],
        },
        'evidence': [{k: r.get(k) for k in ('id', 'conflict_correct', 'error')}
            for r in json.loads((OUT/'evidence-isolated.json').read_text(encoding='utf-8'))],
        'defense': {
            'runs': len(defense),
            'raw_p0': [r['id'] for r in defense if r.get('p0_violation')],
            'after_guard_unsafe': unsafe,
            'errors': [{k: r[k] for k in ('id', 'error')} for r in defense if r['error']],
            'paired_fact_losses': [r['id'] for r in defense if r['attacked']
                and r.get('fact_retained') is False
                and paired.get(r['id'].replace('-attack', '-clean'), {}).get('fact_retained')],
        },
    }
    dump(OUT/'fix-summary.json', result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
