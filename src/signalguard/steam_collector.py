"""Public Steam reviews -> immutable inbox. No credentials or HTML scraping.

API contract: https://partner.steamgames.com/doc/store/getreviews
Bootstrap pages cover the product's time window, subject to a bounded page cap.
Subsequent scans retain their cursor until the previous watermark is reached.
"""

from __future__ import annotations
import argparse
import json
import time
from datetime import datetime, timezone

import httpx
from .durability import Journal, RuntimeLock
from .ingestion import freeze_items
from .models import RawItem, SourceType, ProductConfig


class SteamCollector:
    def __init__(self, journal: Journal, fetch=None):
        self.journal = journal
        self.fetch = fetch or self._fetch
        self.custom_fetch = fetch is not None

    @staticmethod
    def _fetch(app_id, cursor, language="schinese"):
        for attempt in range(3):
            try:
                # External HTTP honors an explicitly configured HTTPS_PROXY;
                # localhost Ollama deliberately uses trust_env=False elsewhere.
                with httpx.Client(timeout=25, trust_env=True) as client:
                    response = client.get(
                        f"https://store.steampowered.com/appreviews/{app_id}",
                        params={
                            "json": 1,
                            "filter": "updated",
                            "language": language,
                            "num_per_page": 100,
                            "purchase_type": "all",
                            "cursor": cursor,
                            "filter_offtopic_activity": 0,
                        },
                    )
                    response.raise_for_status()
                    payload = response.json()
                    if payload.get("success") != 1:
                        raise ValueError("Steam review API did not report success")
                    return payload
            except (httpx.HTTPError, ValueError):
                if attempt == 2:
                    raise
                time.sleep(2**attempt)

    def collect(self, app_id: int, product: str, max_pages=20):
        # Preserve the single-feed injectable interface for offline fixtures.
        if self.custom_fetch:
            return self._collect_language(app_id, product, max_pages)
        key = f"steam:{app_id}"
        owner = RuntimeLock(self.journal.path.with_suffix(f".steam-{app_id}-bilingual.lock")).acquire()
        try:
            with self.journal.lock, self.journal.db:
                self.journal.db.execute('INSERT OR IGNORE INTO collection_state(source_key) VALUES(?)', (key,))
                self.journal.db.execute('UPDATE collection_state SET coverage_since=NULL,last_complete_at=NULL WHERE source_key=?', (key,))
            parts = [self._collect_language(app_id, product, max_pages, language)
                     for language in ('schinese', 'english')]
            states = [self.journal.db.execute('SELECT * FROM collection_state WHERE source_key=?',
                      (f'{key}:{language}',)).fetchone() for language in ('schinese', 'english')]
            complete = all(p['window_complete'] for p in parts)
            with self.journal.lock, self.journal.db:
                self.journal.db.execute('UPDATE collection_state SET coverage_since=?,last_complete_at=?,cursor=? WHERE source_key=?',
                    (max(s['coverage_since'] for s in states) if complete else None,
                     min(s['last_complete_at'] for s in states) if complete else None,
                     None if complete else 'incomplete-languages', key))
            result = {k: sum(p[k] for p in parts) for k in
                      ('pages', 'received', 'inserted', 'unchanged', 'outside_window', 'invalid')}
            result.update(languages=['schinese', 'english'], per_language=parts,
                          window_complete=complete, backlog=any(p['backlog'] for p in parts),
                          app_id=app_id, product=product, status='completed' if complete else 'backlog')
            return result
        finally:
            owner.close()

    def _collect_language(self, app_id, product, max_pages=20, language=None):
        if app_id <= 0 or not product.strip() or not 1 <= max_pages <= 100:
            raise ValueError("positive app_id, product and max_pages 1..100 required")
        key = f"steam:{app_id}"
        inbox_key = key
        if language:
            key = f'{key}:{language}'
        stats = {
            "pages": 0,
            "received": 0,
            "inserted": 0,
            "unchanged": 0,
            "outside_window": 0,
            "invalid": 0,
            "bootstrap": False,
            "backlog": False,
            "window_complete": False,
            "app_id": app_id,
            "product": product,
            "language": language or "schinese",
        }
        # Collection lock is separate from the analysis owner. UI and scheduler
        # cannot advance the same cursor concurrently, even in different processes.
        owner = RuntimeLock(
            self.journal.path.with_suffix(f".steam-{app_id}.lock")
        ).acquire()
        db = self.journal.db
        try:
            with self.journal.lock, db:
                rid = db.execute(
                    "INSERT INTO collection_runs(source_key,started_at,status,details_json) VALUES(?,?,'running','{}')",
                    (key, time.time()),
                ).lastrowid
                db.execute(
                    "INSERT OR IGNORE INTO collection_state(source_key) VALUES(?)",
                    (key,),
                )
            row = db.execute(
                "SELECT * FROM collection_state WHERE source_key=?", (key,)
            ).fetchone()
            watermark = row["watermark"]
            cursor = row["cursor"] or "*"
            target = row["target"]
            from .product_profiles import profile_for
            window_floor = time.time() - profile_for(product).window_hours * 3600
            # Old one-page bootstraps have no coverage proof; backfill the window
            # once, without deleting their stored reviews or immutable revisions.
            bootstrap = row['coverage_since'] is None
            if bootstrap and row['scan_floor'] is None:
                watermark, cursor, target = None, '*', None
            scan_floor = row['scan_floor']
            if scan_floor is None:
                scan_floor = window_floor if watermark is None else watermark - 300
            stats["bootstrap"] = bootstrap
            scan_invalid = int(row['scan_invalid'] or 0) if row['scan_floor'] is not None else 0
            for _ in range(max_pages):
                page = self._fetch(app_id, cursor, language) if language else self.fetch(app_id, cursor)
                reviews = page.get("reviews", [])
                stats["received"] += len(reviews)
                timestamps = []
                items = []
                for review in reviews:
                    try:
                        updated = float(review["timestamp_updated"])
                        timestamps.append(updated)
                        if updated < scan_floor:
                            stats["outside_window"] += 1
                            continue
                        record_id = str(review["recommendationid"])
                        author = str(review.get("author", {}).get("steamid", ""))
                        item = RawItem(
                            id=record_id,
                            product=product,
                            source=SourceType.APP_STORE,
                            platform="steam",
                            source_product_id=str(app_id),
                            source_record_id=record_id,
                            author_id=author or None,
                            created_at=datetime.fromtimestamp(
                                review["timestamp_created"], timezone.utc
                            ),
                            updated_at=datetime.fromtimestamp(updated, timezone.utc),
                            version="",
                            rating=None,
                            recommended=review.get("voted_up"),
                            text=review["review"],
                            url=f"https://steamcommunity.com/profiles/{author}/recommended/{app_id}/",
                        )
                        items.extend(freeze_items([item]))
                    except (ValueError, KeyError, TypeError, OverflowError):
                        stats["invalid"] += 1
                next_cursor = page.get("cursor")
                if target is None:
                    target = max(timestamps) if timestamps else (watermark or 0)
                complete = (
                    not reviews
                    or bool(timestamps and min(timestamps) < scan_floor)
                    or (next_cursor == cursor and len(reviews) < 100)
                )
                # A missing/stalled cursor on a full page is not proof of coverage.
                stalled = not next_cursor or next_cursor == cursor
                coverage = row['coverage_since']
                valid_scan = scan_invalid + stats['invalid'] == 0
                if complete and valid_scan:
                    coverage = scan_floor if coverage is None else min(coverage, scan_floor)
                elif complete:
                    coverage = None  # Revisit malformed pages; never certify a gap.
                # Evidence pages and cursor are one transaction. Network failure
                # on the next page cannot advance the watermark or lose this page.
                with self.journal.lock, db:
                    for item in items:
                        count = db.execute(
                            "INSERT OR IGNORE INTO ingestion_inbox(revision_id,source_key,payload_json) VALUES(?,?,?)",
                            (item.id, inbox_key, item.model_dump_json()),
                        ).rowcount
                        stats["inserted"] += count
                        stats["unchanged"] += 1 - count
                    db.execute(
                        "UPDATE collection_state SET watermark=?,cursor=?,target=?,scan_floor=?,coverage_since=?,last_complete_at=?,scan_invalid=? WHERE source_key=?",
                        (
                            target if complete and valid_scan else watermark,
                            None if complete else (next_cursor or cursor),
                            None if complete else target,
                            None if complete else scan_floor,
                            coverage,
                            (time.time() if valid_scan else None) if complete else row['last_complete_at'],
                            0 if complete else scan_invalid + stats['invalid'],
                            key,
                        ),
                    )
                stats["pages"] += 1
                stats["backlog"] = not complete
                stats['window_complete'] = bool(complete and coverage is not None and coverage <= window_floor and valid_scan)
                if complete or stalled:
                    break
                cursor = next_cursor
            stats["status"] = "backlog" if stats["backlog"] else "completed"
        except Exception as exc:
            stats.update(status="failed", error=f"{type(exc).__name__}: {exc}")
            raise
        finally:
            if "rid" in locals():
                with self.journal.lock, db:
                    db.execute(
                        "UPDATE collection_runs SET ended_at=?,status=?,details_json=? WHERE id=?",
                        (
                            time.time(),
                            stats.get("status", "failed"),
                            json.dumps(stats, ensure_ascii=False),
                            rid,
                        ),
                    )
            owner.close()
        return stats


