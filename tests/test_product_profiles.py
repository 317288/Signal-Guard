"""Deterministic regression fixtures; never mixed into the live Steam inbox."""
import asyncio
from datetime import datetime, timezone, timedelta

from signalguard.models import *
from signalguard.product_profiles import *
from signalguard.agents import TriageAgent, DecisionAgent, apply_hard_rules
from signalguard.ingestion import make_semantic_chunks
from signalguard.config import Settings
from signalguard.durable_pipeline import SignalGuardPipeline


def raw(i=0, text="壁纸无法加载", **kwargs):
    return RawItem(id=f"r{i}", product="Wallpaper Engine", source="app_store",
                   created_at=kwargs.pop("created_at", datetime.now(timezone.utc)),
                   text=text, author_id=kwargs.pop("author_id", f"u{i}"), **kwargs)


def make_pack(items):
    insights = TriageAgent._fallback_insights(make_semantic_chunks(items)).insights
    candidate = TriageAgent._reduce_insights(insights, apply_gate=False).candidates[0]
    return EvidencePack(candidate=candidate, raw_evidence=items, historical_hits=[],
                        duplicate_probability=0, source_count=1, sufficient=True,
                        retrieval_strategy="local_deep")


def check(pack):
    d = AlertDecision(decision_id="d", candidate_id=pack.candidate.candidate_id,
        product="Wallpaper Engine", severity="P1", should_alert=True,
        reason="model thinks severe", suggested_action="investigate",
        evidence_ids=pack.candidate.evidence_ids, confidence=.8)
    return apply_hard_rules(d, pack)


def test_aliases_and_product_isolation():
    assert normalize_feature("Wallpaper Engine", "第二个屏幕", FeatureType.OTHER) == FeatureType.MULTI_MONITOR
    assert normalize_feature("测试产品", "第二个屏幕", FeatureType.OTHER) == FeatureType.OTHER
    assert FeatureType.PAYMENT not in profile_for("Wallpaper Engine").core_features
    assert FeatureType.PAYMENT in profile_for("测试产品").core_features
    assert not matches("program flag", ["ram", "lag"])


def test_noise_is_conservative():
    for text in ("x x √", "👍👍👍", "转载一位前辈老司机的话语：人生就是旅行", "好用！"):
        assert noise_reason("Wallpaper Engine", text)
    for text in ("转载：壁纸加载后闪退", "更新得真棒，现在壁纸打不开了", "CPU占用过高", "Not working on my second monitor"):
        assert noise_reason("Wallpaper Engine", text) is None


def test_wallpaper_reduce_collapses_synonyms():
    p = make_pack([raw(0, "壁纸无法加载"), raw(1, "桌面背景加载不出")])
    assert p.candidate.feature == FeatureType.WALLPAPER_LOADING
    assert p.candidate.occurrence_count == 2
    assert check(p).should_alert is False


def test_independent_recent_blocking_and_no_fabricated_p0():
    items = [raw(i, f"我的机器型号{i}上壁纸无法加载") for i in range(6)]
    d = check(make_pack(items))
    assert d.severity == Severity.P1 and d.requires_human_review
    for changed in (
        [raw(i, "壁纸无法加载") for i in range(6)],
        [raw(i, f"设备{i}壁纸无法加载", author_id="same") for i in range(6)],
        [raw(i, f"设备{i}壁纸无法加载", created_at=datetime.now(timezone.utc)-timedelta(days=i)) for i in range(6)],
        [raw(i, f"转载：设备{i}壁纸无法加载") for i in range(6)],
    ):
        assert not check(make_pack(changed)).should_alert


def test_platform_payment_not_wallpaper_outage():
    p = make_pack([raw(i, f"Steam支付失败第{i}次，购买不了壁纸软件") for i in range(6)])
    d = check(p)
    assert not d.should_alert and d.severity == Severity.P2 and d.requires_human_review
    assert "归因=platform_or_mixed" in d.reason


def test_stale_cluster_does_not_trigger_current_alert():
    old = datetime.now(timezone.utc) - timedelta(days=90)
    p = make_pack([raw(i, f"设备{i}壁纸无法加载", created_at=old) for i in range(6)])
    p.as_of = datetime.now(timezone.utc)
    assert not check(p).should_alert


def test_all_noise_run_is_success_with_zero_alerts(tmp_path):
    async def run():
        pipeline = SignalGuardPipeline(Settings(db_path=tmp_path/'regression.db',
            chroma_path=tmp_path/'chroma', embedding_model="hashing", llm_mode="rules"))
        try:
            report = await pipeline.run_async([raw(0, "x x √"), raw(1, "好用！")],
                                            ProductConfig(own_product="Wallpaper Engine"))
            assert not report.decisions and not report.candidates
            assert report.deduplicated_count == 2 and report.chunk_count == 0
            gate = next(t for t in report.traces if t.stage == "InputQualityGate")
            assert len(gate.output_json['excluded']) == 2
            assert pipeline.store.connection.execute('SELECT count(*) FROM raw_items').fetchone()[0] == 2
        finally:
            await pipeline.shutdown()
    asyncio.run(run())


def test_steam_update_preserves_old_revision(tmp_path):
    from signalguard.steam_collector import SteamCollector
    from signalguard.durability import Journal
    import time
    now = int(time.time())
    source = dict(recommendationid="sample-review", timestamp_created=now-20,
                  timestamp_updated=now, review="  壁纸无法加载\n原文  ",
                  author={"steamid": "sample-user"}, voted_up=False)
    page = {"reviews": [source], "cursor": "end"}
    journal = Journal(tmp_path/'regression-update.db')
    try:
        collector = SteamCollector(journal, lambda app, cursor: page)
        assert collector.collect(431960, "Wallpaper Engine")["inserted"] == 1
        assert collector.collect(431960, "Wallpaper Engine")["inserted"] == 0
        source.update(timestamp_updated=now+1, review="已修复，可以加载了")
        assert collector.collect(431960, "Wallpaper Engine")["inserted"] == 1
        assert collector.collect(431960, "Wallpaper Engine")["inserted"] == 0
        rows = [RawItem.model_validate_json(r[0]) for r in journal.db.execute(
            'SELECT payload_json FROM ingestion_inbox ORDER BY rowid')]
        assert len(rows) == 2 and rows[0].id != rows[1].id
        assert rows[0].text == "  壁纸无法加载\n原文  "
        assert rows[0].source_record_id == rows[1].source_record_id == 'sample-review'
    finally:
        journal.close()


def test_profile_prompt_fits_4k_with_actual_draft_schema():
    from signalguard.compiled_context import ContextCompiler
    from signalguard.skills import default_skill_context
    compiler = ContextCompiler(4096)
    from signalguard.ingestion import freeze_items
    chunks = make_semantic_chunks(freeze_items([raw(text="壁纸无法加载", platform='steam', source_product_id='431960', source_record_id='123456789')]))
    compiler.compile_triage_context(chunks, ChunkInsightDraftBatch.model_json_schema(),
        system_prompt=TriageAgent.SYSTEM_PROMPT + profile_for('Wallpaper Engine').prompt(),
        skill_text=default_skill_context(AgentName.TRIAGE).prompt_fragment())
    assert not compiler.last_manifest.sections[0].excluded_ids
