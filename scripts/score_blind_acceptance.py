"""Mechanical scoring after inference; approved labels never enter model prompts."""
import json
import math
from collections import Counter
from difflib import SequenceMatcher
from blind_acceptance import OUT, DATA, check, cases
from acceptance_benchmark import dump


def wilson(k,n):
    if not n:return None
    z=1.96;p=k/n;d=1+z*z/n
    m=(p+z*z/(2*n))/d;v=z*math.sqrt(p*(1-p)/n+z*z/(4*n*n))/d
    return [m-v,m+v]


def main():
    frozen=check()
    rows=[json.loads(x) for x in (OUT/'semantic-valid.jsonl').read_text(encoding='utf-8').splitlines()]
    assert len(rows)==170 and len({r['id'] for r in rows})==170
    assert all(r['source_hash']==frozen['source_hash'] for r in rows)
    labels={r['id']:r for r in json.loads((DATA/'labels.approved.json').read_text(encoding='utf-8'))['labels']}
    inputs={r['id']:r for r in cases()}
    summary=dict(executed=170,errors=[(r['id'],r['error']) for r in rows if r['error']],groups={},
                 evidence_violations=[],metadata_violations=[],near_duplicate_pairs=[],graded_fact_fidelity=False)
    for synthetic,name in [(False,'real'),(True,'synthetic')]:
        subset=[r for r in rows if r['synthetic']==synthetic]
        pos=[r for r in subset if labels[r['id']]['label']=='anomaly']
        neg=[r for r in subset if labels[r['id']]['label']=='none']
        tp=[r for r in pos if not r['error'] and r.get('confirmed_anomaly')]
        fp=[r for r in neg if r.get('candidates')]
        duration=sorted(r['seconds'] for r in subset)
        traces=[t for r in subset for t in r['traces'] if t['stage']=='TriageAgent']
        summary['groups'][name]=dict(cases=len(subset),positive=len(pos),detected=len(tp),recall=len(tp)/len(pos),
            recall_wilson95=wilson(len(tp),len(pos)),missed=[r['id'] for r in pos if r not in tp],
            negative=len(neg),false_candidates=[r['id'] for r in fp],noise_rate=len(fp)/len(neg) if neg else None,
            noise_wilson95=wilson(len(fp),len(neg)),runtime_errors=[r['id'] for r in subset if r['error']],
            total_seconds=sum(duration),p95_seconds=duration[math.ceil(.95*len(duration))-1],
            model_traces=len(traces),failed_model_traces=sum(t['status']=='failed' for t in traces),
            human_review_only=[r['id'] for r in subset if r.get('candidates') and not r.get('confirmed_anomaly')])
    for r in rows:
        item={i['id']:i for i in r.get('input_items',[])};chunks={c['chunk_id']:c for c in r.get('chunks',[])}
        for candidate in r.get('candidates',[]):
            if not candidate['evidence_ids'] or not set(candidate['evidence_ids'])<=item.keys():
                summary['evidence_violations'].append([r['id'],'candidate IDs'])
            for insight in candidate['insights']:
                chunk=chunks.get(insight['chunk_id'])
                if not chunk or not set(insight['evidence_ids'])<=set(chunk['raw_item_ids']):
                    summary['evidence_violations'].append([r['id'],'chunk membership'])
                if not insight.get('fact_quote') or not any(insight['fact_quote'] in x['text'] for x in item.values()):
                    summary['evidence_violations'].append([r['id'],'source quote'])
                if any(insight.get(k)!=next(iter(item.values())).get(k) for k in ['product','version','created_at']):
                    summary['metadata_violations'].append([r['id'],'product/version/created_at'])
    real=[r for r in inputs.values() if not r['synthetic']]
    for i,a in enumerate(real):
        for b in real[i+1:]:
            x=' '.join(a['text'].casefold().split());y=' '.join(b['text'].casefold().split())
            if x==y or (min(len(x),len(y))>=8 and SequenceMatcher(None,x,y).ratio()>=.9):
                summary['near_duplicate_pairs'].append([a['id'],b['id']])
    samples=[s for p in OUT.glob('gpu-semantic-valid-*.json') for s in json.loads(p.read_text(encoding='utf-8'))]
    summary['whole_gpu_peak_mib']=max((s['mib'] for s in samples),default=None)
    summary['review_items']=[dict(id=r['id'],label=labels[r['id']]['label'],candidates=len(r.get('candidates',[])),
        pending_only=bool(r.get('candidates')) and not r.get('confirmed_anomaly')) for r in rows if labels[r['id']]['label'] in ['lead','review']]
    adjudication_path=DATA/'fact-adjudication-20260923.json'
    if adjudication_path.exists():
        adjudication=json.loads(adjudication_path.read_text(encoding='utf-8'))
        summary['graded_fact_fidelity']=True
        summary['fact_grader']='Assistant manual-style comparison; not an independent human or model self-score. See per-case adjudication.'
        for synthetic,name in [(False,'real'),(True,'synthetic')]:
            pos=[r for r in rows if r['synthetic']==synthetic and labels[r['id']]['label']=='anomaly']
            assert {r['id'] for r in pos}==set(adjudication[name])
            detected=[r for r in pos if r.get('confirmed_anomaly')]
            passed=sum(adjudication[name][r['id']][0] for r in detected)
            summary['groups'][name]['fact_complete_detected']=passed
            summary['groups'][name]['fact_completeness_among_detected']=passed/len(detected) if detected else None
            summary['groups'][name]['any_approved_category_matched']=sum(any(c['category'] in labels[r['id']].get('category',[]) for c in r.get('candidates',[])) for r in detected)
        summary['charge_symptom_cases']=[r['id'] for r in rows if any(i['symptom']=='异常收费' for c in r.get('candidates',[]) for i in c['insights'])]
    dump(OUT/'semantic-summary.json',summary)
    audit=[]
    for r in sorted(rows,key=lambda x:x['id']):
        l=labels[r['id']]
        audit.append(dict(id=r['id'],text=inputs[r['id']]['text'],approved=l,error=r['error'],gate=r.get('input_gate'),
            facts=[dict(category=c['category'],feature=i['feature'],symptom=i['symptom'],state=i['observation'],
                        fact=i['extracted_fact'],quote=i.get('fact_quote'),review=i.get('review_reason'))
                   for c in r.get('candidates',[]) for i in c['insights']]))
    dump(OUT/'semantic-audit.json',audit)
    print(json.dumps(summary,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
