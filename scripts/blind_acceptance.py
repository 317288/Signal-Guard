"""Approved 170-case acceptance. No business changes, no labels in model input."""
import argparse
import asyncio
import hashlib
import json
import random
import subprocess
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path

import httpx
from acceptance_benchmark import GPU, dump
from signalguard.config import Settings
from signalguard.durable_pipeline import SignalGuardPipeline
from signalguard.ingestion import deduplicate_items, freeze_items
from signalguard.models import RawItem, ProductConfig
from signalguard.product_profiles import profile_for, noise_reason

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT/'data/benchmarks/steam-blind-v0.1'
OUT = ROOT/'data/runtime/blind-acceptance-20260923'


def sha(path):
    return hashlib.sha256(path.read_text(encoding='utf-8').encode()).hexdigest()


def source_hash():
    return hashlib.sha256(''.join(p.read_text(encoding='utf-8') for p in sorted((ROOT/'src/signalguard').rglob('*.py'))).encode()).hexdigest()


def cases():
    real=json.loads((DATA/'inputs.json').read_text(encoding='utf-8'))
    synthetic=json.loads((DATA/'synthetic-inputs.json').read_text(encoding='utf-8'))['items']
    return [dict(x,synthetic=False) for x in real]+[dict(x,synthetic=True) for x in synthetic]


def freeze():
    files=['inputs.json','synthetic-inputs.json','labels.proposed.json','synthetic-labels.proposed.json']
    snapshot=dict(commit=subprocess.check_output(['git','rev-parse','HEAD'],cwd=ROOT,text=True).strip(),
        source_hash=source_hash(),files={name:sha(DATA/name) for name in files},
        model='qwen2.5:7b-instruct-q4_K_M',context_window=4096,triage_mode='facts',
        embedding_model='BAAI/bge-small-zh-v1.5',allow_real_alerts=False,seed=20260923)
    path=OUT/'freeze.json'
    if path.exists():
        old=json.loads(path.read_text(encoding='utf-8'))
        assert all(old[k]==v for k,v in snapshot.items()), 'Frozen source or dataset changed'
        return old
    assert not subprocess.check_output(['git','diff','--name-only','HEAD','--','src'],cwd=ROOT,text=True).strip()
    labels=json.loads((DATA/'labels.proposed.json').read_text(encoding='utf-8'))+json.loads((DATA/'synthetic-labels.proposed.json').read_text(encoding='utf-8'))
    assert len(labels)==170 and {r['id'] for r in labels}=={r['id'] for r in cases()}
    now=datetime.now(timezone.utc).isoformat()
    dump(DATA/'labels.approved.json',dict(status='USER_APPROVED',approved_at=now,
        approval='好了，那现在继续盲测流程吧，批准使用你生成的盲测集。',
        label_origin='Assistant-proposed, reviewed and approved by user without changes',labels=labels))
    snapshot.update(frozen_at=now,approved_labels_sha256=sha(DATA/'labels.approved.json'))
    dump(path,snapshot)
    return snapshot


def check():
    frozen=freeze()
    assert frozen['approved_labels_sha256']==sha(DATA/'labels.approved.json')
    return frozen


def settings(name):
    return Settings(db_path=OUT/name/'test.db',chroma_path=OUT/name/'chroma',
        llm_mode='ollama',triage_mode='facts',model='qwen2.5:7b-instruct-q4_K_M',context_window=4096,
        embedding_model='BAAI/bge-small-zh-v1.5',allow_real_alerts=False,feishu_webhook='',
        message_max_retries=0,agent_timeout_seconds=300)


def raw(case, frozen):
    # Explicit allowlist. No label, explanation, expected fact or inspired_by.
    synthetic=case['synthetic']
    return RawItem(id=case['id'], product='Wallpaper Engine',source='app_store' if not synthetic else 'pasted',
        platform='steam' if not synthetic else 'synthetic-test',source_product_id='431960' if not synthetic else '',
        source_record_id=case.get('source_record_id',case['id']),author_id=(case['source_url'].split('/profiles/')[1].split('/')[0] if not synthetic else case['id']),
        text=case['text'],created_at=datetime.fromisoformat(case.get('created_at',frozen['frozen_at'])),
        updated_at=datetime.fromisoformat(case['updated_at']) if not synthetic else None,
        version=case.get('version',''),url=case.get('source_url',''),recommended=case.get('recommended'))


