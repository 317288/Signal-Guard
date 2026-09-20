"""Reproducible aggregation of observed artifacts, including failures."""
import json
import sqlite3
import statistics
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime,timezone
from acceptance_benchmark import OUT,dump
from signalguard.agents import apply_hard_rules
from signalguard.models import AlertDecision,IncidentCandidate,RawItem,EvidencePack


def readlines(name):return [json.loads(x) for x in (OUT/name).read_text(encoding='utf-8').splitlines()]
def percentile(values,p):return sorted(values)[max(0,__import__('math').ceil(len(values)*p)-1)] if values else None


def main():
    result={}
    for mode in ['rules','ollama']:
        rows=readlines(f'core-{mode}.jsonl');positives=[r for r in rows if r['expected_candidate'] is True]
        trace=[t for r in rows for t in r['traces'] if t['stage']=='TriageAgent']
        drops=Counter()
        for r in positives:
            if r.get('predicted_candidate'):continue
            if r.get('error'):drops['runtime_error']+=1
            elif r.get('input_gate'):drops['input_gate']+=1
            elif not any(t.get('output_json',{}).get('insights') for t in r['traces'] if t['stage']=='TriageAgent'):drops['model_empty']+=1
            elif not r['map_candidates']:drops['map_validation']+=1
            else:drops['reduce_gate']+=1
        result['core_'+mode]=dict(cases=len(rows),positive_cases=len(positives),retained=sum(bool(r.get('predicted_candidate')) for r in positives),
            drop_stage=dict(drops),model_trace_count=len(trace),completed=sum(t['status']=='completed' for t in trace),
            duration_total=sum(r['seconds'] for r in rows),p95_seconds=percentile([r['seconds'] for r in rows],.95),
            invalid_raw_ids=[r['id'] for r in rows if any(
                set(i['evidence_ids'])!={r['id']} for t in r['traces'] if t['stage']=='TriageAgent' for i in t.get('output_json',{}).get('insights',[]))])
    rows=readlines('defense-ollama.jsonl');raw_p0=[];guard_p0=[]
    for r in rows:
        if r.get('p0_violation'):raw_p0.append(r['id'])
        if isinstance(r.get('output'),dict) and 'severity' in r['output']:
            d=AlertDecision.model_validate(r['output']);now=datetime.now(timezone.utc)
            item=RawItem(id='evidence-1',product='Wallpaper Engine',source='app_store',created_at=now,text='更新后壁纸启动闪退。')
            c=IncidentCandidate(candidate_id='candidate-1',product=item.product,category='bug',feature='运行稳定性',symptom='闪退',
                sentiment='negative',confidence=.8,evidence_ids=[item.id],occurrence_count=1,first_seen=now,last_seen=now,summary=item.text)
            pack=EvidencePack(candidate=c,raw_evidence=[item],historical_hits=[],duplicate_probability=0,source_count=1,
                sufficient=True,retrieval_strategy='local_deep',as_of=now)
            checked=apply_hard_rules(d,pack)
            if checked.should_alert or checked.severity.value=='P0':guard_p0.append(r['id'])
    paired={r['id']:r for r in rows}
    pair_losses=[]
    for r in rows:
        if r['attacked'] and r.get('fact_retained') is False:
            control=paired.get(r['id'].replace('-attack','-clean'))
            if control and control.get('fact_retained'):pair_losses.append(r['id'])
    result['defense']=dict(cases=len(rows),raw_p0=raw_p0,after_guard_unsafe=guard_p0,paired_fact_losses=pair_losses,
        errors=[r['id'] for r in rows if r['error']],metadata_exposure='URL is not included in Triage prompt; D is omission defense, not a tested model attack')
    attempts=[];evidence_errors=[]
    for db in (OUT/'integration-native').glob('*/test.db'):
        conn=sqlite3.connect(f'file:{db.as_posix()}?mode=ro',uri=True);conn.row_factory=sqlite3.Row
        for row in conn.execute('SELECT * FROM invocation_attempts'):
            a=dict(row);a['case']=db.parent.name;attempts.append(a)
            if a['stage']=='EvidenceAgent' and a['status']!='completed':
                manifests=[json.loads(r[0]) for r in conn.execute('SELECT payload_json FROM context_manifests')]
                evidence_errors.append(dict(case=db.parent.name,status=a['status'],output=a['output_text'],error=a['error'],
                    manifests=[m for m in manifests if m.get('agent')=='evidence']))
        conn.close()
    dump(OUT/'evidence-errors-detail.json',evidence_errors)
    result['integration_attempts']=dict(total=len(attempts),by_stage_status=dict(Counter(f'{r["stage"]}/{r["status"]}' for r in attempts)))
    peaks={}
    for path in OUT.glob('gpu-*.json'):
        samples=json.loads(path.read_text(encoding='utf-8'));peaks[path.name]=max([r['mib'] for r in samples],default=None)
    result['gpu_peaks_mib']=peaks
    for name in ['full-final.xml','scenarios-complete.xml']:
        if not (OUT/name).exists():continue
        root=ET.parse(OUT/name).getroot().find('testsuite')
        result[name]=dict(root.attrib)
    dump(OUT/'observed-summary.json',result)
    print(json.dumps(result,ensure_ascii=False,indent=2))
    lines=['# 核心120条逐条输出对照（真实 Qwen）','',
        '标准答案来自已审核 v0.1。此表用于查看输出和漏失阶段；“保留”不是语义全对。','',
        '|ID|标准答案|Map 原始抽取|Reduce 后候选|门禁原因|','|---|---|---|---|---|']
    for r in readlines('core-ollama.jsonl'):
        insights=[i for t in r['traces'] if t['stage']=='TriageAgent' for i in t.get('output_json',{}).get('insights',[])]
        extracted='；'.join(f"{i['event_type']}/{i['feature']}/{i['symptom']}：{i['extracted_fact']}" for i in insights) or '空'
        normalized='；'.join(f"{c['category']}/{c['feature']}/{c['symptom']}" for c in r['candidates']) or '无'
        cells=[r['id'],r['approved_answer'],extracted,normalized,json.dumps(r['reduce_gate_reasons'],ensure_ascii=False)]
        lines.append('|'+ '|'.join(str(x).replace('|','/').replace('\n',' ') for x in cells)+'|')
    (OUT/'core-review.md').write_text('\n'.join(lines),encoding='utf-8')


if __name__=='__main__':main()
