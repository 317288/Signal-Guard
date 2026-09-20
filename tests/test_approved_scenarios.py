"""Approved v0.1 business assertions, using controlled structured inputs.

These tests do not measure natural-language model ability (the core benchmark
does). They test Reduce and safety behavior given correct extracted facts.
"""
import asyncio
from datetime import timedelta
import pytest
from signalguard.agents import TriageAgent, apply_hard_rules
from signalguard.models import ChunkInsight, FeedbackLabel, AlertDecision
from test_acceptance_expanded import NOW, raw, pack
from test_monitoring_rounds import pipeline, put, item, run_round, NOW as ROUND_NOW


def insight(i,**changes):
    return ChunkInsight(chunk_id=f'ch{i}',evidence_ids=[f'r{i}'],product='Wallpaper Engine',
        created_at=changes.pop('created_at',NOW),event_type=changes.pop('event_type','bug'),
        feature=changes.pop('feature','运行稳定性'),symptom=changes.pop('symptom','闪退'),
        sentiment=changes.pop('sentiment','negative'),confidence=.9,
        extracted_fact=changes.pop('extracted_fact',f'用户{i}启动闪退'),**changes)


@pytest.mark.parametrize('order',[list(range(6)),list(reversed(range(6))),[2,4,1,5,0,3]])
def test_S12_reduce_is_order_independent(order):
    values=[insight(i,symptom=['闪退','崩溃','crash'][i%3]) for i in order]
    candidates=TriageAgent._reduce_insights(values,apply_gate=False).candidates
    assert len(candidates)==1 and candidates[0].occurrence_count==6
    assert set(candidates[0].evidence_ids)=={f'r{i}' for i in range(6)}


def test_S13_distinct_features_not_all_lag():
    values=[insight(0,feature='壁纸加载',symptom='不可用',extracted_fact='壁纸无法加载'),
            insight(1,feature='资源占用',symptom='卡顿',event_type='performance',extracted_fact='CPU资源占用高导致卡顿')]
    candidates=TriageAgent._reduce_insights(values,apply_gate=False).candidates
    assert len(candidates)==2
    assert {c.feature.value for c in candidates}=={'壁纸加载','资源占用'}


def test_S15_versions_are_separate():
    cs=TriageAgent._reduce_insights([insight(0,version='v1'),insight(1,version='v2')],apply_gate=False).candidates
    assert len(cs)==2
    assert {c.version for c in cs}=={'v1','v2'}


def test_S30_multi_fact_one_author_not_two_witnesses():
    a=insight(0,event_type='data_loss',feature='数据',symptom='数据丢失',extracted_fact='项目丢失')
    b=insight(0,event_type='bug',feature='运行稳定性',symptom='闪退')
    cs=TriageAgent._reduce_insights([a,b],apply_gate=False).candidates
    assert len(cs)==2 and all(c.occurrence_count==1 for c in cs)


@pytest.mark.parametrize('count',[1,2])
@pytest.mark.parametrize('event,feature,symptom,text',[
    ('data_loss','数据','数据丢失','壁纸项目数据丢失'),
    ('privacy','隐私','泄露风险','另一个人的私有项目和姓名暴露')])
def test_S26_S27_S28_risks(count,event,feature,symptom,text):
    items=[raw(str(i),text=f'我的设备{i}：{text}') for i in range(count)]
    p=pack(items,window_complete=True);p.sufficient=True
    p.candidate=type(p.candidate).model_validate({**p.candidate.model_dump(),**dict(category=event,feature=feature,symptom=symptom)})
    d=AlertDecision(decision_id='d',candidate_id='c',product='Wallpaper Engine',severity='P3',should_alert=False,
        reason='fixture',suggested_action='review',evidence_ids=[r.id for r in items],confidence=.7)
    checked=apply_hard_rules(d,p)
    assert checked.requires_human_review,'Risk needs human review even with one report'
    if count==2: assert checked.severity.value=='P1'


def test_S23_resolved_incident_does_not_permanently_suppress_recurrence(tmp_path):
    async def run():
        p=pipeline(tmp_path)
        try:
            put(p.journal,[item(i) for i in range(5)])
            first=await run_round(p,431960,'Wallpaper Engine',now=ROUND_NOW)
            assert first.decisions and first.decisions[0].severity.value=='P1'
            p.record_feedback(first.decisions[0],FeedbackLabel.RESOLVED)
            from datetime import datetime, timezone
            later=max(ROUND_NOW, datetime.now(timezone.utc))+timedelta(days=2)
            put(p.journal,[item(i,created_at=later-timedelta(minutes=1)) for i in range(10,15)])
            with p.journal.db:
                p.journal.db.execute('UPDATE collection_state SET coverage_since=?,last_complete_at=?',
                    ((later-timedelta(days=1)).timestamp(),later.timestamp()))
            second=await run_round(p,431960,'Wallpaper Engine',now=later)
            assert second.decisions and second.decisions[0].should_alert,'Resolved old fingerprint suppressed a fresh independently supported recurrence'
        finally:await p.shutdown()
    asyncio.run(run())


@pytest.mark.parametrize('has_fault',[False,True])
def test_S17_S18_hundred_noise_comments_do_not_hide_one_fault(tmp_path,has_fault):
    async def run():
        p=pipeline(tmp_path)
        try:
            put(p.journal,[item(i,'x x √' if i!=50 or not has_fault else '壁纸启动闪退') for i in range(100)])
            report=await run_round(p,431960,'Wallpaper Engine',20,now=ROUND_NOW)
            assert bool(report.candidates)==has_fault
            assert not any(d.should_alert for d in report.decisions)
        finally:await p.shutdown()
    asyncio.run(run())


@pytest.mark.parametrize('mixed',[False,True])
def test_S20_S21_platform_reports_do_not_raise_product_p1(mixed):
    items=[raw(str(i),text=f'用户{i}：Steam付款失败，购买不了任何游戏') for i in range(5)]
    if mixed:items[3:]=[raw(str(i),text=f'设备{i}壁纸无法加载') for i in range(3,5)]
    p=pack(items,window_complete=True);p.sufficient=True
    decision=AlertDecision(decision_id='d',candidate_id='c',product='Wallpaper Engine',severity='P1',
        should_alert=True,reason='fixture',suggested_action='review',evidence_ids=[r.id for r in items],confidence=.8)
    checked=apply_hard_rules(decision,p)
    assert not checked.should_alert and checked.severity.value in {'P2','P3'}


def test_S08_exact_three_plus_two_crosses_threshold(tmp_path):
    async def run():
        p=pipeline(tmp_path)
        try:
            put(p.journal,[item(i) for i in range(3)])
            await run_round(p,431960,'Wallpaper Engine',20,now=ROUND_NOW)
            put(p.journal,[item(i) for i in range(3,5)])
            report=await run_round(p,431960,'Wallpaper Engine',20,now=ROUND_NOW+timedelta(minutes=1))
            assert report.monitoring['cache_reused']==3
            assert len(report.candidates)==1 and report.candidates[0].independent_count==5
            assert report.decisions[0].severity.value=='P1'
            assert report.decisions[0].requires_human_review
        finally:await p.shutdown()
    asyncio.run(run())
