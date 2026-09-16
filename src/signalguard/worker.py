"""Independent single-owner worker; only typed allowlisted RPCs are exposed."""

from __future__ import annotations
import json
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from .config import Settings
from .service import PipelineServiceHolder
from .durability import RuntimeLock, digest
from .models import RawItem, ProductConfig, AlertDecision, FeedbackLabel
from .worker_client import RUNTIME, PORT


class RpcRequest(BaseModel):
    method: str
    settings: Settings
    arguments: dict = Field(default_factory=dict)


def create_app(token: str, runtime_dir=None):
    runtime_dir = runtime_dir or RUNTIME
    holder = PipelineServiceHolder()
    gate = threading.Lock()
    registry_path = runtime_dir / "databases.json"

    def recover_registered():
        with gate:
            if not registry_path.exists():
                return
            import asyncio

            for saved in json.loads(registry_path.read_text(encoding="utf-8")).values():
                try:
                    service = holder.get(Settings.from_env(**saved))

                    async def wait_for_recovery():
                        await service.recovery

                    asyncio.run_coroutine_threadsafe(
                        wait_for_recovery(), service.loop
                    ).result(timeout=7200)
                except Exception:
                    import logging

                    logging.exception("registered database recovery failed")

    @asynccontextmanager
    async def lifespan(app):
        recovery = threading.Thread(
            target=recover_registered, daemon=True, name="registered-recovery"
        )
        recovery.start()
        yield
        holder.close()

    app = FastAPI(lifespan=lifespan)

    def authorize(request):
        import secrets

        if not secrets.compare_digest(
            request.headers.get("authorization", ""), "Bearer " + token
        ):
            raise HTTPException(401, "local worker token required")

    @app.get("/health")
    def health(request: Request):
        authorize(request)
        import os

        return {"service": "SignalGuard-v2", "pid": os.getpid()}

    @app.post("/rpc")
    def rpc(body: RpcRequest, request: Request):
        authorize(request)
        allowed = {
            "submit",
            "resume",
            "record_feedback",
            "current_feedback",
            "feedback_history",
            "operational_snapshot",
            "recoverable_runs",
            "policy_snapshot",
            "run_transitions",
            "audit_chain",
            "collect",
            "collect_pending",
        }
        if body.method not in allowed:
            raise HTTPException(400, "method denied")
        with gate:
            try:
                service = holder.get(body.settings)
                runtime_dir.mkdir(parents=True, exist_ok=True)
                registered = (
                    json.loads(registry_path.read_text(encoding="utf-8"))
                    if registry_path.exists()
                    else {}
                )
                saved = body.settings.model_dump(
                    mode="json",
                    exclude={"feishu_webhook", "cloud_api_key", "allow_real_alerts"},
                )
                registered[str(body.settings.db_path.resolve())] = saved
                temporary = registry_path.with_suffix(".tmp")
                temporary.write_text(
                    json.dumps(registered, ensure_ascii=False), encoding="utf-8"
                )
                temporary.replace(registry_path)
                args = body.arguments
                if body.method == "submit":
                    args = {
                        **args,
                        "items": [RawItem.model_validate(x) for x in args["items"]],
                        "config": ProductConfig.model_validate(args["config"]),
                    }
                elif body.method == "record_feedback":
                    expected = args.pop("expected_revision", None)
                    current = service.current_feedback(args["decision"]["decision_id"])
                    if expected is not None and expected != (
                        current.revision if current else 0
                    ):
                        raise ValueError(
                            "feedback conflict: refresh the latest revision before editing"
                        )
                    args = {
                        **args,
                        "decision": AlertDecision.model_validate(args["decision"]),
                        "label": FeedbackLabel(args["label"]),
                    }
                if body.method in {"collect", "collect_pending"}:
                    from .steam_collector import SteamCollector

                    journal = service.pipeline.journal
                    result = {}
                    if body.method == "collect":
                        result["collection"] = SteamCollector(journal).collect(
                            args["app_id"], args["product"]
                        )
                    # Deterministic run ID provides crash-safe delivery without
                    # marking inbox records consumed before the run commits.
                    limit = int(args.get("limit", 20))
                    if not 1 <= limit <= 100:
                        raise ValueError("analysis limit must be 1..100")
                    rows = journal.db.execute(
                        "SELECT * FROM ingestion_inbox WHERE source_key=? AND status='pending' ORDER BY rowid LIMIT ?",
                        (f"steam:{args['app_id']}", limit),
                    ).fetchall()
                    if rows:
                        old_runs = {r["run_id"] for r in rows if r["run_id"]}
                        if old_runs:
                            batch = sorted(old_runs)[0]
                            rows = journal.db.execute(
                                "SELECT * FROM ingestion_inbox WHERE run_id=? ORDER BY revision_id",
                                (batch,),
                            ).fetchall()
                        else:
                            rows = [r for r in rows if not r["run_id"]]
                            batch = (
                                "steam-" + digest([r["revision_id"] for r in rows])[:20]
                            )
                            with journal.lock, journal.db:
                                journal.db.executemany(
                                    "UPDATE ingestion_inbox SET run_id=? WHERE revision_id=?",
                                    [(batch, r["revision_id"]) for r in rows],
                                )
                        report = service.submit(
                            [
                                RawItem.model_validate_json(r["payload_json"])
                                for r in rows
                            ],
                            ProductConfig(own_product=args["product"]),
                            batch_id=batch,
                        )
                        with journal.lock, journal.db:
                            journal.db.execute(
                                "UPDATE ingestion_inbox SET status='analyzed' WHERE run_id=?",
                                (batch,),
                            )
                        result["report"] = report.model_dump(mode="json")
                    else:
                        result["report"] = None
                else:
                    result = getattr(service, body.method)(**args)
                return {"ok": True, "result": jsonable_encoder(result)}
            except Exception as exc:
                return {"ok": False, "error": f"{type(exc).__name__}: {exc}"}

    return app


def main():
    import uvicorn

    RUNTIME.mkdir(parents=True, exist_ok=True)
    owner = RuntimeLock(RUNTIME / "owner.lock").acquire()
    try:
        token = (RUNTIME / "token").read_text(encoding="utf-8")
        uvicorn.run(create_app(token), host="127.0.0.1", port=PORT, access_log=False)
    finally:
        owner.close()


if __name__ == "__main__":
    main()
