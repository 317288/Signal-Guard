"""Isolate EvidenceAgent semantic ability from upstream Map recall."""
import json
import time
from datetime import datetime,timezone
from acceptance_benchmark import OUT,dump
from signalguard.config import Settings
from signalguard.runtime_v2 import LLMRuntime
from signalguard.agents import EvidenceAgent
from signalguard.memory import MemoryStore
from signalguard.models import RawItem,IncidentCandidate
from signalguard.product_profiles import profile_for


def main():
    rows=[]
    for conflict in (False,True):
        directory=OUT/('evidence-conflict' if conflict else 'evidence-single')
        settings=Settings(db_path=directory/'test.db',chroma_path=directory/'chroma',llm_mode='ollama',embedding_model='hashing')
        store=MemoryStore(settings.db_path,settings.chroma_path,'hashing');runtime=LLMRuntime(settings)
        agent=EvidenceAgent(runtime,store);agent.SYSTEM_PROMPT+=profile_for('Wallpaper Engine').prompt('EvidenceAgent')
        now=datetime.now(timezone.utc)
        texts=['同一设备版本v1今天壁纸加载失败。']+(['同一设备版本v1今天壁纸加载正常，没有任何故障。'] if conflict else [])
        items=[RawItem(id=f'r{i}',product='Wallpaper Engine',source='app_store',created_at=now,text=t,version='v1') for i,t in enumerate(texts)]
        candidate=IncidentCandidate(candidate_id='c',product='Wallpaper Engine',category='bug',feature='壁纸加载',symptom='不可用',
            sentiment='negative',confidence=.8,evidence_ids=[x.id for x in items],occurrence_count=len(items),
            first_seen=now,last_seen=now,summary='壁纸加载不可用')
        store.save_raw_items(items);row=dict(id='S16' if conflict else 'S01-evidence',expected_conflict=conflict,error=None)
        try:
            result=agent.run(candidate,strategy='local_deep',invocation_id=row['id'])
            row['output']=result.model_dump(mode='json');row['conflict_correct']=result.has_conflict==conflict
        except Exception as exc:row['error']=f'{type(exc).__name__}: {exc}'
        finally:
            row['traces']=[t.model_dump(mode='json') for t in runtime.traces]
            store.close()
        rows.append(row);dump(OUT/'evidence-isolated.json',rows);print(row['id'],row['error'] or row['conflict_correct'],flush=True)


if __name__=='__main__':main()
