"""Phone Bridge API routes (SMS & Notifications) with constant-time token protection."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Header, HTTPException, Request, Response, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from app.config import settings
from app.db import utc_now
from app.models import PhoneSendRequest, PhoneWebhookMessage
from app.services.live_sync import live_sync
from app.services.reminders import parse_remind_at
from app.services.phone_bridge import (
    ensure_phone_token,
    get_lan_ip,
    push_to_ntfy_if_configured,
    record_phone_event,
    rotate_phone_token,
    verify_phone_token,
)

router = APIRouter(prefix="/api/phone", tags=["phone-bridge"])


@router.get("/status")
def phone_status(request: Request) -> dict[str, Any]:
    db = request.app.state.db
    token = ensure_phone_token(db)
    s = db.get_settings_map()
    lan_ip = get_lan_ip()
    port = request.url.port or settings.port
    phone_connected = live_sync.phone_count() > 0
    phone_device = live_sync.get_phone_device()
    if not phone_device and s.get("last_phone_device_json"):
        try:
            import json
            phone_device = json.loads(s["last_phone_device_json"])
        except Exception:
            phone_device = {}
    if not phone_device:
        phone_device = {
            "device_name": "No Phone Linked",
            "device_model": "Connect Android app to fetch",
            "os_version": "--",
            "manufacturer": "--",
            "ram_gb": "--",
            "screen": "--",
            "ip": "--",
            "battery": "--",
            "network": "--",
            "connected": phone_connected,
        }
    phone_device["connected"] = phone_connected
    with db.connect() as conn:
        total_msgs = conn.execute("SELECT COUNT(*) FROM phone_messages").fetchone()[0]
        unread = conn.execute("SELECT COUNT(*) FROM phone_messages WHERE direction = 'inbound' AND status = 'received'").fetchone()[0]
    return {
        "paired": True,
        "lan_ip": lan_ip,
        "webhook_url": f"http://{lan_ip}:{port}/api/phone/webhook",
        "outbound_url": f"http://{lan_ip}:{port}/api/phone/outbound",
        "pairing_token": token,
        "ntfy_url": s.get("phone_ntfy_url", ""),
        "total_messages": total_msgs,
        "unread_count": unread,
        "phone_connected": phone_connected,
        "phone_device": phone_device,
    }


@router.post("/token/rotate")
def rotate_token(
    request: Request,
    x_sara_phone_token: str | None = Header(default=None),
) -> dict[str, str]:
    if not verify_phone_token(request.app.state.db, x_sara_phone_token):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Sara-Phone-Token")
    new_token = rotate_phone_token(request.app.state.db)
    return {"pairing_token": new_token}


@router.post("/ntfy")
def save_ntfy_url(payload: dict[str, str], request: Request) -> dict[str, str]:
    url = (payload.get("ntfy_url") or "").strip()
    if url and not url.startswith(("https://", "http://")):
        raise HTTPException(status_code=400, detail="ntfy URL must start with http:// or https://")
    request.app.state.db.set_setting("phone_ntfy_url", url)
    return {"ntfy_url": url}


@router.post("/webhook", status_code=201)
def phone_inbound_webhook(
    payload: PhoneWebhookMessage,
    request: Request,
    x_sara_phone_token: str | None = Header(default=None),
) -> dict[str, Any]:
    db = request.app.state.db
    if not verify_phone_token(db, x_sara_phone_token):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Sara-Phone-Token")
    from app.services.phone_bridge import triage_phone_message

    ev = record_phone_event(
        db=db,
        direction="inbound",
        channel=payload.channel,
        body=payload.body,
        sender=payload.sender,
        phone_number=payload.phone_number,
        app_name=payload.app_name,
        title=payload.title,
        status="received",
    )
    ev["triage"] = triage_phone_message(ev)
    return ev


@router.get("/digest")
def phone_smart_digest(request: Request, limit: int = 25) -> dict[str, Any]:
    from app.services.phone_bridge import get_urgent_phone_digest

    return get_urgent_phone_digest(request.app.state.db, limit=limit)


@router.get("/messages")
def list_phone_messages(request: Request, channel: str | None = None, limit: int = 30) -> list[dict[str, Any]]:
    db = request.app.state.db
    sql = "SELECT * FROM phone_messages"
    params: list[Any] = []
    if channel in ("sms", "notification"):
        sql += " WHERE channel = ?"
        params.append(channel)
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(limit)
    with db.connect() as conn:
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


@router.post("/send", status_code=201)
def queue_phone_outbound(payload: PhoneSendRequest, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    ntfy_sent = False
    if payload.channel == "notification":
        ntfy_sent = push_to_ntfy_if_configured(db, payload.title, payload.body, payload.ntfy_topic_url)
    item = record_phone_event(
        db=db,
        direction="outbound",
        channel=payload.channel,
        body=payload.body,
        phone_number=payload.phone_number,
        title=payload.title,
        status="sent" if ntfy_sent else "queued",
    )
    item["ntfy_pushed"] = ntfy_sent
    return item


@router.get("/outbound")
def poll_phone_outbound(
    request: Request,
    x_sara_phone_token: str | None = Header(default=None),
) -> list[dict[str, Any]]:
    """Polled securely by the user's phone (Tasker/MacroDroid) to deliver queued SMS or notifications."""
    db = request.app.state.db
    if not verify_phone_token(db, x_sara_phone_token):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Sara-Phone-Token")
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM phone_messages WHERE direction = 'outbound' AND status = 'queued' ORDER BY id ASC LIMIT 20"
        ).fetchall()
        ids = [r["id"] for r in rows]
        if ids:
            placeholders = ",".join("?" for _ in ids)
            conn.execute(f"UPDATE phone_messages SET status = 'sent' WHERE id IN ({placeholders})", ids)
    return [dict(r) for r in rows]


