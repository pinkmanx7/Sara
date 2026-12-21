"""Assistant chat, memory vault, daily briefing, approvals, habits, and system settings routes."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
from typing import Any, Iterator

import psutil
from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import StreamingResponse

from app.config import settings
from app.db import utc_now
from app.llm import OllamaClient, RECOMMENDED_MEDIUM_MODELS
from app.models import (
    ApprovalDecision,
    BrainDumpRequest,
    ChatRequest,
    HabitCreate,
    MemoryCreate,
    ScheduledJobCreate,
    SettingsUpdate,
)
from app.services.briefing import build_daily_briefing, parse_and_store_brain_dump
from app.services.reminders import parse_remind_at

router = APIRouter(prefix="/api", tags=["assistant"])


@router.get("/health")
def health(request: Request) -> dict[str, Any]:
    db = request.app.state.db
    settings_map = db.get_settings_map()
    ollama_url = settings_map.get("ollama_base_url", settings.ollama_base_url)
    ollama = OllamaClient(ollama_url).status()
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage(str(db.db_path.anchor or "/"))
    with db.connect() as conn:
        counts = {
            "projects": conn.execute("SELECT COUNT(*) FROM projects WHERE status != 'archived'").fetchone()[0],
            "open_tasks": conn.execute("SELECT COUNT(*) FROM tasks WHERE status != 'done'").fetchone()[0],
            "memories": conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0],
            "pending_approvals": conn.execute("SELECT COUNT(*) FROM action_proposals WHERE status = 'pending'").fetchone()[0],
        }
    return {
        "status": "ok",
        "app_name": settings.app_name,
        "active_model": settings_map.get("ollama_model", settings.ollama_model),
        "embed_model": settings_map.get("ollama_embed_model", settings.ollama_embed_model),
        "ollama": ollama,
        "system": {
            "cpu_percent": psutil.cpu_percent(interval=None),
            "memory_percent": mem.percent,
            "memory_used_gb": round(mem.used / (1024**3), 2),
            "memory_total_gb": round(mem.total / (1024**3), 2),
            "disk_free_gb": round(disk.free / (1024**3), 2),
        },
        "counts": counts,
    }


@router.post("/chat")
def chat(payload: ChatRequest, request: Request) -> dict[str, Any]:
    agent = request.app.state.agent
    return agent.handle_chat(
        user_message=payload.message,
        conversation_id=payload.conversation_id,
        project_id=payload.project_id,
        model_override=payload.model,
    )


@router.post("/chat/stream")
def chat_stream(payload: ChatRequest, request: Request) -> StreamingResponse:
    agent = request.app.state.agent

    def event_stream() -> Iterator[str]:
        result = agent.handle_chat(
            user_message=payload.message,
            conversation_id=payload.conversation_id,
            project_id=payload.project_id,
            model_override=payload.model,
        )
        yield f"data: {json.dumps({'type': 'meta', 'conversation_id': result['conversation_id'], 'model_used': result['model_used'], 'tool_events': result.get('tool_events', [])})}\n\n"
        reply = result.get("reply") or ""
        # Stream smoothly in small word chunks for responsive ChatGPT-like rendering
        words = reply.split(" ")
        for i in range(0, len(words), 3):
            chunk = " ".join(words[i : i + 3]) + (" " if i + 3 < len(words) else "")
            yield f"data: {json.dumps({'type': 'token', 'text': chunk})}\n\n"
        yield f"data: {json.dumps({'type': 'done', 'reply': reply})}\n\n"

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.get("/conversations")
def list_conversations(request: Request, limit: int = 50) -> list[dict[str, Any]]:
    db = request.app.state.db
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT c.id, c.project_id, p.name AS project_name, c.title, c.created_at, c.updated_at,
                   COUNT(m.id) AS message_count
            FROM conversations c
            LEFT JOIN projects p ON p.id = c.project_id
            LEFT JOIN messages m ON m.conversation_id = c.id
            GROUP BY c.id
            ORDER BY c.updated_at DESC, c.id DESC
            LIMIT ?
            """,
            (limit,),
        ).fetchall()
    return [dict(r) for r in rows]


