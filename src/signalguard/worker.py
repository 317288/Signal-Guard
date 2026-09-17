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

        return {"service": "SignalGuard-v2", "capabilities": ["window-monitor-v1"], "pid": os.getpid()}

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
                    # The compatibility limit now means progress group size,
                    # never a cap on the round's frozen pending cohort.
                    report = service.monitor(args['app_id'], args['product'], int(args.get('limit', 20)))
                    result['report'] = report.model_dump(mode='json')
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
