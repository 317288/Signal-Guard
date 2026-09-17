"""Window monitoring acceptance; synthetic fixtures never enter the live DB."""
import asyncio
import json
import time
from datetime import datetime, timezone, timedelta
from unittest.mock import patch

import pytest

from signalguard.config import Settings
from signalguard.durable_pipeline import SignalGuardPipeline
from signalguard.durability import Journal
from signalguard.ingestion import freeze_items
from signalguard.models import RawItem
from signalguard.monitoring import prepare_round, run_round, read_status
from signalguard.steam_collector import SteamCollector

NOW = datetime(2026, 9, 17, 12, tzinfo=timezone.utc)


def item(i, text=None, **kw):
    return freeze_items([RawItem(id=str(i), product='Wallpaper Engine', source='app_store',
        platform='steam', source_product_id='431960', source_record_id=str(i),
        author_id=kw.pop('author_id', f'user{i}'), text=text or f'设备{i}壁纸无法加载',
        created_at=kw.pop('created_at', NOW-timedelta(minutes=5)), **kw)])[0]


def put(journal, items):
    with journal.db:
        journal.db.executemany('INSERT OR IGNORE INTO ingestion_inbox(revision_id,source_key,payload_json) VALUES(?,?,?)',
                              [(x.id, 'steam:431960', x.model_dump_json()) for x in items])


def pipeline(tmp):
    p = SignalGuardPipeline(Settings(db_path=tmp/'test.db', chroma_path=tmp/'chroma',
        embedding_model='hashing', llm_mode='rules', message_max_retries=0))
    # In-process retrieval here; process isolation itself has a separate test suite.
    p.evidence_agent.tool_executor = None
    with p.journal.db:
        p.journal.db.execute('INSERT INTO collection_state(source_key,coverage_since,last_complete_at) VALUES(?,?,?)',
                            ('steam:431960', (NOW-timedelta(days=1)).timestamp(), NOW.timestamp()))
    return p


def test_100_reviews_one_round_cross_group_reduce(tmp_path):
    async def case():
        p = pipeline(tmp_path)
        try:
            put(p.journal, [item(i, None if i in {1,22,43,64,85,99} else f'今天使用软件编号{i}') for i in range(100)])
            r = await run_round(p, 431960, 'Wallpaper Engine', 20, now=NOW)
            assert r.imported_count == 100
            assert p.journal.db.execute("SELECT count(*) FROM ingestion_inbox WHERE status='pending'").fetchone()[0] == 0
            assert p.journal.db.execute('SELECT count(*) FROM review_map_cache').fetchone()[0] == 100
            assert len(r.candidates) == 1 and r.candidates[0].independent_count == 6
            assert len(r.candidates[0].evidence_ids) == 6
            assert r.decisions[0].severity.value == 'P1'
            assert read_status(p.settings.db_path)['progress']['groups'] == 5
        finally:
            await p.shutdown()
    asyncio.run(case())


def test_two_rounds_reuse_maps_and_escalate(tmp_path):
    async def case():
        p = pipeline(tmp_path)
        try:
            put(p.journal, [item(i) for i in range(3)])
            first = await run_round(p, 431960, 'Wallpaper Engine', now=NOW)
            assert first.candidates[0].independent_count == 3
            put(p.journal, [item(i) for i in range(3,6)])
            second = await run_round(p, 431960, 'Wallpaper Engine', now=NOW+timedelta(minutes=1))
            assert second.monitoring['cache_reused'] == 3
            assert second.monitoring['pending_at_start'] == 3
            assert second.candidates[0].independent_count == 6
            assert second.decisions[0].severity.value == 'P1' and second.decisions[0].should_alert
            calls = p.journal.db.execute("SELECT count(*) FROM invocation_attempts WHERE stage='TriageAgent'").fetchone()[0]
            assert calls == 6
            again = await run_round(p, 431960, 'Wallpaper Engine', now=NOW+timedelta(minutes=2))
            assert again.monitoring['cache_reused'] == 6
            assert not again.decisions[0].should_alert  # same-severity fingerprint
        finally:
            await p.shutdown()
    asyncio.run(case())


def test_failure_resume_and_arrivals_are_frozen(tmp_path):
    async def case():
        p = pipeline(tmp_path)
        try:
            put(p.journal, [item(i, f'今天使用软件编号{i}') for i in range(8)])
            original = p.triage_agent.run
            calls, fail = [], [True]
            def flaky(chunks, **kw):
                if len(calls) == 3 and fail[0]:
                    fail[0] = False
                    put(p.journal, [item('late', '晚到的普通评论')])
                    raise RuntimeError('injected test failure')
                calls.append(chunks[0].raw_item_ids[0])
                return original(chunks, **kw)
            with patch.object(p.triage_agent, 'run', side_effect=flaky):
                with pytest.raises(Exception, match='injected test failure'):
                    await run_round(p, 431960, 'Wallpaper Engine', now=NOW)
                assert p.journal.db.execute('SELECT count(*) FROM review_map_cache').fetchone()[0] == 3
                r = await run_round(p, 431960, 'Wallpaper Engine', now=NOW)
            assert r.imported_count == 8 and len(set(calls)) == len(calls) == 8
            assert p.journal.db.execute("SELECT count(*) FROM ingestion_inbox WHERE status='pending'").fetchone()[0] == 1
        finally:
            await p.shutdown()
    asyncio.run(case())


