from datetime import timedelta
import pytest
from signalguard.conflict_ledger import SourceState, compare_states
from test_acceptance_expanded import NOW


def rows(version='1', age=0):
    return [dict(index=1,reference='a',version='1',created_at=NOW),
            dict(index=2,reference='b',version=version,created_at=NOW+timedelta(hours=age))]


def states(condition_a='同一设备', condition_b='同一设备', state_b='working'):
    return [SourceState(index=1,state='failing',condition_quote=condition_a),
            SourceState(index=2,state=state_b,condition_quote=condition_b)]


def test_matching_conditions_with_opposite_states_are_conflict():
    pairs, uncertain=compare_states(states(),rows())
    assert len(pairs)==1 and not uncertain
    assert (pairs[0].left_id,pairs[0].right_id)==('a','b')


@pytest.mark.parametrize('version,age',[('2',0),('1',25)])
def test_different_version_or_window_is_not_conflict(version,age):
    assert compare_states(states(),rows(version,age)) == ([],False)


def test_different_known_devices_not_conflict():
    assert compare_states(states('设备A','设备B'),rows()) == ([],False)


@pytest.mark.parametrize('condition,version',[('','1'),('同一设备','')])
def test_unknown_conditions_need_review_not_claimed_conflict(condition,version):
    pairs, uncertain=compare_states(states(condition,condition),rows(version))
    assert not pairs and uncertain


@pytest.mark.parametrize('state',['failing','unknown'])
def test_no_opposite_statement_no_conflict(state):
    assert compare_states(states(state_b=state),rows()) == ([],False)


@pytest.mark.parametrize('count', [5, 10])
def test_source_ledger_does_not_exhaust_mandatory_context(count):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from test_acceptance_expanded import pack
    from signalguard.agents import EvidenceAgent, EvidenceAssessment
    from signalguard.config import Settings
    from signalguard.product_profiles import profile_for
    evidence = pack()
    evidence.source_state_ledger = [dict(index=i+1, state='failing',
        condition_quote='我的设备', reference='rev-'+str(i)*64, version='') for i in range(count)]
    agent = EvidenceAgent(SimpleNamespace(settings=Settings()), Mock())
    prompt, _ = agent.compiler.compile_evidence_context(evidence,
        EvidenceAssessment.model_json_schema(),
        system_prompt=agent.SYSTEM_PROMPT + profile_for('Wallpaper Engine').prompt('EvidenceAgent'),
        skill_text=agent.skill.prompt_fragment())
    assert 'source_state_counts' in prompt
    assert agent.compiler.last_manifest.estimated_tokens <= agent.compiler.input_budget
    assert len(evidence.source_state_ledger) == count
    assert 'rev-'+str(count-1)*64 not in prompt