class PhoneAssignPayload(BaseModel):
    kind: str = Field(default="todo", pattern="^(todo|reminder)$")
    title: str = Field(..., min_length=1, max_length=240)
    instruction: str = ""
    priority: str = "medium"
    remind_at: str | None = None
    run_now: bool = True


@router.get("/sync")
def phone_live_snapshot(
    request: Request,
    x_sara_phone_token: str | None = Header(default=None),
) -> dict[str, Any]:
    """Return a live snapshot of Boss todos, tasks, reminders, and messages for the Android app."""
    db = request.app.state.db
    if not verify_phone_token(db, x_sara_phone_token):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Sara-Phone-Token")
    brain = request.app.state.boss_brain
    with db.connect() as conn:
        reminders = [
            dict(r)
            for r in conn.execute(
                "SELECT id, title, remind_at, status, created_at FROM reminders ORDER BY id DESC LIMIT 25"
            ).fetchall()
        ]
        tasks = [
            dict(r)
            for r in conn.execute(
                "SELECT id, title, status, priority, due_at, created_at FROM tasks ORDER BY id DESC LIMIT 25"
            ).fetchall()
        ]
        messages = [
            dict(r)
            for r in conn.execute(
                "SELECT id, direction, channel, sender, title, body, status, created_at FROM phone_messages ORDER BY id DESC LIMIT 20"
            ).fetchall()
        ]
        guild_messages = [
            dict(r)
            for r in conn.execute(
                "SELECT id, sender, body, created_at FROM guild_messages ORDER BY id DESC LIMIT 50"
            ).fetchall()
        ]
        projects = [
            dict(r)
            for r in conn.execute(
                "SELECT id, name, status, priority, description FROM projects ORDER BY id DESC LIMIT 20"
            ).fetchall()
        ]
        conversations = [
            dict(r)
            for r in conn.execute(
                "SELECT id, title, project_id, updated_at FROM conversations ORDER BY updated_at DESC LIMIT 20"
            ).fetchall()
        ]
        activity_logs = [
            dict(r)
            for r in conn.execute(
                "SELECT id, event_type, summary, created_at FROM activity_logs ORDER BY id DESC LIMIT 15"
            ).fetchall()
        ]
    guild_messages.reverse()
    return {
        "boss_todos": brain.list_todos(limit=25),
        "boss_profile": brain.get_profile().get("profile", {}),
        "tasks": tasks,
        "projects": projects,
        "reminders": reminders,
        "messages": messages,
        "guild_messages": guild_messages,
        "conversations": conversations,
        "activity_logs": activity_logs,
        "phone_connected": True,
        "server_time_utc": utc_now(),
    }


