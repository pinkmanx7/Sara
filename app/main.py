"""FastAPI application factory and static SPA mount for J.A.R.V.I.S."""

from __future__ import annotations

import threading
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Iterator

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import BASE_DIR, settings
from app.db import Database
from app.llm import DEFAULT_PERSONA, JarvisAgent, OllamaClient
from app.net import close_client
from app.routers import assistant, boss, finance, google, phone, projects, sections
from app.security import ALLOWED_LOCAL_ORIGINS, SecurityShieldMiddleware
from app.services.agents_hub import AgentsHub
from app.services.boss_brain import BossBrainService
from app.services.live_sync import live_sync
from app.services.memory import MemoryService
from app.services.scheduler import BackgroundScheduler
from app.services.wake_word import WakeWordListener
from app.tools import ToolExecutor


def _prewarm(ollama_url: str, model: str, embed_model: str) -> None:
    """Load chat + voice models slightly after boot so port 8000 responds instantaneously."""
    import time

    time.sleep(1.8)
    client = OllamaClient(
        ollama_url,
        timeout_seconds=settings.ollama_timeout_seconds,
        keep_alive=settings.ollama_keep_alive,
        num_ctx=settings.ollama_num_ctx,
    )
    try:
        client.chat(model=model, messages=[{"role": "user", "content": "ping"}], tools=None)
    except Exception:
        pass
    try:
        from app.services.voice import prewarm_voice_pipeline
        prewarm_voice_pipeline(voice_name="en_US-kristin-medium")
    except Exception:
        pass
    try:
        from app.net import get_client

        get_client().post(
            f"{ollama_url.rstrip('/')}/api/embeddings",
            json={"model": embed_model, "prompt": "warmup"},
            timeout=settings.ollama_embed_timeout_seconds,
        )
    except Exception:
        pass


