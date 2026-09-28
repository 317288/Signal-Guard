"""Fetch public reviews only. Never invoke SignalGuard analysis or modify live DBs."""
import hashlib
import json
import random
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
import httpx

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'data/benchmarks/steam-blind-v0.1'


def normalized(text):
    return ' '.join(text.lower().split())


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    if (OUT / 'inputs.json').exists():
        raise SystemExit('Frozen draft already exists; do not overwrite it.')
    seen_ids, seen_text, scanned = set(), set(), []
    for path in sorted((ROOT / 'data/runtime').rglob('*.db')):
        try:
            db = sqlite3.connect(f'{path.as_uri()}?mode=ro', uri=True, timeout=1)
            tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            for table in ('raw_items', 'ingestion_inbox'):
                if table not in tables:
                    continue
                for (payload,) in db.execute(f'SELECT payload_json FROM {table}'):
                    item = json.loads(payload)
                    if item.get('source_record_id'):
                        seen_ids.add(str(item['source_record_id']))
                    if item.get('text'):
                        seen_text.add(normalized(item['text']))
            scanned.append(str(path.relative_to(ROOT)))
            db.close()
        except (sqlite3.Error, ValueError) as exc:
            raise RuntimeError(f'Cannot audit historical input DB {path}: {exc}') from exc
    fetched = datetime.now(timezone.utc).isoformat()
    selected, pages, used_ids, used_text = [], [], set(), set()
    with httpx.Client(timeout=30, trust_env=True) as client:
        for language in ('schinese', 'english'):
            for kind in ('positive', 'negative'):
                cursor, pool = '*', []
                for page_no in range(1, 5):
                    params = dict(json=1, filter='updated', language=language,
                        review_type=kind, purchase_type='all', num_per_page=100,
                        filter_offtopic_activity=0, cursor=cursor)
                    response = client.get('https://store.steampowered.com/appreviews/431960', params=params)
                    response.raise_for_status()
                    payload = response.json()
                    if payload.get('success') != 1:
                        raise RuntimeError('Steam reported unsuccessful response')
                    artifact = f'page-{language}-{kind}-{page_no}.json'
                    (OUT / artifact).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
                    pages.append(dict(file=artifact, request_url=str(response.url), fetched_at=fetched))
                    for review in payload.get('reviews', []):
                        rid, text = str(review['recommendationid']), review['review']
                        norm = normalized(text)
                        if (rid in seen_ids or norm in seen_text or rid in used_ids or norm in used_text
                                or not norm or len(text) > 1200):
                            continue
                        used_ids.add(rid); used_text.add(norm)
                        pool.append(dict(source_record_id=rid, text=text,
                            language=review.get('language'), recommended=review['voted_up'],
                            created_at=datetime.fromtimestamp(review['timestamp_created'],timezone.utc).isoformat(),
                            updated_at=datetime.fromtimestamp(review['timestamp_updated'],timezone.utc).isoformat(),
                            source_url=f"https://steamcommunity.com/profiles/{review['author']['steamid']}/recommended/431960/",
                            source_page=artifact, text_sha256=hashlib.sha256(text.encode()).hexdigest(),
                            product='Wallpaper Engine', app_id=431960, version='', stratum=f'{language}-{kind}'))
                    if len(pool) >= 30:
                        break
                    next_cursor = payload.get('cursor')
                    if not next_cursor or next_cursor == cursor:
                        break
                    cursor = next_cursor
                if len(pool) < 30:
                    raise RuntimeError(f'Insufficient fresh real cases for {language}/{kind}: {len(pool)}')
                random.Random(f'20260923:{language}:{kind}').shuffle(pool)
                selected.extend(pool[:30])
                print(language, kind, 'eligible', len(pool), 'selected', 30, flush=True)
    random.Random(20260923).shuffle(selected)
    for i, case in enumerate(selected, 1):
        case['id'] = f'RB-{i:03}'
    body = json.dumps(selected, ensure_ascii=False, indent=2)
    (OUT / 'inputs.json').write_text(body, encoding='utf-8')
    manifest = dict(status='DRAFT_AWAITING_USER_LABEL_REVIEW', fetched_at=fetched,
        count=len(selected), inputs_sha256=hashlib.sha256(body.encode()).hexdigest(),
        input_hash_format='SHA256 of UTF-8 JSON after LF newline normalization',
        label_origin='Assistant proposals pending user review; not yet human-approved ground truth',
        model_evaluation_run=False, seed=20260923, max_original_characters=1200,
        selection='30 per language x recommendation stratum; exact ID/text exclusion against local DB inputs; no model selection',
        limitations=['Stratified, not representative prevalence.', 'Short/medium reviews only.',
                    'Near-duplicate and unrecorded historical exposure cannot be ruled out.',
                    'Public source may have existed in model training; this is project-level holdout only.'],
        scanned_databases=scanned, prior_source_ids=len(seen_ids), prior_texts=len(seen_text), source_pages=pages)
    (OUT / 'manifest.json').write_text(json.dumps(manifest,ensure_ascii=False,indent=2),encoding='utf-8')
    print('Prepared',len(selected),'real reviews; NO model inference performed.')


if __name__ == '__main__':
    main()