@router.post("/assign", status_code=201)
def phone_assign_item(
    payload: PhoneAssignPayload,
    request: Request,
    x_sara_phone_token: str | None = Header(default=None),
) -> dict[str, Any]:
    """Assign a Boss todo or reminder directly from the Android app and broadcast live."""
    db = request.app.state.db
    if not verify_phone_token(db, x_sara_phone_token):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Sara-Phone-Token")

    if payload.kind == "reminder":
        remind_iso = parse_remind_at(payload.title, explicit_iso=payload.remind_at)
        now = utc_now()
        with db.connect() as conn:
            cur = conn.execute(
                "INSERT INTO reminders (title, remind_at, status, created_at) VALUES (?, ?, 'pending', ?)",
                (payload.title.strip(), remind_iso, now),
            )
            rid = int(cur.lastrowid)
        db.log_activity("phone.reminder.assigned", f"Phone assigned reminder #{rid}: {payload.title}")
        item = {"id": rid, "title": payload.title.strip(), "remind_at": remind_iso, "status": "pending"}
        live_sync.broadcast("reminder.created", item)
        return {"kind": "reminder", "item": item}

    brain = request.app.state.boss_brain
    todo = brain.assign_todo(
        title=payload.title,
        instruction=payload.instruction or payload.title,
        category="phone",
        priority=payload.priority,
        auto_execute=True,
    )
    if payload.run_now:
        todo = brain.execute_todo(int(todo["id"]))
    live_sync.broadcast("boss_todo.updated", todo)
    return {"kind": "todo", "item": todo}


@router.post("/todos/{todo_id}/run")
def phone_run_todo(
    todo_id: int,
    request: Request,
    x_sara_phone_token: str | None = Header(default=None),
) -> dict[str, Any]:
    db = request.app.state.db
    if not verify_phone_token(db, x_sara_phone_token):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Sara-Phone-Token")
    try:
        todo = request.app.state.boss_brain.execute_todo(todo_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    live_sync.broadcast("boss_todo.updated", todo)
    return {"todo": todo}


class PhoneChatPayload(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    conversation_id: int | None = None
    project_id: int | None = None


@router.post("/chat")
def phone_chatspace(
    payload: PhoneChatPayload,
    request: Request,
    x_sara_phone_token: str | None = Header(default=None),
) -> dict[str, Any]:
    """Full SARA Chatspace endpoint for the Android Pro app (supports sessions & tools)."""
    db = request.app.state.db
    if not verify_phone_token(db, x_sara_phone_token):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Sara-Phone-Token")
    res = request.app.state.agent.handle_chat(
        user_message=payload.message.strip(),
        conversation_id=payload.conversation_id,
        project_id=payload.project_id,
    )
    live_sync.broadcast("chat.updated", {"conversation_id": res.get("conversation_id")})
    return res


@router.get("/conversations/{conv_id}/messages")
def phone_conversation_messages(
    conv_id: int,
    request: Request,
    x_sara_phone_token: str | None = Header(default=None),
) -> list[dict[str, Any]]:
    db = request.app.state.db
    if not verify_phone_token(db, x_sara_phone_token):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Sara-Phone-Token")
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, role, content, model_used, created_at FROM messages WHERE conversation_id = ? ORDER BY id ASC LIMIT 60",
            (conv_id,),
        ).fetchall()
    return [dict(r) for r in rows]


@router.post("/tasks/{task_id}/done")
def phone_complete_task(
    task_id: int,
    request: Request,
    x_sara_phone_token: str | None = Header(default=None),
) -> dict[str, Any]:
    db = request.app.state.db
    if not verify_phone_token(db, x_sara_phone_token):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Sara-Phone-Token")
    now = utc_now()
    with db.connect() as conn:
        cur = conn.execute(
            "UPDATE tasks SET status = 'done', completed_at = ?, updated_at = ? WHERE id = ?",
            (now, now, task_id),
        )
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail=f"Task #{task_id} not found")
    db.log_activity("phone.task.done", f"Phone marked task #{task_id} done")
    live_sync.broadcast("task.updated", {"id": task_id, "status": "done"})
    return {"id": task_id, "status": "done"}


