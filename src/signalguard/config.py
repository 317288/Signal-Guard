"""Environment-backed configuration."""

from __future__ import annotations

import os
from pathlib import Path

from pydantic import BaseModel, Field


def _load_dotenv() -> None:
    try:
        from dotenv import load_dotenv

        load_dotenv()
    except ImportError:
        return


def _as_bool(value: str | bool | None, default: bool = False) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    return value.strip().lower() in {"1", "true", "yes", "on"}


class Settings(BaseModel):
    db_path: Path = Path("./data/runtime/signalguard.db")
    chroma_path: Path = Path("./data/runtime/chroma")
    llm_mode: str = Field(default="auto", pattern="^(auto|ollama|rules)$")
    triage_mode: str = Field(default="facts", pattern="^(facts|single)$")
    model: str = "qwen2.5:7b-instruct-q4_K_M"
    ollama_base_url: str = "http://127.0.0.1:11434"
    context_window: int = Field(default=4096, ge=1024, le=32768)
    embedding_model: str = "BAAI/bge-small-zh-v1.5"
    feishu_webhook: str = ""
    allow_real_alerts: bool = False
    cloud_base_url: str = ""
    cloud_api_key: str = ""
    cloud_model: str = ""
    ticket_agent_url: str = "http://127.0.0.1:9999"
    policy_mode: str = Field(default="fixed", pattern="^(fixed|linucb)$")
    queue_maxsize: int = Field(default=32, ge=4, le=1024)
    agent_timeout_seconds: float = Field(default=300.0, ge=5.0)
    message_max_retries: int = Field(default=1, ge=0, le=3)

    @classmethod
    def from_env(cls, **overrides: object) -> "Settings":
        _load_dotenv()
        values: dict[str, object] = {
            "db_path": os.getenv("SIGNALGUARD_DB_PATH", "./data/runtime/signalguard.db"),
            "chroma_path": os.getenv(
                "SIGNALGUARD_CHROMA_PATH", "./data/runtime/chroma"
            ),
            "llm_mode": os.getenv("SIGNALGUARD_LLM_MODE", "auto"),
            "triage_mode": os.getenv("SIGNALGUARD_TRIAGE_MODE", "facts"),
            "model": os.getenv(
                "SIGNALGUARD_MODEL", "qwen2.5:7b-instruct-q4_K_M"
            ),
            "ollama_base_url": os.getenv(
                "SIGNALGUARD_OLLAMA_BASE_URL", "http://127.0.0.1:11434"
            ),
            "context_window": int(
                os.getenv("SIGNALGUARD_CONTEXT_WINDOW", "4096")
            ),
            "embedding_model": os.getenv(
                "SIGNALGUARD_EMBEDDING_MODEL", "BAAI/bge-small-zh-v1.5"
            ),
            "feishu_webhook": os.getenv("SIGNALGUARD_FEISHU_WEBHOOK", ""),
            "allow_real_alerts": _as_bool(
                os.getenv("SIGNALGUARD_ALLOW_REAL_ALERTS"), False
            ),
            "cloud_base_url": os.getenv("SIGNALGUARD_CLOUD_BASE_URL", ""),
            "cloud_api_key": os.getenv("SIGNALGUARD_CLOUD_API_KEY", ""),
            "cloud_model": os.getenv("SIGNALGUARD_CLOUD_MODEL", ""),
            "ticket_agent_url": os.getenv(
                "SIGNALGUARD_TICKET_AGENT_URL", "http://127.0.0.1:9999"
            ),
            "policy_mode": os.getenv("SIGNALGUARD_POLICY_MODE", "fixed"),
            "queue_maxsize": int(os.getenv("SIGNALGUARD_QUEUE_MAXSIZE", "32")),
            "agent_timeout_seconds": float(
                os.getenv("SIGNALGUARD_AGENT_TIMEOUT_SECONDS", "300")
            ),
            "message_max_retries": int(
                os.getenv("SIGNALGUARD_MESSAGE_MAX_RETRIES", "1")
            ),
        }
        values.update({k: v for k, v in overrides.items() if v is not None})
        settings = cls(**values)
        settings.ensure_directories()
        return settings

    def ensure_directories(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.chroma_path.mkdir(parents=True, exist_ok=True)
