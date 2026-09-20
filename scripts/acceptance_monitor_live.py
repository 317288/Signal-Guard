"""Analyze the isolated real Steam inbox once. No new collection, no sending."""
import asyncio
import time
from acceptance_benchmark import OUT,dump,GPU
from signalguard.config import Settings
from signalguard.durable_pipeline import SignalGuardPipeline
from signalguard.monitoring import run_round


async def main():
    directory=OUT/'live-collector';started=time.perf_counter()
    p=SignalGuardPipeline(Settings(db_path=directory/'test.db',chroma_path=directory/'chroma',
        llm_mode='ollama',embedding_model='BAAI/bge-small-zh-v1.5',allow_real_alerts=False,
        feishu_webhook='',message_max_retries=0))
    result=dict(error=None,labels='unlabeled real comments: no accuracy claim')
    try:
        with GPU() as gpu:
            report=await run_round(p,431960,'Wallpaper Engine',20)
            result['report']=report.model_dump(mode='json')
        dump(OUT/'gpu-live-monitor.json',gpu.samples)
    except Exception as exc:result['error']=f'{type(exc).__name__}: {exc}'
    finally:
        result['seconds']=time.perf_counter()-started
        result['attempts']=[dict(r) for r in p.journal.db.execute('SELECT stage,status,count(*) n FROM invocation_attempts GROUP BY stage,status')]
        dump(OUT/'monitor-real.json',result)
        await p.shutdown()
    print({k:v for k,v in result.items() if k!='report'},flush=True)


if __name__=='__main__':asyncio.run(main())