@router.delete("/conversations/{conversation_id}")
def delete_conversation(conversation_id: int, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    with db.connect() as conn:
        cur = conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Conversation not found")
    return {"deleted": True, "id": conversation_id}


@router.get("/conversations/{conversation_id}/messages")
def get_conversation_messages(conversation_id: int, request: Request) -> list[dict[str, Any]]:
    db = request.app.state.db
    with db.connect() as conn:
        rows = conn.execute(
            """
            SELECT id, conversation_id, role, content, tool_calls_json, context_used_json, model_used, created_at
            FROM messages
            WHERE conversation_id = ?
            ORDER BY id ASC
            """,
            (conversation_id,),
        ).fetchall()
    return [
        {
            "id": r["id"],
            "conversation_id": r["conversation_id"],
            "role": r["role"],
            "content": r["content"],
            "tool_calls": json.loads(r["tool_calls_json"] or "[]"),
            "context_used": json.loads(r["context_used_json"] or "{}"),
            "model_used": r["model_used"],
            "created_at": r["created_at"],
        }
        for r in rows
    ]


@router.get("/memories")
def list_memories(request: Request, project_id: int | None = None, limit: int = 40) -> list[dict[str, Any]]:
    return request.app.state.memory_service.list_recent(project_id=project_id, limit=limit)


@router.get("/memories/search")
def search_memories(request: Request, q: str = "", project_id: int | None = None, limit: int = 8) -> list[dict[str, Any]]:
    return request.app.state.memory_service.search(query=q, project_id=project_id, limit=limit)


@router.post("/memories", status_code=201)
def create_memory(payload: MemoryCreate, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    if payload.project_id is not None:
        with db.connect() as conn:
            if not conn.execute("SELECT 1 FROM projects WHERE id = ?", (payload.project_id,)).fetchone():
                raise HTTPException(status_code=404, detail="Project not found")
    return request.app.state.memory_service.add_memory(
        content=payload.content,
        kind=payload.kind,
        project_id=payload.project_id,
        tags=payload.tags,
    )


@router.patch("/memories/{memory_id}")
def update_memory(memory_id: int, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    tags = payload.get("tags") if isinstance(payload.get("tags"), list) else None
    updated = request.app.state.memory_service.update_memory(
        memory_id,
        content=payload.get("content"),
        kind=payload.get("kind"),
        tags=tags,
    )
    if updated is None:
        raise HTTPException(status_code=404, detail="Memory not found")
    return updated


@router.get("/memories/export")
def export_memories(request: Request, limit: int = 500) -> dict[str, Any]:
    return request.app.state.memory_service.export_memories(limit=limit)


@router.delete("/memories/{memory_id}")
def delete_memory(memory_id: int, request: Request) -> dict[str, Any]:
    if not request.app.state.memory_service.delete_memory(memory_id):
        raise HTTPException(status_code=404, detail="Memory not found")
    return {"deleted": True, "id": memory_id}


@router.get("/briefing")
def daily_briefing(request: Request) -> dict[str, Any]:
    return build_daily_briefing(request.app.state.db)


@router.post("/brain-dump")
def brain_dump(payload: BrainDumpRequest, request: Request) -> dict[str, Any]:
    if payload.project_id is not None:
        with request.app.state.db.connect() as conn:
            if not conn.execute("SELECT 1 FROM projects WHERE id = ?", (payload.project_id,)).fetchone():
                raise HTTPException(status_code=404, detail="Project not found")
    return parse_and_store_brain_dump(
        db=request.app.state.db,
        memory_service=request.app.state.memory_service,
        text=payload.text,
        default_project_id=payload.project_id,
    )


@router.get("/approvals")
def list_approvals(request: Request, status: str | None = None) -> list[dict[str, Any]]:
    db = request.app.state.db
    sql = "SELECT * FROM action_proposals"
    params: list[Any] = []
    if status:
        sql += " WHERE status = ?"
        params.append(status)
    sql += " ORDER BY id DESC LIMIT 30"
    with db.connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [
        {
            "id": r["id"],
            "conversation_id": r["conversation_id"],
            "tool_name": r["tool_name"],
            "arguments": json.loads(r["arguments_json"] or "{}"),
            "summary": r["summary"],
            "status": r["status"],
            "result": json.loads(r["result_json"] or "{}"),
            "created_at": r["created_at"],
            "resolved_at": r["resolved_at"],
        }
        for r in rows
    ]


@router.post("/approvals/{proposal_id}/approve")
def approve_proposal(proposal_id: int, request: Request, decision: ApprovalDecision | None = None) -> dict[str, Any]:
    try:
        result = request.app.state.tool_executor.resolve_proposal(proposal_id, approve=True)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if decision and decision.note.strip():
        request.app.state.db.log_activity(
            "approval.note", f"Note on approved proposal #{proposal_id}: {decision.note.strip()[:300]}"
        )
    return result


@router.post("/approvals/{proposal_id}/reject")
def reject_proposal(proposal_id: int, request: Request, decision: ApprovalDecision | None = None) -> dict[str, Any]:
    try:
        result = request.app.state.tool_executor.resolve_proposal(proposal_id, approve=False)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if decision and decision.note.strip():
        request.app.state.db.log_activity(
            "approval.note", f"Note on rejected proposal #{proposal_id}: {decision.note.strip()[:300]}"
        )
    return result


@router.post("/approvals/clear")
def clear_pending_approvals(request: Request) -> dict[str, Any]:
    """Safely dismiss/reject all currently pending approvals in the chatbox without executing them."""
    now = utc_now()
    with request.app.state.db.connect() as conn:
        cur = conn.execute(
            "UPDATE action_proposals SET status = 'rejected', resolved_at = ? WHERE status = 'pending'",
            (now,),
        )
        cleared = int(cur.rowcount or 0)
    if cleared:
        request.app.state.db.log_activity("approval.clear", f"Cleared {cleared} pending approval(s) from chatbox")
    return {"cleared": cleared}


@router.get("/habits")
def list_habits(request: Request) -> list[dict[str, Any]]:
    today = datetime.now(IST).date().isoformat()
    with request.app.state.db.connect() as conn:
        rows = conn.execute("SELECT * FROM habits ORDER BY id ASC").fetchall()
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "target_cadence": r["target_cadence"],
            "streak": r["streak"],
            "checked_today": r["last_checked_date"] == today,
        }
        for r in rows
    ]


@router.post("/habits", status_code=201)
def create_habit(payload: HabitCreate, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    with db.connect() as conn:
        existing = conn.execute("SELECT id FROM habits WHERE name = ?", (payload.name.strip(),)).fetchone()
        if existing:
            raise HTTPException(status_code=409, detail="Habit already exists")
        cur = conn.execute(
            "INSERT INTO habits (name, target_cadence, streak, created_at) VALUES (?, ?, 0, ?)",
            (payload.name.strip(), payload.target_cadence, utc_now()),
        )
        row = conn.execute("SELECT * FROM habits WHERE id = ?", (cur.lastrowid,)).fetchone()
    return {
        "id": row["id"],
        "name": row["name"],
        "target_cadence": row["target_cadence"],
        "streak": row["streak"],
        "checked_today": False,
    }


@router.post("/habits/{habit_id}/checkin")
def checkin_habit(habit_id: int, request: Request) -> dict[str, Any]:
    today = datetime.now(IST).date().isoformat()
    db = request.app.state.db
    with db.connect() as conn:
        row = conn.execute("SELECT * FROM habits WHERE id = ?", (habit_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Habit not found")
        if row["last_checked_date"] == today:
            return {
                "id": row["id"],
                "name": row["name"],
                "streak": row["streak"],
                "checked_today": True,
            }
        previous = row["last_checked_date"]
        try:
            gap = (date.fromisoformat(today) - date.fromisoformat(previous)).days if previous else None
        except ValueError:
            gap = None
        # A missed day breaks the streak; only a consecutive-day check-in extends it.
        new_streak = int(row["streak"]) + 1 if gap == 1 else 1
        conn.execute(
            "UPDATE habits SET streak = ?, last_checked_date = ? WHERE id = ?",
            (new_streak, today, habit_id),
        )
    db.log_activity("habit.checkin", f"Checked in '{row['name']}' (streak {new_streak})")
    return {"id": habit_id, "name": row["name"], "streak": new_streak, "checked_today": True}


@router.get("/activity")
def list_activity(request: Request, limit: int = 20) -> list[dict[str, Any]]:
    with request.app.state.db.connect() as conn:
        rows = conn.execute("SELECT * FROM activity_logs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
    return [
        {
            "id": r["id"],
            "event_type": r["event_type"],
            "summary": r["summary"],
            "metadata": json.loads(r["metadata_json"] or "{}"),
            "created_at": r["created_at"],
        }
        for r in rows
    ]


@router.get("/settings")
def get_settings(request: Request) -> dict[str, Any]:
    settings_map = request.app.state.db.get_settings_map()
    ollama_url = settings_map.get("ollama_base_url", settings.ollama_base_url)
    return {
        "settings": settings_map,
        "recommended_models": RECOMMENDED_MEDIUM_MODELS,
        "ollama": OllamaClient(ollama_url).status(),
    }


@router.post("/settings")
def update_settings(payload: SettingsUpdate, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    updates = payload.model_dump(exclude_none=True)
    for k, v in updates.items():
        db.set_setting(k, str(v).strip())
    db.log_activity("settings.updated", f"Updated settings: {', '.join(updates.keys())}")
    return get_settings(request)


@router.get("/security/status")
def security_status() -> dict[str, Any]:
    return {
        "shield_active": True,
        "protections": [
            "Content-Security-Policy (strict local-only)",
            "X-Frame-Options: DENY & X-Content-Type-Options: nosniff",
            "Local-only CORS origin lock",
            "Sliding-window rate limiter on AI, Voice & Google routes",
            "Payload size guard & Workspace path sandbox",
            "Human-in-the-loop approval gate for destructive/email/SMS actions",
            "Persistent backend background scheduler (runs even when UI is closed)",
        ],
    }


@router.get("/jobs")
def list_scheduled_jobs(request: Request) -> list[dict[str, Any]]:
    with request.app.state.db.connect() as conn:
        rows = conn.execute("SELECT * FROM scheduled_jobs ORDER BY id DESC LIMIT 30").fetchall()
    return [dict(r) for r in rows]


@router.post("/jobs", status_code=201)
def create_scheduled_job(payload: ScheduledJobCreate, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    run_at = parse_remind_at(payload.command_text, explicit_iso=payload.run_at)
    now = utc_now()
    with db.connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO scheduled_jobs (name, command_text, run_at, interval_mins, status, created_at)
            VALUES (?, ?, ?, ?, 'pending', ?)
            """,
            (payload.name.strip(), payload.command_text.strip(), run_at, payload.interval_mins, now),
        )
        row = conn.execute("SELECT * FROM scheduled_jobs WHERE id = ?", (cur.lastrowid,)).fetchone()
    db.log_activity("job.scheduled", f"Scheduled background job '{payload.name.strip()}' for {run_at}")
    return dict(row)


@router.delete("/jobs/{job_id}")
def delete_scheduled_job(job_id: int, request: Request) -> dict[str, Any]:
    with request.app.state.db.connect() as conn:
        cur = conn.execute("DELETE FROM scheduled_jobs WHERE id = ?", (job_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Job not found")
    return {"deleted": True, "id": job_id}


@router.get("/agents/status")
def get_agents_status(request: Request) -> dict[str, Any]:
    return request.app.state.agents_hub.get_agents_status()


@router.post("/agents/dispatch")
def dispatch_agent_task(payload: dict[str, str], request: Request) -> dict[str, Any]:
    agent_id = (payload.get("agent_id") or "boss_brain").strip()
    instruction = (payload.get("instruction") or "").strip()
    if not instruction:
        raise HTTPException(status_code=400, detail="instruction is required")
    return request.app.state.agents_hub.dispatch(agent_id, instruction)


@router.post("/agents/pipeline")
def dispatch_agent_pipeline(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    steps = payload.get("steps") or []
    if not isinstance(steps, list) or not steps:
        raise HTTPException(status_code=400, detail="steps list is required")
    return request.app.state.agents_hub.dispatch_pipeline(steps)


@router.post("/agents/stop")
def stop_agent_tasks(payload: dict[str, Any] = Body(default_factory=dict), request: Request = None) -> dict[str, Any]:
    aid = str((payload or {}).get("agent_id") or "all").strip()
    return request.app.state.agents_hub.stop_agent(aid)


@router.post("/agents/{agent_id}/retry")
def retry_agent_task(agent_id: str, request: Request) -> dict[str, Any]:
    return request.app.state.agents_hub.retry_agent(agent_id)


@router.post("/windows/run")
def run_windows_action(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    from app.services.windows_auto import run_windows_automation

    action = str(payload.get("action") or "").strip()
    target = str(payload.get("target") or "").strip()
    query = str(payload.get("query") or "").strip()
    val = payload.get("value")
    if not action:
        raise HTTPException(status_code=400, detail="action is required")
    res = run_windows_automation(action=action, target=target, value=int(val) if val is not None else None, query=query)
    request.app.state.db.log_activity("windows.automation", f"Local Alexa automation: {action} {target or query}".strip())
    return res


@router.get("/memories/consolidate")
@router.post("/memories/consolidate")
def consolidate_memories(request: Request, payload: dict[str, Any] = Body(default_factory=dict)) -> dict[str, Any]:
    text = str((payload or {}).get("text") or "").strip()
    pid = (payload or {}).get("project_id")
    saved = request.app.state.memory_service.auto_extract_from_turn(text, project_id=pid) if text else []
    with request.app.state.db.connect() as conn:
        total = conn.execute("SELECT COUNT(*) FROM memories").fetchone()[0]
    return {"extracted_count": len(saved), "memories": saved, "total": total}


@router.get("/permissions/policy")
def get_permissions_policy(request: Request) -> dict[str, Any]:
    """Return active 3-level Windows & Agent permission matrix."""
    s = request.app.state.db.get_settings_map()
    l2_mode = s.get("permission_level2_mode", "auto")
    return {
        "permission_level2_mode": l2_mode,
        "levels": [
            {
                "level": 1,
                "name": "Search, Calculations & Read-Only System Info",
                "approval": "Automatic",
                "tools": ["web_search", "calculate", "convert_currency", "system_info", "list_apps", "list_files", "read_file", "screenshot"],
            },
            {
                "level": 2,
                "name": "Open Applications, Create Ordinary Files & Reminders",
                "approval": "Configurable",
                "current_mode": l2_mode,
                "tools": ["launch_app", "create_local_file", "create_reminder", "open_file", "window_control", "type_text", "volume", "media"],
            },
            {
                "level": 3,
                "name": "Delete Files, Install Software, Send Emails, Purchases & Admin PowerShell",
                "approval": "Explicit confirmation",
                "tools": ["delete_local_files", "install_software", "send_email", "send_sms_message", "purchase_item", "run_admin_powershell", "delete_task"],
            },
        ],
    }
