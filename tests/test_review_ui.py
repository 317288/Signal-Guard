from types import SimpleNamespace
from signalguard import review_ui


def test_scroll_list_keeps_all_rows_and_hides_metadata(monkeypatch):
    seen = {}
    monkeypatch.setattr(review_ui.st, 'caption', lambda *a: None)
    def dataframe(data, **kwargs):
        seen.update(data=data, **kwargs)
        return SimpleNamespace(selection=SimpleNamespace(rows=[]))
    monkeypatch.setattr(review_ui.st, 'dataframe', dataframe)
    items = [dict(id=str(i), text=f'评论{i}', url='source') for i in range(32)]
    review_ui.render_review_browser(items, [], 'batch')
    assert len(seen['data']) == 32
    assert set(seen['data'][0]) == {'评论内容'}
    assert seen['selection_mode'] == 'single-row'
    assert seen['height'] == 579


def test_selection_shows_correct_full_text_and_metadata(monkeypatch):
    seen = {}
    monkeypatch.setattr(review_ui.st, 'caption', lambda *a: None)
    monkeypatch.setattr(review_ui.st, 'dataframe', lambda *a, **k: SimpleNamespace(selection=SimpleNamespace(rows=[1])))
    monkeypatch.setattr(review_ui.st, 'code', lambda text, **k: seen.update(text=text))
    monkeypatch.setattr(review_ui.st, 'json', lambda data, **k: seen.update(metadata=data))
    monkeypatch.setattr(review_ui.st, 'write', lambda data: seen.update(linked=data))
    items = [dict(id='a', text='第一条'), dict(id='b', text='完整第二条', source_record_id='steam-id')]
    review_ui.render_review_browser(items, [SimpleNamespace(summary='对应事件', evidence_ids=['b'])], 'batch')
    assert seen['text'] == '完整第二条'
    assert seen['metadata'] == {'id': 'b', 'source_record_id': 'steam-id'}
    assert seen['linked'] == ['对应事件']