def test_latest_revision_duplicates_and_stale_updated_reviews(tmp_path):
    async def case():
        p = pipeline(tmp_path)
        try:
            old = item('edited', '壁纸无法加载', updated_at=NOW-timedelta(minutes=3))
            new = item('edited', '好用！', updated_at=NOW)
            stale = item('ancient', created_at=NOW-timedelta(days=90), updated_at=NOW)
            copied = [item(i, '壁纸无法加载') for i in range(6)]
            put(p.journal, [old, new, stale] + copied)
            r = await run_round(p, 431960, 'Wallpaper Engine', now=NOW)
            assert r.monitoring['superseded_pending'] == 1
            assert r.monitoring['window_items'] == 7
            assert len(r.candidates) == 1 and r.candidates[0].independent_count == 1
            assert old.id not in r.candidates[0].evidence_ids and stale.id not in r.candidates[0].evidence_ids
            assert not r.decisions[0].should_alert
            assert p.journal.db.execute("SELECT count(*) FROM ingestion_inbox WHERE status='pending'").fetchone()[0] == 0
        finally:
            await p.shutdown()
    asyncio.run(case())


def test_bootstrap_paginates_and_keeps_incomplete_cursor(tmp_path):
    j = Journal(tmp_path/'collector.db')
    now = time.time()
    def review(i, t):
        return dict(recommendationid=str(i), timestamp_created=t, timestamp_updated=t,
                    review='wallpaper', author={'steamid':str(i)}, voted_up=True)
    pages = {'*': {'reviews':[review(i, now-60) for i in range(100)], 'cursor':'next'},
             'next': {'reviews':[review('old', now-90000)], 'cursor':'end'}}
    try:
        collector = SteamCollector(j, lambda app,cursor: pages[cursor])
        first = collector.collect(431960, 'Wallpaper Engine', max_pages=1)
        assert first['inserted'] == 100 and first['backlog'] and not first['window_complete']
        run, request = prepare_round(j, 431960, 'Wallpaper Engine')
        assert not request['window_complete']
        second = collector.collect(431960, 'Wallpaper Engine', max_pages=1)
        assert second['window_complete'] and not second['backlog']
        assert second['outside_window'] == 1
    finally:
        j.close()


def test_same_author_not_multiple_independent_reports(tmp_path):
    async def case():
        p = pipeline(tmp_path)
        try:
            put(p.journal, [item(i, author_id='one') for i in range(6)])
            r = await run_round(p, 431960, 'Wallpaper Engine', now=NOW)
            assert r.candidates[0].independent_count == 1 and not r.decisions[0].should_alert
        finally:
            await p.shutdown()
    asyncio.run(case())


def test_restart_recovers_failed_round_without_repeating_completed_maps(tmp_path):
    async def case():
        p = pipeline(tmp_path)
        settings = p.settings
        put(p.journal, [item(i, f'今天使用软件编号{i}') for i in range(5)])
        original = p.triage_agent.run
        counter = [0]
        def faulty(chunks, **kw):
            counter[0] += 1
            if counter[0] == 3:
                raise RuntimeError('restart fixture failure')
            return original(chunks, **kw)
        try:
            with patch.object(p.triage_agent, 'run', side_effect=faulty):
                with pytest.raises(Exception):
                    await run_round(p, 431960, 'Wallpaper Engine', now=NOW)
        finally:
            await p.shutdown()
        recovered = SignalGuardPipeline(settings)
        try:
            await recovered.start()
            await recovered.recover()
            assert recovered.journal.db.execute("SELECT count(*) FROM ingestion_inbox WHERE status='pending'").fetchone()[0] == 0
            assert recovered.journal.db.execute('SELECT count(*) FROM review_map_cache').fetchone()[0] == 5
            assert recovered.journal.db.execute("SELECT count(*) FROM invocation_attempts WHERE stage='TriageAgent'").fetchone()[0] == 5
            assert recovered.journal.db.execute('SELECT state FROM monitor_rounds').fetchone()[0] == 'completed'
        finally:
            await recovered.shutdown()
    asyncio.run(case())


def test_empty_maps_are_cached_and_model_change_invalidates(tmp_path):
    async def case():
        p = pipeline(tmp_path)
        try:
            put(p.journal, [item(1, '今天使用这个软件'), item(2, '今天打开桌面')])
            a = await run_round(p, 431960, 'Wallpaper Engine', now=NOW)
            b = await run_round(p, 431960, 'Wallpaper Engine', now=NOW)
            assert not a.candidates and b.monitoring['cache_reused'] == 2
            p.settings.model = 'changed-model-test-only'
            c = await run_round(p, 431960, 'Wallpaper Engine', now=NOW)
            assert c.monitoring['cache_reused'] == 0
            assert p.journal.db.execute('SELECT count(*) FROM review_map_cache').fetchone()[0] == 4
        finally:
            await p.shutdown()
    asyncio.run(case())


def test_incomplete_window_never_auto_dispatches(tmp_path):
    async def case():
        p = pipeline(tmp_path)
        try:
            with p.journal.db:
                p.journal.db.execute('UPDATE collection_state SET coverage_since=NULL')
            put(p.journal, [item(i) for i in range(6)])
            r = await run_round(p, 431960, 'Wallpaper Engine', now=NOW)
            assert not r.monitoring['window_complete']
            assert r.decisions[0].requires_human_review
            manifest = p.decision_agent.compiler.last_manifest
            assert manifest is not None
            from signalguard.agents import DecisionDraft
            prompt, _ = p.decision_agent.compiler.compile_decision_context(r.evidence_packs[0], DecisionDraft.model_json_schema())
            assert '10条P0' not in prompt and 'independent_count' in prompt
        finally:
            await p.shutdown()
    asyncio.run(case())
