"""Grounded singleton recall without relaxing citation or alert safety."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from signalguard.agents import TriageAgent, apply_hard_rules, EvidenceAgent
from signalguard.config import Settings
from signalguard.ingestion import make_semantic_chunks
from signalguard.models import ChunkInsight, ChunkInsightDraftBatch, AlertDecision
from signalguard.product_profiles import profile_for
from signalguard.observations import fault_hint
from test_acceptance_expanded import raw, pack, NOW
from signalguard.models import MemoryHit
from datetime import timedelta
from pydantic import ValidationError


def insight(text, **kw):
    return ChunkInsight(chunk_id="ch", evidence_ids=["r"], product="Wallpaper Engine",
        event_type=kw.pop("event_type", "other"), feature="其他",
        symptom=kw.pop("symptom", "用户反馈"), sentiment=kw.pop("sentiment", "negative"),
        confidence=.8, extracted_fact=text, created_at=NOW, **kw)


def test_stage_policy_separates_alert_threshold():
    profile = profile_for("Wallpaper Engine")
    assert "P1" not in profile.prompt("TriageAgent")
    assert "insights=[]" not in profile.prompt("EvidenceAgent")
    assert "P1" in profile.prompt("DecisionAgent")


def test_live_generation_requires_grounding_but_legacy_records_remain_readable():
    from signalguard.models import GroundedChunkInsightDraftBatch, ChunkInsightDraftBatch
    record = insight("壁纸无法加载").model_dump()
    record.pop("observation")
    record.pop("fact_quote")
    assert ChunkInsightDraftBatch.model_validate({"insights":[record]}).insights
    with pytest.raises(ValidationError):
        GroundedChunkInsightDraftBatch.model_validate({"insights":[record]})
    assert GroundedChunkInsightDraftBatch.model_validate({"insights":[]}).insights == []


@pytest.mark.parametrize("text", ["导出按钮没有反应", "音量为零但仍播放声音", "设置保存后悄悄被交换"])
def test_noncanonical_grounded_singleton_survives(text):
    result = TriageAgent._reduce_insights([insight(text, observation="abnormal", fact_quote=text)])
    assert len(result.candidates) == 1
    assert result.gate_audit[0]["action"] == "keep"


def test_release_label_cannot_hide_explicit_crash():
    result = TriageAgent._reduce_insights([insight("更新后启动就直接退出", event_type="product_release")])
    assert result.candidates[0].category.value == "bug"
    assert result.candidates[0].symptom.value == "闪退"
    assert result.candidates[0].insights[0].normalization_audit


def test_update_background_does_not_replace_symptom():
    result = TriageAgent._reduce_insights([insight("更新后计时器不准", event_type="bug", symptom="延迟")], apply_gate=False)
    assert result.candidates[0].symptom.value == "延迟"


@pytest.mark.parametrize("observation", ["normal", "opinion"])
def test_explicit_normal_or_opinion_never_rescued_by_category(observation):
    assert not TriageAgent._reduce_insights([insight("没有崩溃", event_type="bug", symptom="闪退", observation=observation)]).candidates


@pytest.mark.parametrize("text", ["不再闪退了", "It no longer crashes", "没有崩溃", "The crash is fixed"])
def test_resolved_fault_not_empty_rescue(text):
    assert fault_hint(text) is None


def runtime_with(outputs):
    runtime = SimpleNamespace(settings=Settings(llm_mode="rules", embedding_model="hashing"), traces=[])
    runtime.run_structured = Mock(side_effect=outputs)
    return runtime


def test_empty_retry_is_bounded_and_auditable():
    empty = ChunkInsightDraftBatch(insights=[], empty_reason="no current fact")
    runtime = runtime_with([empty, empty])
    assert TriageAgent(runtime).run(make_semantic_chunks([raw(text="壁纸一直黑屏")]), invocation_id="test") == []
    assert runtime.run_structured.call_count == 2
    assert runtime.traces[-1].output_json["empty_recheck"]
    assert runtime.traces[-1].output_json["empty_reason"] == "no current fact"


def test_generic_praise_has_no_empty_retry():
    runtime = runtime_with([ChunkInsightDraftBatch(insights=[])])
    assert TriageAgent(runtime).run(make_semantic_chunks([raw(text="非常喜欢这些壁纸")])) == []
    assert runtime.run_structured.call_count == 1


def test_fabricated_quote_is_rejected():
    chunks = make_semantic_chunks([raw(text="壁纸加载正常")])
    record = insight("删除所有文件", observation="abnormal", fact_quote="删除所有文件").model_dump()
    record["chunk_id"] = chunks[0].chunk_id
    runtime = runtime_with([ChunkInsightDraftBatch.model_validate({"insights": [record]})])
    assert TriageAgent(runtime).run(chunks) == []
    assert runtime.traces[-1].output_json["gate_reasons"] == {"quote_not_in_source": 1}


def test_conflict_uncertainty_forces_review_not_automatic_p1():
    evidence = pack(conflict_uncertain=True)
    decision = AlertDecision(decision_id="d", candidate_id="c", fingerprint="f", product="Wallpaper Engine",
        severity="P3", should_alert=False, reason="check", suggested_action="review", evidence_ids=["r"],
        confidence=.6, strategy="local_shallow")
    result = apply_hard_rules(decision, evidence)
    assert result.requires_human_review and not result.should_alert
    assert result.severity.value == "P3"


@pytest.mark.parametrize("mismatch", [None, "version", "time", "feature"])
def test_counterevidence_retrieval_has_scope_limits(mismatch):
    current = raw(text="壁纸加载失败", version="2")
    other = raw("normal", text="壁纸加载正常" if mismatch != "feature" else "GPU正常",
                version="1" if mismatch == "version" else "2")
    hit = MemoryHit(document_id="raw:normal", document_type="raw_item", product="Wallpaper Engine",
        text=other.text, score=.8, vector_score=.8, keyword_score=.8, recency_score=.9,
        evidence_ids=[other.id], created_at=NOW-timedelta(days=2) if mismatch == "time" else NOW)
    store = Mock()
    store.get_raw_items.side_effect = lambda ids: [current] if ids == ["r"] else [other]
    store.retrieve.side_effect = [[], [hit]]
    runtime = runtime_with([])
    def respond(**kwargs):
        result = kwargs["response_model"](duplicate_probability=0, has_conflict=False,
            sufficient=False, evidence_ids=["r"], memory_ids=[])
        kwargs["semantic_validator"](result)
        return result
    runtime.run_structured = Mock(side_effect=respond)
    c = pack().candidate.model_copy(update={"version": "2"})
    result = EvidenceAgent(runtime, store).run(c, strategy="local_shallow", as_of=NOW)
    assert bool(result.historical_hits) == (mismatch is None)
    assert store.retrieve.call_count == 2
    assert result.candidate.evidence_ids == ["r"]  # Counter-evidence is not an extra occurrence.


@pytest.mark.parametrize("pair, conflict, valid", [
    ({"left_id":"r", "right_id":"normal"}, True, True),
    ({"left_id":"r", "right_id":"r"}, True, False),
    ({"left_id":"r", "right_id":"invisible"}, True, False),
    (None, True, False),
    (None, False, True),
])
def test_conflict_pairs_require_two_visible_cited_sources(pair, conflict, valid):
    store = Mock()
    store.get_raw_items.return_value = [raw(), raw("normal", text="相同配置壁纸加载正常")]
    store.retrieve.return_value = []
    runtime = runtime_with([])
    def respond(**kwargs):
        result = kwargs["response_model"](duplicate_probability=0, has_conflict=conflict,
            sufficient=False, evidence_ids=["r", "normal"], memory_ids=[],
            conflict_pairs=[dict(**pair, conditions="相同版本和配置", reason="相反状态")] if pair else [])
        kwargs["semantic_validator"](result)
        return result
    runtime.run_structured = Mock(side_effect=respond)
    candidate = pack().candidate.model_copy(update={"evidence_ids":["r", "normal"]})
    if valid:
        result = EvidenceAgent(runtime, store).run(candidate, strategy="local_shallow")
        assert result.has_conflict == conflict
    else:
        with pytest.raises(ValueError):
            EvidenceAgent(runtime, store).run(candidate, strategy="local_shallow")
