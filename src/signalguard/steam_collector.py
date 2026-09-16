"""Public Steam reviews -> immutable inbox. No credentials or HTML scraping.

API contract: https://partner.steamgames.com/doc/store/getreviews
The first page is an explicitly bounded bootstrap, not a complete history.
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

    @staticmethod
    def _fetch(app_id, cursor):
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
                            "language": "all",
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
        if app_id <= 0 or not product.strip() or not 1 <= max_pages <= 100:
            raise ValueError("positive app_id, product and max_pages 1..100 required")
        key = f"steam:{app_id}"
        stats = {
            "pages": 0,
            "received": 0,
            "inserted": 0,
            "unchanged": 0,
            "outside_window": 0,
            "invalid": 0,
            "bootstrap": False,
            "backlog": False,
            "app_id": app_id,
            "product": product,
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
            stats["bootstrap"] = watermark is None
            for _ in range(max_pages):
                page = self.fetch(app_id, cursor)
                reviews = page.get("reviews", [])
                stats["received"] += len(reviews)
                timestamps = []
                items = []
                for review in reviews:
                    try:
                        updated = float(review["timestamp_updated"])
                        timestamps.append(updated)
                        if watermark is not None and updated < watermark - 300:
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
                    watermark is None
                    or not reviews
                    or bool(timestamps and min(timestamps) < watermark - 300)
                    or not next_cursor
                    or next_cursor == cursor
                )
                # Evidence pages and cursor are one transaction. Network failure
                # on the next page cannot advance the watermark or lose this page.
                with self.journal.lock, db:
                    for item in items:
                        count = db.execute(
                            "INSERT OR IGNORE INTO ingestion_inbox(revision_id,source_key,payload_json) VALUES(?,?,?)",
                            (item.id, key, item.model_dump_json()),
                        ).rowcount
                        stats["inserted"] += count
                        stats["unchanged"] += 1 - count
                    db.execute(
                        "UPDATE collection_state SET watermark=?,cursor=?,target=? WHERE source_key=?",
                        (
                            target if complete else watermark,
                            None if complete else next_cursor,
                            None if complete else target,
                            key,
                        ),
                    )
                stats["pages"] += 1
                stats["backlog"] = not complete
                if complete:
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
    parser.add_argument("--analysis-limit", type=int, default=20)
    args = parser.parse_args()
    if not 1 <= args.analysis_limit <= 100:
        parser.error("--analysis-limit must be 1..100")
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
        result = RemoteService(settings).collect_pending(args.app_id, args.product, limit=args.analysis_limit)
        # Full report remains in SQLite; avoid printing personal review content.
        report = result.get("report")
        print(json.dumps({"analysis": "completed" if report else "no_pending",
                          "batch_id": report.get("batch_id") if report else None,
                          "decisions": len(report.get("decisions", [])) if report else 0}))


if __name__ == "__main__":
    main()
