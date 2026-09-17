"""Real Qwen on copied real Steam reviews. Does not consume the live inbox."""
import asyncio
import json
import sqlite3
import sys
from datetime import datetime, timezone, timedelta
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT/'src'))
from signalguard.config import Settings
from signalguard.durable_pipeline import SignalGuardPipeline
from signalguard.models import RawItem
from signalguard.monitoring import run_round
from signalguard.product_profiles import noise_reason


async def main():
    source = ROOT/'data/runtime/steam-wallpaper/signalguard.db'
    now = datetime.now(timezone.utc)
    with sqlite3.connect(source.as_uri()+'?mode=ro', uri=True) as db:
        items = [RawItem.model_validate_json(r[0]) for r in db.execute('SELECT payload_json FROM ingestion_inbox')]
    items = [x for x in items if now-timedelta(hours=24) <= x.created_at <= now
             and 8 <= len(x.text) <= 180 and not noise_reason(x.product, x.text)]
    latest = {}
    for x in sorted(items, key=lambda r: r.updated_at or r.created_at):
        latest[x.source_record_id] = x
    sample = sorted(latest.values(), key=lambda r: (r.recommended is not False, len(r.text), r.id))[:6]
    if not sample:
        raise RuntimeError('No eligible recent real reviews; do not fabricate timestamps')
    folder = ROOT/'data/runtime'/('window-live-'+uuid4().hex[:8])
    folder.mkdir(parents=True)
    settings = Settings.from_env(db_path=folder/'test.db', chroma_path=folder/'chroma',
        llm_mode='ollama', model='qwen2.5:7b-instruct-q4_K_M', context_window=4096,
        embedding_model='BAAI/bge-small-zh-v1.5', allow_real_alerts=False, feishu_webhook='',
        policy_mode='fixed', agent_timeout_seconds=600)
    p = SignalGuardPipeline(settings)
    try:
        with p.journal.db:
            p.journal.db.executemany('INSERT INTO ingestion_inbox(revision_id,source_key,payload_json) VALUES(?,?,?)',
                [(x.id, 'steam:431960', x.model_dump_json()) for x in sample])
        reports = []
        for _ in range(2):
            r = await run_round(p, 431960, 'Wallpaper Engine', group_size=2, now=now)
            (folder/(r.batch_id+'.json')).write_text(r.model_dump_json(indent=2),encoding='utf-8')
            reports.append(r)
        assert reports[1].monitoring['cache_reused'] == len(sample)
        attempts = [dict(r) for r in p.journal.db.execute('SELECT run_id,stage,status,error FROM invocation_attempts')]
        assert not any(x['status']=='fallback' for x in attempts)
        summary = dict(folder=str(folder), source_ids=[x.source_record_id for x in sample],
            sample_count=len(sample), true_model=settings.model, context=4096,
            reports=[dict(batch_id=r.batch_id, monitoring=r.monitoring,
                         candidates=len(r.candidates), decisions=[d.model_dump(mode='json') for d in r.decisions],
                         seconds=r.elapsed_seconds) for r in reports], attempts=attempts)
        (folder/'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2),encoding='utf-8')
        print(json.dumps(summary, ensure_ascii=True, indent=2))
    finally:
        await p.shutdown()


if __name__ == '__main__':
    asyncio.run(main())