@router.post("/voice")
def phone_voice_interact(
    payload: PhoneChatPayload,
    request: Request,
    x_sara_phone_token: str | None = Header(default=None),
) -> dict[str, Any]:
    """Fast interactive voice chat for Android Pro returning reply + Bold High-Pitch WAV audio."""
    import base64
    from app.services.voice import list_piper_models, synthesize_character_speech

    db = request.app.state.db
    if not verify_phone_token(db, x_sara_phone_token):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Sara-Phone-Token")
    res = request.app.state.agent.handle_chat(
        user_message=payload.message.strip(),
        conversation_id=payload.conversation_id,
        project_id=payload.project_id,
    )
    reply = (res.get("reply") or "").strip()
    audio_b64 = ""
    if reply:
        s = db.get_settings_map()
        piper_models = list_piper_models()
        engine = s.get("voice_engine") or ("piper" if piper_models else "sapi")
        fallback_voice = next((m["name"] for m in piper_models if "kristin" in m["name"].lower()), None) or (
            piper_models[0]["name"] if piper_models else "Microsoft Zira Desktop"
        )
        voice_name = s.get("voice_name") or fallback_voice
        try:
            pitch = int(s.get("voice_pitch", "5"))
        except (TypeError, ValueError):
            pitch = 5
        try:
            rate = int(s.get("voice_rate", "2"))
        except (TypeError, ValueError):
            rate = 2
        try:
            wav = synthesize_character_speech(reply, voice_name=voice_name, pitch=pitch, rate=rate, engine=engine)
            if wav:
                audio_b64 = base64.b64encode(wav).decode("ascii")
        except Exception:
            audio_b64 = ""
    live_sync.broadcast("chat.updated", {"conversation_id": res.get("conversation_id")})
    return {**res, "audio_wav_b64": audio_b64}


class PhoneCommandPayload(BaseModel):
    command: str = Field(..., min_length=1, max_length=2000)


@router.post("/command")
def phone_run_command(
    payload: PhoneCommandPayload,
    request: Request,
    x_sara_phone_token: str | None = Header(default=None),
) -> dict[str, Any]:
    """Execute any SARA command/prompt from the Android app and broadcast updates."""
    db = request.app.state.db
    if not verify_phone_token(db, x_sara_phone_token):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Sara-Phone-Token")
    res = request.app.state.agent.handle_chat(user_message=payload.command.strip())
    live_sync.broadcast("command.executed", {"command": payload.command.strip()})
    return {
        "reply": res.get("reply", ""),
        "model_used": res.get("model_used", ""),
        "tool_events": res.get("tool_events", []),
    }


class GuildMessagePayload(BaseModel):
    sender: str = Field(default="pc", pattern="^(pc|phone)$")
    body: str = Field(..., min_length=1, max_length=2000)
    execute: bool | None = None


def _is_guild_command(text: str, explicit: bool | None) -> bool:
    if explicit is True:
        return True
    if explicit is False:
        return False
    low = text.lower().strip()
    if low.startswith(("/", "!", "@sara", "run:", "task:", "todo:")):
        return True
    return any(
        k in low
        for k in (
            "fetch phone",
            "phone details",
            "phone model",
            "phone battery",
            "system status",
            "daily briefing",
            "remind me",
            "usd to inr",
            "usd into inr",
        )
    )


@router.get("/guild")
def list_guild_messages(
    request: Request,
    x_sara_phone_token: str | None = Header(default=None),
) -> list[dict[str, Any]]:
    db = request.app.state.db
    client_host = request.client.host if request.client else ""
    is_local = client_host in ("127.0.0.1", "::1", "localhost", "testclient", get_lan_ip())
    if not is_local and not verify_phone_token(db, x_sara_phone_token):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Sara-Phone-Token")
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, sender, body, created_at FROM guild_messages ORDER BY id DESC LIMIT 50"
        ).fetchall()
    return [dict(r) for r in reversed(rows)]


