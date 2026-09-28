import asyncio
from unittest.mock import AsyncMock, patch

from test_monitoring_rounds import pipeline, put, item, NOW
from signalguard.monitoring import prepare_round


def test_cancelled_round_keeps_pending_inputs_and_creates_new_round(tmp_path):
    async def case():
        p = pipeline(tmp_path)
        try:
            put(p.journal, [item(1)])
            old, _ = prepare_round(p.journal, 431960, 'Wallpaper Engine', now=NOW)
            with p.journal.db:
                p.journal.db.execute("UPDATE monitor_rounds SET state='cancelled' WHERE run_id=?", (old,))
            new, request = prepare_round(p.journal, 431960, 'Wallpaper Engine', now=NOW)
            assert new != old
            assert len(request['pending_ids']) == 1
            assert p.journal.db.execute("SELECT status FROM ingestion_inbox").fetchone()[0] == 'pending'
            assert p.journal.db.execute("SELECT state FROM monitor_rounds WHERE run_id=?", (old,)).fetchone()[0] == 'cancelled'
        finally:
            await p.shutdown()
    asyncio.run(case())


def test_startup_does_not_resume_cancelled_round_without_snapshot(tmp_path):
    async def case():
        p = pipeline(tmp_path)
        try:
            put(p.journal, [item(1)])
            old, _ = prepare_round(p.journal, 431960, 'Wallpaper Engine', now=NOW)
            with p.journal.db:
                p.journal.db.execute("UPDATE monitor_rounds SET state='cancelled' WHERE run_id=?", (old,))
            with patch('signalguard.monitoring.run_round', new_callable=AsyncMock) as run:
                await p.recover()
                run.assert_not_called()
            assert p.journal.db.execute("SELECT status FROM ingestion_inbox").fetchone()[0] == 'pending'
        finally:
            await p.shutdown()
    asyncio.run(case())