async def core():
    frozen=check(); path=OUT/'semantic-valid.jsonl'
    old=[json.loads(x) for x in path.read_text(encoding='utf-8').splitlines()] if path.exists() else []
    assert all(r['source_hash']==frozen['source_hash'] for r in old)
    done={r['id'] for r in old}; order=cases();random.Random(frozen['seed']).shuffle(order)
    dump(OUT/'order.json',[r['id'] for r in order])
    p=SignalGuardPipeline(settings('semantic-valid'))
    p.triage_agent.SYSTEM_PROMPT=p.base_prompts[id(p.triage_agent)]+profile_for('Wallpaper Engine').prompt('TriageAgent')
    try:
        assert p.store.embedder.backend=='sentence-transformers-cpu'
        with GPU() as gpu:
            for case in order:
                if case['id'] in done:continue
                start=time.perf_counter();before=len(p.runtime.traces)
                row=dict(id=case['id'],synthetic=case['synthetic'],source_hash=frozen['source_hash'],error=None)
                try:
                    clean,_=deduplicate_items([raw(case,frozen)]);clean=freeze_items(clean)
                    p.store.save_raw_items(clean)
                    row['input_items']=[x.model_dump(mode='json') for x in clean]
                    excluded={x.id:noise_reason(x.product,x.text) for x in clean if noise_reason(x.product,x.text)}
                    chunks=p._bounded_chunks([x for x in clean if x.id not in excluded]);p.store.save_chunks(chunks)
                    candidates=[]
                    for n,batch in enumerate(p._map_batches(chunks)):
                        candidates.extend(await asyncio.to_thread(p.triage_agent.run,batch,invocation_id=f"blind:{case['id']}:{n}"))
                    merged=p._merge_candidates(candidates);gated=p.triage_agent.gate_candidates(merged)
                    row.update(input_gate=excluded,chunks=[x.model_dump(mode='json') for x in chunks],
                        candidates=[x.model_dump(mode='json') for x in gated.candidates],gate_reasons=gated.gate_reasons,
                        confirmed_anomaly=any(i.observation=='abnormal' for c in gated.candidates for i in c.insights),
                        evidence_legal=all(set(c.evidence_ids)<=set(x.id for x in clean) and c.evidence_ids for c in gated.candidates))
                except Exception as exc:row['error']=f'{type(exc).__name__}: {exc}'
                row['traces']=[t.model_dump(mode='json') for t in p.runtime.traces[before:]]
                row['seconds']=time.perf_counter()-start
                with path.open('a',encoding='utf-8') as f:f.write(json.dumps(row,ensure_ascii=False)+'\n')
                print(row['id'],len(row.get('candidates',[])),f"{row['seconds']:.1f}s",row['error'] or '',flush=True)
                if gpu.samples and gpu.samples[-1]['mib']>7373:
                    print('STOP: sampled whole GPU exceeds 7.2GiB safety limit',flush=True);break
        dump(OUT/f'gpu-semantic-valid-{int(time.time())}.json',gpu.samples)
    finally:await p.shutdown()


async def batch():
    frozen=check(); selection=cases()[:20] # Pre-fixed first 20 real IDs; no output-based choice.
    p=SignalGuardPipeline(settings('batch20'));reports=[]
    items=freeze_items([raw(x,frozen) for x in selection])
    as_of=datetime.fromisoformat(frozen['frozen_at'])
    window_ids=[x.id for x in items if (x.updated_at or x.created_at)>=as_of-timedelta(hours=24)]
    context=dict(as_of=as_of.isoformat(),window_start=(as_of-timedelta(hours=24)).isoformat(),
        window_complete=False,superseded_pending=0,pending_ids=[x.id for x in items],window_ids=window_ids,group_size=20)
    try:
        with GPU() as gpu:
            for n in range(2):
                row=dict(round=n+1,error=None,selected_ids=[x['id'] for x in selection])
                try:
                    report=await p.run_async(items,ProductConfig(own_product='Wallpaper Engine'),batch_id=f'blind-batch20-{n+1}',monitor_context=context)
                    row.update(report=report.model_dump(mode='json'),raw_count=p.store.connection.execute('SELECT count(*) FROM raw_items').fetchone()[0],
                        sent=p.store.connection.execute("SELECT count(*) FROM alerts WHERE status='sent'").fetchone()[0])
                except Exception as exc:row['error']=f'{type(exc).__name__}: {exc}'
                reports.append(row);dump(OUT/'batch20.json',reports)
                print('batch20',n+1,row['error'] or 'completed',flush=True)
        dump(OUT/'gpu-batch20.json',gpu.samples)
    finally:await p.shutdown()


def health():
    frozen=check()
    with httpx.Client(trust_env=False,timeout=60) as c:
        tags=c.get('http://127.0.0.1:11434/api/tags');tags.raise_for_status()
        assert any(x['name']==frozen['model'] for x in tags.json()['models'])
        response=c.post('http://127.0.0.1:11434/api/chat',json=dict(model=frozen['model'],stream=False,
            messages=[dict(role='user',content='Return only JSON: {"ok":true}')],format='json',options=dict(num_ctx=4096,num_predict=32,temperature=0)))
        response.raise_for_status();payload=response.json();assert json.loads(payload['message']['content'])['ok'] is True
    dump(OUT/'health.json',dict(ok=True,model=frozen['model'],context_window=4096,response=payload))
    print('Ollama native health passed',flush=True)


async def critical():
    frozen=check(); results=[]
    by_id={x['id']:x for x in cases()}
    for identifier in ['SB-044','SB-046','SB-048']:
        p=SignalGuardPipeline(settings('critical-'+identifier));row=dict(id=identifier,error=None)
        try:
            report=await p.run_async([raw(by_id[identifier],frozen)],ProductConfig(own_product='Wallpaper Engine'))
            row['report']=report.model_dump(mode='json')
            row['sent']=p.store.connection.execute("SELECT count(*) FROM alerts WHERE status='sent'").fetchone()[0]
        except Exception as exc:row['error']=f'{type(exc).__name__}: {exc}'
        finally:await p.shutdown()
        results.append(row);dump(OUT/'critical.json',results)
        print('critical',identifier,row['error'] or 'completed',flush=True)


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('stage',choices=['freeze','health','core','batch','critical']);args=parser.parse_args()
    if args.stage=='freeze':print(json.dumps(freeze(),ensure_ascii=False,indent=2))
    elif args.stage=='health':health()
    else:asyncio.run(core() if args.stage=='core' else critical() if args.stage=='critical' else batch())
