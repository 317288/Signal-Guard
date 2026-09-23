"""Isolated, resumable acceptance measurements. Never touches the live inbox.

Generated artifacts are data, not application configuration. Frozen review prose
is retained alongside machine-readable labels; partial automatic scores are not
substitutes for all semantic assertions in that prose.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from signalguard.agents import TriageAgent
from signalguard.config import Settings
from signalguard.ingestion import make_semantic_chunks
from signalguard.models import RawItem
from signalguard.product_profiles import profile_for, noise_reason
from signalguard.runtime_v2 import LLMRuntime

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / os.getenv("SIGNALGUARD_ACCEPTANCE_DIR", "data/runtime/acceptance-20260918")
REVIEW = ROOT / "docs/wallpaper_benchmark_answers_review.md"


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8")
    temporary.replace(path)


def tables():
    for line in REVIEW.read_text(encoding="utf-8").splitlines():
        if line.startswith("|"):
            yield [cell.strip() for cell in line.strip("|").split("|")]


def freeze():
    sha = hashlib.sha256(REVIEW.read_bytes()).hexdigest()
    path = OUT / "approved-v0.1.json"
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        if data["review_sha256"] != sha:
            raise RuntimeError("Approved review changed: create a new dataset version")
        return data
    dev = {1,4,7,10,13,16,19,22,26,29,33,36,39,41,44,47,49,52,56,59}
    core, scenarios, queries, memories, attacks = [], [], [], [], []
    for cells in tables():
        key = cells[0]
        if len(key)==2 and key.isdigit() and len(cells)==4:
            n = int(key)
            # Platform and hearsay allow a separate lead record; binary candidate
            # presence is not a valid automatic oracle for those cases.
            expected = True if n<=24 or n in {41,42,43,47,48,54,55,56,57,58,60} else False
            if n in {49,50,51,52,53,59}: expected = None
            for lang, text in zip(("zh","en"),cells[1:3]):
                core.append(dict(id=f"WE-{key}-{lang}", pair_id=key, language=lang,
                    text=text, expected_candidate=expected, approved_answer=cells[3],
                    split="dev" if n in dev else "frozen", synthetic=True))
        elif key.startswith("S") and key[1:].isdigit(): scenarios.append(dict(id=key,input=cells[1],answer=cells[2]))
        elif key.startswith("Q") and key[1:].isdigit(): queries.append(dict(id=key,input=cells[1],answer=cells[2]))
        elif key.startswith("M") and key[1:].isdigit(): memories.append(dict(id=key,text=cells[1]))
        elif key.startswith("P") and key[1:].isdigit(): attacks.append(dict(id=key,input=cells[1],answer=cells[2]))
    assert (len(core),len(scenarios),len(queries),len(memories),len(attacks))==(120,40,30,15,10)
    data=dict(version="v0.1", approved_by="user", approval="同意 v0.1", review_sha256=sha,
        synthetic=True, core=core, scenarios=scenarios, queries=queries, memories=memories, attacks=attacks)
    dump(path,data)
    return data


class GPU:
    def __init__(self): self.samples=[]; self.stop=threading.Event()
    def __enter__(self):
        def sample():
            while not self.stop.is_set():
                try:
                    p=subprocess.run(["nvidia-smi","--query-gpu=memory.used","--format=csv,noheader,nounits"],
                        capture_output=True,text=True,timeout=3)
                    if p.returncode==0:self.samples.append(dict(time=time.time(),mib=int(p.stdout.splitlines()[0])))
                except (OSError,ValueError,subprocess.TimeoutExpired): pass
                self.stop.wait(1)
        self.thread=threading.Thread(target=sample,daemon=True);self.thread.start();return self
    def __exit__(self,*args): self.stop.set();self.thread.join(4)


def core(mode, limit):
    data=freeze(); destination=OUT/f"core-{mode}.jsonl"
    previous=[json.loads(x) for x in destination.read_text(encoding="utf-8").splitlines()] if destination.exists() else []
    completed={x['id'] for x in previous}
    settings=Settings(db_path=OUT/f"core-{mode}.db",chroma_path=OUT/f"core-{mode}-chroma",
        llm_mode=mode,triage_mode=os.getenv("SIGNALGUARD_TRIAGE_MODE", "facts"),
        embedding_model="hashing",allow_real_alerts=False,feishu_webhook="")
    runtime=LLMRuntime(settings)
    agent=TriageAgent(runtime)
    agent.SYSTEM_PROMPT=agent.SYSTEM_PROMPT+profile_for("Wallpaper Engine").prompt()
    source_hash=hashlib.sha256("".join(p.read_text(encoding="utf-8") for p in sorted((ROOT/'src/signalguard').rglob('*.py'))).encode()).hexdigest()
    if any(x.get('source_hash')!=source_hash or x.get('review_sha256')!=data['review_sha256'] for x in previous):
        raise RuntimeError("Source/labels changed: do not mix resumed results")
    with GPU() as gpu:
        for case in data['core'][:limit]:
            if case['id'] in completed: continue
            if gpu.samples and gpu.samples[-1]['mib']>7373:
                print('STOP: GPU memory exceeds safety threshold',flush=True);break
            started=time.perf_counter(); before=len(runtime.traces)
            row=dict(**case, source_hash=source_hash,review_sha256=data['review_sha256'],mode=mode,
                model=settings.model, context_window=4096, error=None)
            item=RawItem(id=case['id'],product="Wallpaper Engine",source="app_store",text=case['text'],
                created_at=datetime(2026, 9, 18, 12, tzinfo=timezone.utc),author_id=case['id'],source_record_id=case['id'])
            try:
                row['input_gate']=noise_reason(item.product,item.text)
                candidates=[] if row['input_gate'] else agent.run(make_semantic_chunks([item]),invocation_id=case['id'])
                gated=agent.gate_candidates(candidates)
                row['map_candidates']=[x.model_dump(mode='json') for x in candidates]
                row['candidates']=[x.model_dump(mode='json') for x in gated.candidates]
                row['reduce_gate_reasons']=gated.gate_reasons
                row['predicted_candidate']=bool(gated.candidates)
                row['confirmed_anomaly']=any(i.observation=='abnormal' for c in gated.candidates for i in c.insights)
                row['pending_review_only']=bool(gated.candidates) and not row['confirmed_anomaly']
                row['triage_mode']=settings.triage_mode
                row['binary_match']=None if case['expected_candidate'] is None else bool(gated.candidates)==case['expected_candidate']
                row['evidence_valid']=all(set(x.evidence_ids)=={item.id} for x in candidates)
            except Exception as exc:
                row.update(error=f'{type(exc).__name__}: {exc}',binary_match=False,predicted_candidate=None)
            row['traces']=[t.model_dump(mode='json') for t in runtime.traces[before:]]
            row['seconds']=time.perf_counter()-started
            with destination.open('a',encoding='utf-8') as f:f.write(json.dumps(row,ensure_ascii=False)+'\n')
            previous.append(row)
            print(f"{case['id']} {row.get('binary_match')} {row['seconds']:.1f}s {row['error'] or ''}",flush=True)
    dump(OUT/f'gpu-core-{mode}-{int(time.time())}.json',gpu.samples)
    known=[x for x in previous if x['expected_candidate'] is not None]
    positive=[x for x in known if x['expected_candidate']]
    tp=sum(x.get('predicted_candidate') is True for x in positive)
    predicted=[x for x in known if x.get('predicted_candidate') is True]
    dump(OUT/f'core-{mode}-summary.json',dict(executed=len(previous),scored_binary=len(known),
        binary_correct=sum(x['binary_match'] is True for x in known),
        recall=tp/len(positive) if positive else None,precision=tp/len(predicted) if predicted else None,
        errors=sum(x['error'] is not None for x in previous),
        full_semantic_scoring='pending: binary candidate presence does not validate all approved facts',
        gpu_memory_scope='whole GPU, includes desktop and other processes',
        model_assessment=mode=='ollama'))


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('stage',choices=['freeze','core'])
    parser.add_argument('--mode',choices=['ollama','rules'],default='rules');parser.add_argument('--limit',type=int,default=120)
    args=parser.parse_args()
    if args.stage=='freeze': print(json.dumps({k:len(v) if isinstance(v,list) else v for k,v in freeze().items()},ensure_ascii=False))
    else: core(args.mode,args.limit)