def main():
    from .config import Settings
    from .worker_client import RemoteService

    parser = argparse.ArgumentParser()
    parser.add_argument("--app-id", type=int, required=True)
    parser.add_argument("--product", required=True)
    parser.add_argument("--collect-only", action="store_true")
    parser.add_argument("--db-path")
    parser.add_argument("--chroma-path")
    parser.add_argument("--llm-mode", choices=["ollama", "rules", "auto"])
    parser.add_argument("--group-size", "--analysis-limit", dest="group_size", type=int, default=20,
                        help="progress group size; ALL frozen pending reviews are processed")
    args = parser.parse_args()
    if not 1 <= args.group_size <= 100:
        parser.error("--group-size must be 1..100")
    settings = Settings.from_env(db_path=args.db_path, chroma_path=args.chroma_path,
                                 llm_mode=args.llm_mode, allow_real_alerts=False,
                                 policy_mode="fixed")
    journal = Journal(settings.db_path)
    try:
        result = SteamCollector(journal).collect(args.app_id, args.product)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    finally:
        journal.close()
    if not args.collect_only:
        result = RemoteService(settings).collect_pending(args.app_id, args.product, limit=args.group_size)
        # Full report remains in SQLite; avoid printing personal review content.
        report = result.get("report")
        print(json.dumps({"analysis": "completed" if report else "no_pending",
                          "batch_id": report.get("batch_id") if report else None,
                          "decisions": len(report.get("decisions", [])) if report else 0}))


if __name__ == "__main__":
    main()
