from signalguard.steam_collector import SteamCollector


def test_steam_request_uses_simplified_chinese(monkeypatch):
    calls = []

    class Response:
        def raise_for_status(self):
            pass

        def json(self):
            return {"success": 1, "reviews": []}

    class Client:
        def __init__(self, **kwargs):
            pass

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def get(self, url, params):
            calls.append(params)
            return Response()

    monkeypatch.setattr("signalguard.steam_collector.httpx.Client", Client)
    SteamCollector._fetch(431960, "*")
    SteamCollector._fetch(431960, "next-page")
    assert [c["language"] for c in calls] == ["schinese", "schinese"]
    assert calls[1]["cursor"] == "next-page"
    SteamCollector._fetch(431960, '*', 'english')
    assert calls[-1]['language'] == 'english'


def test_bilingual_collection_separate_cursors_shared_inbox(tmp_path, monkeypatch):
    import time
    from signalguard.durability import Journal
    from signalguard.monitoring import prepare_round
    journal = Journal(tmp_path / 'test.db')
    calls = []
    now = time.time()

    def fetch(app, cursor, language):
        calls.append((language, cursor))
        return {'reviews': [dict(recommendationid=language, timestamp_created=now-30,
                timestamp_updated=now-30, review=language, author={'steamid':language})],
                'cursor': cursor}

    monkeypatch.setattr(SteamCollector, '_fetch', staticmethod(fetch))
    try:
        collector = SteamCollector(journal)
        result = collector.collect(431960, 'Wallpaper Engine')
        assert result['inserted'] == 2 and result['window_complete']
        assert calls == [('schinese', '*'), ('english', '*')]
        assert collector.collect(431960, 'Wallpaper Engine')['inserted'] == 0
        _, request = prepare_round(journal, 431960, 'Wallpaper Engine')
        assert len(request['items']) == 2 and request['window_complete']
        def fail(app, cursor, language):
            if language == 'english':
                raise RuntimeError('offline')
            return fetch(app, cursor, language)
        monkeypatch.setattr(SteamCollector, '_fetch', staticmethod(fail))
        import pytest
        with pytest.raises(RuntimeError):
            collector.collect(431960, 'Wallpaper Engine')
        row = journal.db.execute("SELECT coverage_since FROM collection_state WHERE source_key='steam:431960'").fetchone()
        assert row[0] is None
    finally:
        journal.close()