@router.post("/guild", status_code=201)
def post_guild_message(
    payload: GuildMessagePayload,
    request: Request,
    x_sara_phone_token: str | None = Header(default=None),
) -> dict[str, Any]:
    db = request.app.state.db
    client_host = request.client.host if request.client else ""
    is_local = client_host in ("127.0.0.1", "::1", "localhost", "testclient", get_lan_ip())
    if not is_local and not verify_phone_token(db, x_sara_phone_token):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Sara-Phone-Token")
    now = utc_now()
    body = payload.body.strip()
    with db.connect() as conn:
        cur = conn.execute(
            "INSERT INTO guild_messages (sender, body, created_at) VALUES (?, ?, ?)",
            (payload.sender, body, now),
        )
        gid = int(cur.lastrowid)
    item = {"id": gid, "sender": payload.sender, "body": body, "created_at": now}
    live_sync.broadcast("guild.message", item)

    if _is_guild_command(body, payload.execute):
        cmd = body.lstrip("/!").strip()
        if cmd.lower().startswith("@sara"):
            cmd = cmd[5:].strip()
        if cmd.lower().startswith("run:"):
            cmd = cmd[4:].strip()
        if cmd.lower() in ("phone", "fetch phone", "phone details", "phone model", "phone battery"):
            cmd = "fetch phone details"
        res = request.app.state.agent.handle_chat(user_message=cmd)
        reply = (res.get("reply") or "Executed.").strip()
        reply_ts = utc_now()
        with db.connect() as conn:
            rcur = conn.execute(
                "INSERT INTO guild_messages (sender, body, created_at) VALUES (?, ?, ?)",
                ("pc", f"[SARA Guild] {reply[:1500]}", reply_ts),
            )
            rgid = int(rcur.lastrowid)
        reply_item = {"id": rgid, "sender": "pc", "body": f"[SARA Guild] {reply[:1500]}", "created_at": reply_ts}
        live_sync.broadcast("guild.message", reply_item)
        item["guild_reply"] = reply_item
    return item


class PhoneDevicePayload(BaseModel):
    device_name: str = Field(default="Android Device", max_length=120)
    device_model: str = Field(default="Unknown Model", max_length=120)
    manufacturer: str = Field(default="", max_length=80)
    os_version: str = Field(default="Android", max_length=60)
    battery: str = Field(default="--", max_length=40)
    network: str = Field(default="Wi-Fi", max_length=40)
    ram_gb: str = Field(default="--", max_length=32)
    screen: str = Field(default="--", max_length=40)


@router.post("/device")
def update_phone_device(
    payload: PhoneDevicePayload,
    request: Request,
    x_sara_phone_token: str | None = Header(default=None),
) -> dict[str, Any]:
    """Receive and store the connected phone's original hardware name, model, OS, battery, and network."""
    db = request.app.state.db
    if not verify_phone_token(db, x_sara_phone_token):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Sara-Phone-Token")
    import json
    info = {
        "device_name": payload.device_name.strip() or "Android Device",
        "device_model": payload.device_model.strip() or "Unknown Model",
        "manufacturer": payload.manufacturer.strip() or "",
        "os_version": payload.os_version.strip() or "Android",
        "battery": payload.battery.strip() or "--",
        "network": payload.network.strip() or "Wi-Fi",
        "ram_gb": payload.ram_gb.strip() or "--",
        "screen": payload.screen.strip() or "--",
        "ip": request.client.host if request.client else "",
        "updated_at": utc_now(),
    }
    live_sync.set_phone_device(info)
    db.set_setting("last_phone_device_json", json.dumps(info))
    if getattr(request.app.state, "boss_brain", None) is not None:
        request.app.state.boss_brain.set_profile(
            "linked_phone",
            f"{info['device_name']} ({info['device_model']}, {info['os_version']})",
        )
        request.app.state.boss_brain.add_fact(
            "device",
            f"Boss's linked phone is {info['device_name']} (model {info['device_model']}, {info['os_version']}).",
            source_db="phone_live",
        )
    live_sync.broadcast("phone.device_updated", {**info, "connected": True})
    return {"ok": True, "phone_device": {**info, "connected": True}}


@router.post("/request-device")
def request_live_phone_details(request: Request) -> dict[str, Any]:
    """Ask the linked Android phone over WebSocket to push its latest original hardware/battery details immediately."""
    import time
    connected = live_sync.phone_count() > 0
    if connected:
        prev_ts = live_sync.get_phone_device().get("updated_at")
        live_sync.broadcast("phone.request_device", {"requested_at": utc_now()})
        for _ in range(12):
            time.sleep(0.1)
            cur = live_sync.get_phone_device()
            if cur.get("updated_at") and cur.get("updated_at") != prev_ts:
                break
    return {
        "requested": connected,
        "phone_connected": connected,
        "phone_device": live_sync.get_phone_device(),
    }


