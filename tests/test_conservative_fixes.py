"""Regression boundaries for the September reliability fixes; no live services."""
from email.message import Message
from unittest.mock import Mock, patch
from urllib.error import HTTPError
from urllib.request import Request

import pytest

from signalguard import ingestion
from signalguard.compiled_context import ContextCompiler
from signalguard.agents import TriageAgent
from test_acceptance_expanded import raw, candidate
from datetime import datetime, timedelta, timezone
from signalguard.memory import MemoryStore
from signalguard.models import AlertDecision, FeedbackEvent
from pydantic import ValidationError
from types import SimpleNamespace


def test_triage_chunk_identifier_is_not_advertised_as_evidence_id():
    chunks = ingestion.make_semantic_chunks([raw('source-r1')])
    compiler = ContextCompiler()
    prompt, _ = compiler.compile_triage_context(chunks, {})
    assert f'chunk_id="{chunks[0].chunk_id}"' in prompt
    assert f'evidence_id="{chunks[0].chunk_id}"' not in prompt
    assert compiler.last_manifest.included_evidence_ids == ['source-r1']


def redirect(url, target):
    headers = Message()
    headers['Location'] = target
    return HTTPError(url, 302, 'redirect', headers, None)


def test_private_redirect_is_blocked_before_second_network_request():
    opener = Mock()
    opener.open.side_effect = redirect('https://public.example/news', 'http://127.0.0.1/private')
    def validate(url):
        if '127.0.0.1' in url:
            raise ValueError('private')
    with patch.object(ingestion, 'build_opener', return_value=opener), patch.object(ingestion, 'validate_public_url', side_effect=validate):
        with pytest.raises(ValueError, match='private'):
            ingestion.urlopen(Request('https://public.example/news'))
    assert opener.open.call_count == 1


def test_relative_public_redirect_is_validated_and_followed():
    opener = Mock()
    response = object()
    opener.open.side_effect = [redirect('https://public.example/news', '/next'), response]
    with patch.object(ingestion, 'build_opener', return_value=opener), patch.object(ingestion, 'validate_public_url') as validate:
        assert ingestion.urlopen(Request('https://public.example/news')) is response
    assert opener.open.call_args.args[0].full_url == 'https://public.example/next'
    assert any(c.args == ('https://public.example/next',) for c in validate.call_args_list)


def test_redirect_loop_is_bounded():
    opener = Mock()
    opener.open.side_effect = lambda request, **kw: (_ for _ in ()).throw(redirect(request.full_url, '/again'))
    with patch.object(ingestion, 'build_opener', return_value=opener), patch.object(ingestion, 'validate_public_url'):
        with pytest.raises(ValueError):
            ingestion.urlopen(Request('https://public.example/news'))
    assert opener.open.call_count == 6


@pytest.mark.parametrize('sentiment', ['positive', 'negative'])
def test_generic_opinion_does_not_become_candidate(sentiment):
    value = candidate(category='other', feature='其他', symptom='用户反馈', sentiment=sentiment, summary='图标颜色不喜欢')
    assert not TriageAgent.gate_candidates([value]).candidates


@pytest.mark.parametrize('text', ['无法推荐这款应用', '不能推荐', 'cannot recommend this app', 'does not deserve the money'])
def test_negative_opinion_is_not_a_specific_fault(text):
    value = candidate(category='other', feature='其他', symptom='用户反馈', summary=text)
    assert not TriageAgent.gate_candidates([value]).candidates


def test_resolved_episode_preserves_old_window_and_deduplicates_new_episode(tmp_path):
    store = MemoryStore(tmp_path/'db', tmp_path/'chroma', 'hashing')
    try:
        now = datetime.now(timezone.utc)
        old = AlertDecision(decision_id='d1', candidate_id='c1', product='Wallpaper Engine',
            severity='P1', should_alert=True, reason='fixture', suggested_action='review',
            evidence_ids=['r1'], confidence=.8, fingerprint='base')
        store.save_decision(old, 'fixture')
        assert store.episode_fingerprint('base', now) == 'base'
        store.save_feedback(FeedbackEvent(feedback_id='resolved-1', decision_id='d1',
            label='resolved', reward=0, created_at=now))
        assert store.episode_fingerprint('base', now) == 'base'
        assert store.episode_fingerprint('base', now-timedelta(days=1)) == 'base'
        later = now+timedelta(days=1)
        successor = store.episode_fingerprint('base', later)
        assert successor != 'base'
        store.save_decision(old.model_copy(update={'decision_id':'d2','candidate_id':'c2','fingerprint':successor}), 'recurrence')
        assert store.episode_fingerprint('base', later) == successor
        store.save_feedback(FeedbackEvent(feedback_id='resolved-2', decision_id='d2',
            label='resolved', reward=0, created_at=later))
        assert store.episode_fingerprint('base', later) == successor
        assert store.episode_fingerprint('base', later+timedelta(days=1)) not in {'base',successor}
        assert store.get_decision('d1') is not None
    finally:
        store.close()


def test_evidence_output_schema_only_allows_visible_ids():
    from signalguard.agents import visible_evidence_assessment
    manifest = SimpleNamespace(included_evidence_ids=['source-r1'], included_memory_ids=['incident-old'], product_knowledge_ids=['verified-rule'])
    model = visible_evidence_assessment(manifest)
    value = dict(duplicate_probability=0, has_conflict=False, sufficient=True,
        evidence_ids=['source-r1'], memory_ids=['incident-old', 'verified-rule'])
    assert model.model_validate(value).evidence_ids == ['source-r1']
    for change in ({'evidence_ids':['candidate-1']}, {'memory_ids':['source-r1']}, {'memory_ids':['invisible-old']}):
        with pytest.raises(ValidationError):
            model.model_validate(value | change)


def test_no_visible_history_forces_empty_memory_list():
    from signalguard.agents import visible_evidence_assessment
    model = visible_evidence_assessment(SimpleNamespace(included_evidence_ids=['r1'], included_memory_ids=[], product_knowledge_ids=[]))
    value = dict(duplicate_probability=0, has_conflict=False, sufficient=False, evidence_ids=['r1'])
    assert model.model_validate(value).memory_ids == []
    assert model.model_json_schema()['properties']['memory_ids']['maxItems'] == 0
    with pytest.raises(ValidationError):
        model.model_validate(value | {'memory_ids':['r1']})


def test_visible_raw_evidence_requires_explicit_nonempty_citation():
    from signalguard.agents import visible_evidence_assessment
    model = visible_evidence_assessment(SimpleNamespace(included_evidence_ids=['r1'], included_memory_ids=[], product_knowledge_ids=[]))
    value = dict(duplicate_probability=0, has_conflict=False, sufficient=True)
    for change in ({}, {'evidence_ids':[]}):
        with pytest.raises(ValidationError):
            model.model_validate(value | change)
    assert model.model_validate(value | {'evidence_ids':['r1']}).evidence_ids == ['r1']
