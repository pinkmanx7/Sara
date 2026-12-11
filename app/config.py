"""Configuration management for J.A.R.V.I.S."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _env_int(name: str, default: int) -> int:
    """Read an integer env var without letting a typo crash application import."""
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return int(str(raw).strip())
    except ValueError:
        print(f"[SARA] Invalid {name}={raw!r}; using default {default}.")
        return default


def _env_float(name: str, default: float) -> float:
    """Read a float env var without letting a typo crash application import."""
    raw = os.getenv(name)
    if raw is None or not str(raw).strip():
        return default
    try:
        return float(str(raw).strip())
    except ValueError:
        print(f"[SARA] Invalid {name}={raw!r}; using default {default}.")
        return default


@dataclass
class Settings:
    """Runtime settings loaded from environment variables with sensible local defaults."""

    app_name: str = os.getenv("SARA_APP_NAME", os.getenv("JARVIS_APP_NAME", "SARA AGENT"))
    host: str = os.getenv("JARVIS_HOST", "127.0.0.1")
    port: int = _env_int("PORT", _env_int("JARVIS_PORT", 8000))
    db_path: Path = Path(os.getenv("JARVIS_DB_PATH", str(BASE_DIR / "data" / "sara.db")))
    boss_db_path: Path = Path(os.getenv("SARA_BOSS_DB_PATH", str(BASE_DIR / "data" / "boss_sara.db")))
    ollama_base_url: str = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434").rstrip("/")
    ollama_model: str = os.getenv("OLLAMA_MODEL", "qwen2.5:7b")
    ollama_embed_model: str = os.getenv("OLLAMA_EMBED_MODEL", "nomic-embed-text")
    ollama_timeout_seconds: float = _env_float("OLLAMA_TIMEOUT_SECONDS", 90.0)
    # Keep the model resident between prompts so it does not reload (5-15s) per turn.
    ollama_keep_alive: str = os.getenv("OLLAMA_KEEP_ALIVE", "30m")
    # Smaller KV cache = faster prefill and lower memory for chat-sized contexts.
    ollama_num_ctx: int = _env_int("OLLAMA_NUM_CTX", 4096)
    ollama_embed_timeout_seconds: float = _env_float("OLLAMA_EMBED_TIMEOUT_SECONDS", 10.0)
    # Load models in the background at startup so the first prompt is not cold.
    prewarm_models: bool = os.getenv("JARVIS_PREWARM", "1").lower() not in ("0", "false", "no")
    # Upper bound of memories scanned for vector recall (protects pathological vaults).
    memory_vector_limit: int = _env_int("JARVIS_MEMORY_VECTOR_LIMIT", 20000)
    # Workspace sandbox root: file-scanning tools may not escape this directory
    # when explicitly configured (via .env or the Settings UI).
    workspace_root: Path = Path(os.getenv("JARVIS_WORKSPACE_ROOT", str(BASE_DIR)))
    workspace_sandbox_enabled: bool = "JARVIS_WORKSPACE_ROOT" in os.environ

    def ensure_paths(self) -> None:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.boss_db_path.parent.mkdir(parents=True, exist_ok=True)


settings = Settings()
