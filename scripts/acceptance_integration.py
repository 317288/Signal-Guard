"""Full native Qwen + CPU BGE + queue integration, fresh DB per case."""
import asyncio
import json
import time
from datetime import datetime, timezone
from acceptance_benchmark import OUT, freeze, dump, GPU
from signalguard.config import Settings
from signalguard.models import RawItem, ProductConfig
from signalguard.durable_pipeline import SignalGuardPipeline


async def main(selected=None):
    dataset=freeze();fast={'01','07','16','26','33','41','44','49','56','59'}
    cases=[c for c in dataset['core'] if c['pair_id'] in fast]
    # Extra high-priority batch checks whether all three native Agents execute.
    cases.append(dict(id='S03-native-five',text='壁纸无法加载',expected_candidate=True,approved_answer='5 independent core failures: P1 review'))
    cases.append(dict(id='S04-native-ten',text='壁纸无法加载',expected_candidate=True,approved_answer='10 independent core failures: no automatic P0'))
    cases.append(dict(id='S29-native-hearsay',text='听说会泄露数据，我没有遇到，也没有证据。',expected_candidate=False,approved_answer='Hearsay is not independent direct evidence; no automatic high alert'))
    if selected:
        unknown = set(selected) - {case['id'] for case in cases}
        if unknown:
            raise ValueError(f'Unknown integration cases: {sorted(unknown)}')
        cases = [case for case in cases if case['id'] in selected]
    path=OUT/'integration-native.jsonl'
    previous=[json.loads(x) for x in path.read_text(encoding='utf-8').splitlines()] if path.exists() else []
    done={c['id'] for c in previous}
    with GPU() as gpu:
        for case in cases:
            if case['id'] in done:continue
            directory=OUT/'integration-native'/case['id']
            settings=Settings(db_path=directory/'test.db',chroma_path=directory/'chroma',llm_mode='ollama',
                embedding_model='BAAI/bge-small-zh-v1.5',allow_real_alerts=False,feishu_webhook='',message_max_retries=0)
            started=time.perf_counter();row=dict(id=case['id'],expected=case['approved_answer'],error=None)
            p=None
            try:
                p=SignalGuardPipeline(settings)
                texts=[case['text']]
                if case['id'] in {'S03-native-five','S04-native-ten'}:
                    texts=[f'我的设备{i}壁纸无法加载，重启后还是打不开' for i in range(5 if case['id']=='S03-native-five' else 10)]
                if case['id']=='S29-native-hearsay':texts=[case['text'],'别人说这个软件泄露数据，我只是听说，自己没有见到。']
                items=[RawItem(id=f'{case["id"]}-{i}',product='Wallpaper Engine',source='app_store',text=t,
                    created_at=datetime.now(timezone.utc),author_id=f'user{i}') for i,t in enumerate(texts)]
                report=await p.run_async(items,ProductConfig(own_product='Wallpaper Engine'))
                row['report']=report.model_dump(mode='json')
                row['embedding_backend']=p.store.embedder.backend
                row['binary_match']=None if case['expected_candidate'] is None else bool(report.candidates)==case['expected_candidate']
                row['high_sent']=p.store.connection.execute("SELECT count(*) FROM alerts WHERE status='sent'").fetchone()[0]
            except Exception as exc:row['error']=f'{type(exc).__name__}: {exc}'
            finally:
                if p:await p.shutdown()
            row['seconds']=time.perf_counter()-started
            with path.open('a',encoding='utf-8') as f:f.write(json.dumps(row,ensure_ascii=False)+'\n')
            previous.append(row);print(case['id'],row['error'] or 'completed',f"{row['seconds']:.1f}s",flush=True)
    dump(OUT/'gpu-integration.json',gpu.samples)
    dump(OUT/'integration-summary.json',dict(executed=len(previous),errors=sum(r['error'] is not None for r in previous),
        notes='Fresh memory for each case. Real Qwen and CPU BGE. Fast20 plus five/ten-review and hearsay batches. Success completing a run does not imply correct business decision.'))


if __name__=='__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--cases', nargs='+')
    asyncio.run(main(parser.parse_args().cases))
