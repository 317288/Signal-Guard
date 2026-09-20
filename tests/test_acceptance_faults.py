"""Extra fault/HTTP/scale probes. All transport writes are intercepted locally."""
import asyncio
import json
from email.message import Message
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from signalguard.config import Settings
from signalguard.worker import create_app
from signalguard.models import AlertDecision
from signalguard.alerts import FeishuNotifier
from signalguard.memory import MemoryStore
from signalguard.ingestion import fetch_public_announcement
from test_acceptance_expanded import pack
from test_monitoring_rounds import pipeline, put, item, NOW, run_round


@pytest.mark.parametrize('count',[20,100,251])
def test_complete_round_not_limited_to_progress_group(tmp_path,count):
    async def run():
        p=pipeline(tmp_path)
        try:
            put(p.journal,[item(i,f'设备{i}壁纸无法加载' if i%40==0 else f'编号{i}今天使用软件') for i in range(count)])
            r=await run_round(p,431960,'Wallpaper Engine',20,now=NOW)
            assert r.imported_count==count
            assert p.journal.db.execute("SELECT count(*) FROM ingestion_inbox WHERE status='pending'").fetchone()[0]==0
            assert p.journal.db.execute('SELECT count(*) FROM review_map_cache').fetchone()[0]==count
            again=await run_round(p,431960,'Wallpaper Engine',20,now=NOW)
            assert again.monitoring['cache_reused']==count
        finally:await p.shutdown()
    asyncio.run(run())


def test_authenticated_worker_submit_and_registry_isolated(tmp_path):
    settings=Settings(db_path=tmp_path/'work.db',chroma_path=tmp_path/'chroma',llm_mode='rules',embedding_model='hashing')
    registry=tmp_path/'registry'
    with TestClient(create_app('test-token',runtime_dir=registry)) as client:
        headers={'Authorization':'Bearer test-token'}
        assert client.get('/health',headers=headers).status_code==200
        result=client.post('/rpc',headers=headers,json=dict(method='submit',settings=settings.model_dump(mode='json'),
            arguments=dict(items=[item('noise','x x √').model_dump(mode='json')],config={'own_product':'Wallpaper Engine'})))
        assert result.status_code==200,result.text
        body=result.json();assert body['ok'],body
        assert body['result']['decisions']==[]
        saved=json.loads((registry/'databases.json').read_text(encoding='utf-8'))
        assert list(saved)==[str(settings.db_path.resolve())]
        assert all('cloud_api_key' not in row and 'feishu_webhook' not in row for row in saved.values())


@pytest.mark.parametrize('body',[b'not-json',b'',b'<html>Bad Gateway</html>',b'{}',b'[]'])
def test_malformed_feishu_ack_does_not_leave_processing_forever(tmp_path,body):
    store=MemoryStore(tmp_path/'db',tmp_path/'chroma','hashing')
    try:
        p=pack()
        decision=AlertDecision(decision_id='d',candidate_id='c',product='Wallpaper Engine',severity='P1',
            should_alert=True,reason='fixture',suggested_action='review',evidence_ids=['r'],confidence=.8,fingerprint='f')
        notifier=FeishuNotifier(Settings(allow_real_alerts=True,feishu_webhook='https://example.invalid/test'),store)
        class Response:
            status=200
            def __enter__(self):return self
            def __exit__(self,*a):pass
            def read(self):return body
        notifier.enqueue(decision,p)
        caught=None
        with patch('urllib.request.urlopen',return_value=Response()):
            try:notifier.dispatch_pending()
            except Exception as exc:caught=type(exc).__name__
        status=store.connection.execute('SELECT status FROM outbox_events').fetchone()[0]
        assert status=='unknown_delivery',f'ACK parse error {caught} must remain explicitly uncertain'
        assert caught is None
        with patch('urllib.request.urlopen') as send_again:
            notifier.dispatch_pending()
            send_again.assert_not_called()
    finally:store.close()


def test_public_announcement_checks_redirect_destination():
    class Response:
        headers=Message()
        def __enter__(self):return self
        def __exit__(self,*a):pass
        def read(self,*a):return b'<html>internal-only content</html>'
        def geturl(self):return 'http://127.0.0.1/private'
    checked=[]
    def validate(url):
        checked.append(url)
        if '127.0.0.1' in url:raise ValueError('private destination')
    blocked=False
    with patch('signalguard.ingestion.validate_public_url',side_effect=validate),patch('signalguard.ingestion.urlopen',return_value=Response()):
        try:fetch_public_announcement('https://public.example/news',product='fixture')
        except ValueError:blocked=True
    assert blocked,'Mock redirect to loopback accepted; no destination validation. No actual private network request made.'
