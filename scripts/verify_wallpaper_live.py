"""Explicit live acceptance (not a pytest fixture, no fabricated live input)."""
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from signalguard.config import Settings
from signalguard.durability import Journal
from signalguard.models import RawItem, ProductConfig
from signalguard.steam_collector import SteamCollector
from signalguard.service import PipelineService
from signalguard.product_profiles import noise_reason


def main():
    folder = ROOT / "data/runtime/steam-wallpaper"
    journal = Journal(folder / "signalguard.db")
    try:
        # Compare the exact public response against stored revision fields.
        page = SteamCollector._fetch(431960, "*")
        known = [RawItem.model_validate_json(r[0]) for r in journal.db.execute(
            "SELECT payload_json FROM ingestion_inbox WHERE source_key='steam:431960'")]
        matched = 0
        for review in page["reviews"]:
            stored = [r for r in known if r.source_record_id == str(review["recommendationid"])
                      and r.updated_at.timestamp() == review["timestamp_updated"]]
            for item in stored:
                assert item.text == review["review"]
                assert item.source_product_id == "431960" and item.platform == "steam"
                assert item.url.endswith('/recommended/431960/')
                matched += 1
        assert matched, "No unchanged reviews available for raw provenance check"
        # Bounded, disclosed sample: negative recommendations first, then shorter
        # reviews. Never change their contents or expected labels.
        eligible = [r for r in known if 8 <= len(r.text) <= 500 and not noise_reason(r.product, r.text)]
        sample = sorted(eligible, key=lambda r: (r.recommended is not False, len(r.text), r.id))[:6]
        assert sample
    finally:
        journal.close()
    # Separate live acceptance DB; no synthetic golden rows or live inbox status edits.
    settings = Settings.from_env(db_path=folder/'live-acceptance.db',
        chroma_path=folder/'live-acceptance-chroma', llm_mode='ollama',
        model='qwen2.5:7b-instruct-q4_K_M', context_window=4096,
        embedding_model='BAAI/bge-small-zh-v1.5', allow_real_alerts=False,
        feishu_webhook='', agent_timeout_seconds=600)
    service = PipelineService(settings)
    try:
        report = service.submit(sample, ProductConfig(own_product='Wallpaper Engine'))
        allowed = {e for c in report.candidates for e in c.evidence_ids}
        assert all(set(d.evidence_ids) <= allowed and d.evidence_ids for d in report.decisions)
        attempts = [dict(r) for r in service.pipeline.journal.db.execute(
            'SELECT stage,status,error,metrics_json FROM invocation_attempts WHERE run_id=?', (report.batch_id,))]
        summary = {'raw_provenance_matches': matched, 'stored_reviews': len(known),
            'sampling': 'six bounded real reviews, negative first; not representative accuracy evaluation',
            'sample_count': len(sample), 'source_ids': [r.source_record_id for r in sample],
            'batch_id': report.batch_id, 'elapsed_seconds': report.elapsed_seconds,
            'candidates': len(report.candidates),
            'decisions': [dict(severity=d.severity.value, should_alert=d.should_alert,
                               human_review=d.requires_human_review, reason=d.reason) for d in report.decisions],
            'attempts': attempts}
        (folder/'live-report.json').write_text(report.model_dump_json(indent=2), encoding='utf-8')
        (folder/'live-acceptance.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding='utf-8')
        print(json.dumps(summary, ensure_ascii=True, indent=2))
    finally:
        service.close()


if __name__ == '__main__':
    main()
