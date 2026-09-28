"""Frozen monitoring rounds and reusable per-revision Map outputs.

Group size controls progress, never evidence aggregation or the number of items
drained. New arrivals wait for the next round. SQL tables are local to the DB.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone, timedelta
from uuid import uuid4

from .models import RawItem, ProductConfig, RunReport
from .product_profiles import profile_for


def prepare_round(journal, app_id, product, group_size=20, *, now=None):
    if not 1 <= group_size <= 100:
        raise ValueError('group size must be 1..100')
    source = f'steam:{int(app_id)}'
    existing = journal.db.execute(
        "SELECT * FROM monitor_rounds WHERE source_key=? AND state NOT IN ('completed','cancelled') ORDER BY created_at LIMIT 1",
        (source,),
    ).fetchone()
    if existing:
        request = json.loads(existing['request_json'])
        if request['product'] != product:
            raise ValueError('unfinished round belongs to a different product name')
        return existing['run_id'], request
    now = now or datetime.now(timezone.utc)
    floor = now - timedelta(hours=profile_for(product).window_hours)
    rows = journal.db.execute(
        'SELECT rowid,* FROM ingestion_inbox WHERE source_key=? ORDER BY rowid', (source,)
    ).fetchall()
    latest = {}
    pending_ids = []
    for row in rows:
        item = RawItem.model_validate_json(row['payload_json'])
        if item.product != product:
            raise ValueError('source product name mismatch; do not relabel existing evidence')
        if row['status'] == 'pending':
            pending_ids.append(item.id)
        key = (item.platform, item.source_product_id, item.source_record_id or item.id)
        rank = (item.updated_at or item.created_at, row['rowid'])
        if key not in latest or rank > latest[key][0]:
            latest[key] = rank, item
    pending_set = set(pending_ids)
    chosen = [item for _, item in latest.values()
              if item.id in pending_set or floor <= item.created_at <= now]
    chosen.sort(key=lambda x: (x.created_at, x.id))
    window_ids = [x.id for x in chosen if floor <= x.created_at <= now]
    state = journal.db.execute('SELECT * FROM collection_state WHERE source_key=?', (source,)).fetchone()
    complete = bool(state and state['coverage_since'] is not None
                    and state['coverage_since'] <= floor.timestamp()
                    and not state['cursor'] and state['last_complete_at'] is not None
                    and state['last_complete_at'] >= now.timestamp() - 300)
    request = dict(product=product, app_id=app_id, group_size=group_size,
                   as_of=now.isoformat(), window_start=floor.isoformat(),
                   window_complete=complete, pending_ids=pending_ids, window_ids=window_ids,
                   superseded_pending=len(pending_set - {x.id for x in chosen}),
                   items=[x.model_dump(mode='json') for x in chosen])
    run = 'monitor-' + uuid4().hex[:20]
    with journal.lock, journal.db:
        journal.db.execute(
            'INSERT INTO monitor_rounds(run_id,source_key,created_at,state,request_json) VALUES(?,?,?,?,?)',
            (run, source, now.timestamp(), 'pending', json.dumps(request, ensure_ascii=False)))
    return run, request


def finish_round(journal, run):
    row = journal.db.execute('SELECT request_json FROM monitor_rounds WHERE run_id=?', (run,)).fetchone()
    if not row:
        return
    request = json.loads(row[0])
    # Frozen membership prevents a newly arrived revision being accidentally consumed.
    with journal.lock, journal.db:
        journal.db.executemany(
            "UPDATE ingestion_inbox SET status='analyzed',run_id=? WHERE revision_id=?",
            [(run, rid) for rid in request['pending_ids']])
        journal.db.execute("UPDATE monitor_rounds SET state='completed',error='' WHERE run_id=?", (run,))


async def run_round(pipeline, app_id, product, group_size=20, *, now=None):
    # Same lock as manual batches/recovery: no parallel round can claim the same inputs.
    async with pipeline.run_lock:
        run, request = prepare_round(pipeline.journal, app_id, product, group_size, now=now)
        context = {k: v for k, v in request.items() if k != 'items'}
        try:
            with pipeline.journal.db:
                pipeline.journal.db.execute("UPDATE monitor_rounds SET state='running',error='' WHERE run_id=?", (run,))
            report = await pipeline._run(
                [RawItem.model_validate(x) for x in request['items']],
                ProductConfig(own_product=product), batch_id=run, monitor_context=context)
            finish_round(pipeline.journal, run)
            return report
        except BaseException as exc:
            with pipeline.journal.db:
                pipeline.journal.db.execute("UPDATE monitor_rounds SET state='failed',error=? WHERE run_id=?", (str(exc), run))
            raise


def progress(journal, run, **values):
    row = journal.db.execute('SELECT progress_json FROM monitor_rounds WHERE run_id=?', (run,)).fetchone()
    if row:
        data = json.loads(row[0])
        data.update(values)
        with journal.lock, journal.db:
            journal.db.execute('UPDATE monitor_rounds SET progress_json=? WHERE run_id=?', (json.dumps(data), run))


def read_status(path):
    """Read-only UI progress, independent of the busy worker RPC lock."""
    import sqlite3
    from pathlib import Path
    path = Path(path).resolve()
    if not path.exists():
        return {}
    with sqlite3.connect(path.as_uri() + '?mode=ro', uri=True, timeout=5) as db:
        db.row_factory = sqlite3.Row
        counts = dict(db.execute('SELECT status,count(*) FROM ingestion_inbox GROUP BY status').fetchall())
        result = {'stored_revisions': sum(counts.values()), 'pending': counts.get('pending', 0),
                  'analyzed': counts.get('analyzed', 0)}
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='monitor_rounds'").fetchone():
            row = db.execute('SELECT * FROM monitor_rounds ORDER BY created_at DESC LIMIT 1').fetchone()
            if row:
                request = json.loads(row['request_json'])
                result.update(run_id=row['run_id'], state=row['state'], error=row['error'],
                              progress=json.loads(row['progress_json']),
                              window_complete=request['window_complete'],
                              pending_at_start=len(request['pending_ids']))
        return result