def create_app(db_path: Path | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    resolved_db = Path(db_path) if db_path else settings.db_path
    db = Database(resolved_db)
    db.seed_defaults(
        {
            "ollama_base_url": settings.ollama_base_url,
            "ollama_model": settings.ollama_model,
            "ollama_embed_model": settings.ollama_embed_model,
            "ollama_keep_alive": settings.ollama_keep_alive,
            "ollama_num_ctx": str(settings.ollama_num_ctx),
            "ollama_timeout_seconds": str(settings.ollama_timeout_seconds),
            "workspace_root": str(settings.workspace_root),
            "persona_prompt": DEFAULT_PERSONA,
            "voice_enabled": "true",
            "voice_engine": "piper",
            "voice_name": "en_US-kristin-medium",
            "voice_pitch": "5",
            "voice_rate": "2",
            "voice_auto_speak": "true",
            "wake_word_enabled": "false",
            "low_memory_mode": "true",
            "wake_word_list": "Hey SARA, SARA",
            "voice_language": "auto",
            "permission_level2_mode": "auto",
        }
    )

    # Auto-heal stale workspace_root or project repo_path if the repository folder moved (e.g. D:\Jarvis -> D:\SARA)
    saved_ws = db.get_settings_map().get("workspace_root", "")
    if saved_ws and not Path(saved_ws).exists() and settings.workspace_root.exists():
        db.set_setting("workspace_root", str(settings.workspace_root))
    with db.connect() as conn:
        for row in conn.execute("SELECT id, name, repo_path FROM projects").fetchall():
            rp = str(row["repo_path"] or "").strip()
            if rp and not Path(rp).exists() and settings.workspace_root.exists():
                if row["name"] == "SARA AGENT Core" or Path(rp).name.lower() in ("jarvis", "sara"):
                    conn.execute(
                        "UPDATE projects SET repo_path = ? WHERE id = ?",
                        (str(settings.workspace_root), row["id"]),
                    )

    memory_service = MemoryService(db)
    boss_db_path = (
        resolved_db.parent / f"{resolved_db.stem}_boss.db"
        if db_path is not None
        else settings.boss_db_path
    )
    boss_brain = BossBrainService(boss_db_path, main_db=db)
    tool_executor = ToolExecutor(db, memory_service, boss_brain=boss_brain)
    agent = JarvisAgent(db, memory_service, tool_executor, boss_brain=boss_brain)
    boss_brain.tool_executor = tool_executor
    boss_brain.agent = agent
    boss_brain.analyze_existing_databases()
    scheduler = BackgroundScheduler(db, agent, poll_seconds=10.0, boss_brain=boss_brain)
    wake_listener = WakeWordListener(db, agent=agent)
    agents_hub = AgentsHub(
        db=db,
        memory_service=memory_service,
        boss_brain=boss_brain,
        tool_executor=tool_executor,
        agent=agent,
        wake_listener=wake_listener,
    )
    tool_executor.agents_hub = agents_hub

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> Iterator[None]:
        import asyncio
        live_sync.set_loop(asyncio.get_running_loop())
        scheduler.start()
        settings_map = db.get_settings_map()
        if db_path is None and settings_map.get("wake_word_enabled", "false") == "true":
            wake_listener.start()
        # Only prewarm heavy models eagerly if low_memory_mode is disabled
        if settings.prewarm_models and settings_map.get("low_memory_mode", "true") != "true":
            thread = threading.Thread(
                target=_prewarm,
                args=(
                    settings_map.get("ollama_base_url", settings.ollama_base_url),
                    settings_map.get("ollama_model", settings.ollama_model),
                    settings_map.get("ollama_embed_model", settings.ollama_embed_model),
                ),
                daemon=True,
                name="jarvis-prewarm",
            )
            thread.start()
        try:
            yield
        finally:
            wake_listener.stop()
            scheduler.stop()
            close_client()

    application = FastAPI(
        title="SARA AGENT Local Assistant", version="1.2.0", lifespan=lifespan
    )
    application.add_middleware(SecurityShieldMiddleware)
    # Compress the SPA bundle + JSON payloads (no-op for tiny responses).
    application.add_middleware(GZipMiddleware, minimum_size=800)
    # CORS must be outermost so preflights and shield rejections still get CORS headers.
    application.add_middleware(
        CORSMiddleware,
        allow_origins=ALLOWED_LOCAL_ORIGINS,
        allow_origin_regex=(
            r"^https?://(127\.0\.0\.1|localhost|10\.\d+\.\d+\.\d+|192\.168\.\d+\.\d+|172\.(1[6-9]|2\d|3[0-1])\.\d+\.\d+)(:\d+)?$"
            r"|^https://[a-zA-Z0-9.-]+\.(onrender\.com|up\.railway\.app|fly\.dev|trycloudflare\.com|ngrok-free\.app)$"
        ),
        allow_credentials=True,
        allow_methods=["GET", "POST", "PATCH", "DELETE", "OPTIONS"],
        allow_headers=["Content-Type", "Authorization", "X-Sara-Phone-Token", "X-Proxy-Auth"],
    )

    application.state.db = db
    application.state.memory_service = memory_service
    application.state.tool_executor = tool_executor
    application.state.agent = agent
    application.state.boss_brain = boss_brain
    application.state.scheduler = scheduler
    application.state.wake_listener = wake_listener
    application.state.agents_hub = agents_hub

    application.include_router(projects.router)
    application.include_router(assistant.router)
    application.include_router(boss.router)
    application.include_router(sections.router)
    application.include_router(google.router)
    application.include_router(phone.router)
    application.include_router(finance.router)

    static_dir = BASE_DIR / "static"
    if static_dir.exists():
        application.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

        @application.get("/", include_in_schema=False)
        def serve_index() -> FileResponse:
            return FileResponse(static_dir / "index.html")

    mobile_dir = BASE_DIR / "android-app" / "www"
    if mobile_dir.exists():
        application.mount("/mobile", StaticFiles(directory=str(mobile_dir), html=True), name="mobile_app")

    @application.get("/health", include_in_schema=False)
    def health_probe() -> dict[str, str]:
        """Simple liveness alias for local monitors that probe /health."""
        return {"status": "ok"}

    @application.post("/mcp", include_in_schema=False)
    def mcp_jsonrpc_endpoint(payload: dict) -> dict:
        """Model Context Protocol JSON-RPC 2.0 endpoint over HTTP."""
        from app.mcp_server import handle_mcp_jsonrpc

        return handle_mcp_jsonrpc(payload, application.state)

    return application


app = create_app()