@router.get("/qr")
def phone_pairing_qr(request: Request) -> Response:
    """Return an SVG QR code encoding the local server URL + X-Sara-Phone-Token for 1-scan pairing."""
    import json
    import qrcode
    import qrcode.image.svg

    db = request.app.state.db
    token = ensure_phone_token(db)
    lan_ip = get_lan_ip()
    port = request.url.port or settings.port
    payload = json.dumps({"serverUrl": f"http://{lan_ip}:{port}", "token": token})
    img = qrcode.make(payload, image_factory=qrcode.image.svg.SvgPathImage)
    svg_bytes = img.to_string()
    return Response(content=svg_bytes, media_type="image/svg+xml")


@router.post("/run-pending")
def phone_run_pending_todos(
    request: Request,
    x_sara_phone_token: str | None = Header(default=None),
) -> dict[str, Any]:
    """Run all queued Boss tasks from the Android Pro app."""
    db = request.app.state.db
    client_host = request.client.host if request.client else ""
    is_local = client_host in ("127.0.0.1", "::1", "localhost", "testclient", get_lan_ip())
    if not is_local and not verify_phone_token(db, x_sara_phone_token):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Sara-Phone-Token")
    ran = request.app.state.boss_brain.run_pending_todos(limit=10)
    live_sync.broadcast("boss_todo.updated", {"count": len(ran)})
    return {"executed": ran, "count": len(ran)}


@router.post("/heal")
def phone_heal_connection(
    request: Request,
    x_sara_phone_token: str | None = Header(default=None),
) -> dict[str, Any]:
    """Run live server/phone self-check and return current LAN/hosting status."""
    db = request.app.state.db
    if not verify_phone_token(db, x_sara_phone_token):
        raise HTTPException(status_code=401, detail="Invalid or missing X-Sara-Phone-Token")
    lan_ip = get_lan_ip()
    return {
        "ok": True,
        "lan_ip": lan_ip,
        "server_url": f"http://{lan_ip}:8000",
        "phone_connected": live_sync.phone_count() > 0,
        "scheduler_alive": bool(getattr(request.app.state.scheduler, "_thread", None) and request.app.state.scheduler._thread.is_alive()),
        "server_time_utc": utc_now(),
    }


@router.websocket("/ws/live")
async def live_sync_ws(
    websocket: WebSocket,
    token: str = "",
    client: str = "",
    device_name: str = "",
    device_model: str = "",
    os_version: str = "",
) -> None:
    """Real-time WebSocket stream linking PC HUD and Android Pocket Link."""
    db = websocket.app.state.db
    client_host = websocket.client.host if websocket.client else ""
    is_local = client_host in ("127.0.0.1", "::1", "localhost", "testclient", get_lan_ip())
    if not is_local and not verify_phone_token(db, token):
        await websocket.close(code=1008)
        return
    is_phone = client == "phone" or (not is_local and bool(token))
    if is_phone and (device_name or device_model):
        live_sync.set_phone_device(
            {
                "device_name": device_name or "Android Device",
                "device_model": device_model or "Unknown Model",
                "os_version": os_version or "Android",
                "ip": client_host,
                "is_demo": False,
                "updated_at": utc_now(),
            }
        )
    await live_sync.connect(websocket, is_phone=is_phone)
    try:
        import asyncio
        await websocket.send_json(
            {
                "event": "connected",
                "data": {"server_time_utc": utc_now(), "phone_connected": live_sync.phone_count() > 0},
            }
        )
        while True:
            try:
                msg = await asyncio.wait_for(websocket.receive_text(), timeout=25.0)
                if msg == "ping":
                    await websocket.send_json({"event": "pong", "data": {"server_time_utc": utc_now()}})
            except asyncio.TimeoutError:
                await websocket.send_json({"event": "ping", "data": {"server_time_utc": utc_now()}})
    except WebSocketDisconnect:
        live_sync.disconnect(websocket)
    except Exception:
        live_sync.disconnect(websocket)
