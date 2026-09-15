"""Explicit opt-in live Qwen/BGE acceptance; writes evidence under ignored runtime."""

from pathlib import Path
import json
import time
from signalguard.config import Settings
from signalguard.models import RawItem, ProductConfig, utc_now
from signalguard.service import PipelineService


def main():
    output = Path("data/runtime/acceptance-v2")
    output.mkdir(parents=True, exist_ok=True)
    settings = Settings.from_env(
        db_path=output / "qwen.db",
        chroma_path=output / "chroma",
        llm_mode="ollama",
        context_window=4096,
        embedding_model="BAAI/bge-small-zh-v1.5",
        allow_real_alerts=False,
        feishu_webhook="",
        policy_mode="fixed",
    )
    result = {
        "mode": "ollama",
        "model": settings.model,
        "context_window": settings.context_window,
        "embedding_model": settings.embedding_model,
        "real_alerts": False,
        "started_at": utc_now().isoformat(),
    }
    service = None
    try:
        service = PipelineService(settings)
        items = [
            RawItem(
                id=f"live-{i}",
                product="SignalGuard验收产品",
                source="app_store",
                created_at=utc_now(),
                version="1.0",
                text=text,
            )
            for i, text in enumerate(
                [
                    "升级1.0后支付页面闪退，无法完成付款。",
                    "收银台打开就崩溃，订单付不了款。",
                    "每次付款都闪退，请修复支付功能。",
                    "确认付款后应用闪退，支付完全不可用。",
                    "今天更新后付款页面直接退出，交易失败。",
                    "支付时应用崩溃了，重新启动还是付不了。",
                ]
            )
        ]
        report = service.submit(items, ProductConfig(own_product="SignalGuard验收产品"))
        result.update(
            status="completed",
            batch_id=report.batch_id,
            elapsed_seconds=report.elapsed_seconds,
            decisions=[x.model_dump(mode="json") for x in report.decisions],
            traces=[
                {
                    "stage": t.stage,
                    "status": t.status,
                    "model": t.model,
                    "error": t.error,
                }
                for t in report.traces
            ],
            metrics=service.operational_snapshot(),
        )
        (output / "qwen-report.json").write_text(
            report.model_dump_json(indent=2), encoding="utf-8"
        )
    except Exception as exc:
        result.update(status="failed", error=f"{type(exc).__name__}: {exc}")
        if service:
            result["metrics"] = service.operational_snapshot()
    finally:
        if service:
            service.close()
        (output / "qwen-acceptance.json").write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(json.dumps(result, ensure_ascii=True, indent=2))
    if result["status"] != "completed":
        raise SystemExit(1)


if __name__ == "__main__":
    main()
