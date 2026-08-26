"""Command-line monitor entry point for Windows Task Scheduler."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from .config import Settings
from .ingestion import load_review_csv
from .models import ProductConfig
from .service import PipelineService


def main() -> None:
    parser = argparse.ArgumentParser(description="Run one SignalGuard monitor batch")
    parser.add_argument("--csv", required=True, type=Path)
    parser.add_argument("--own-product", default="星河App")
    parser.add_argument("--competitor", action="append", dest="competitors")
    parser.add_argument("--rules-only", action="store_true")
    args = parser.parse_args()
    competitors = args.competitors or ["远航App", "光速App"]
    if len(competitors) != 2:
        parser.error("--competitor must be provided exactly twice")
    config = ProductConfig(
        own_product=args.own_product, competitors=competitors
    )
    settings = Settings.from_env(
        llm_mode="rules" if args.rules_only else None
    )
    items, errors = load_review_csv(
        args.csv,
        own_product=config.own_product,
        competitors=config.competitors,
    )
    if errors:
        print(json.dumps({"csv_errors": errors}, ensure_ascii=False, indent=2))
    service = PipelineService(settings)
    try:
        report = service.submit(items, config)
        print(report.model_dump_json(indent=2))
    finally:
        service.close()


if __name__ == "__main__":
    main()
