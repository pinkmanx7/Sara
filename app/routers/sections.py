"""Custom personal sections and Male Character AI Voice TTS routes."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, Form, HTTPException, Request, Response, UploadFile

from app.db import utc_now
from app.models import (
    CustomSectionCreate,
    CustomSectionUpdate,
    SectionItemCreate,
    SectionItemUpdate,
    VoiceSpeakRequest,
)
from app.services.voice import (
    VOICE_PRESETS,
    list_available_voices,
    list_piper_models,
    synthesize_character_speech,
    transcribe_audio,
    transcribe_audio_with_meta,
)

router = APIRouter(prefix="/api", tags=["sections-and-voice"])


def _slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "section"


def _safe_int(value: Any, default: int) -> int:
    """Stored settings are strings; malformed values must not break voice endpoints."""
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _fetch_sections_with_items(db: Any) -> list[dict[str, Any]]:
    with db.connect() as conn:
        sections = conn.execute(
            "SELECT * FROM custom_sections ORDER BY sort_order ASC, id ASC"
        ).fetchall()
        items = conn.execute(
            "SELECT * FROM section_items ORDER BY is_done ASC, id DESC"
        ).fetchall()

    by_section: dict[int, list[dict[str, Any]]] = {}
    for item in items:
        by_section.setdefault(int(item["section_id"]), []).append(
            {
                "id": item["id"],
                "section_id": item["section_id"],
                "title": item["title"],
                "content": item["content"],
                "is_done": bool(item["is_done"]),
                "priority": item["priority"],
                "created_at": item["created_at"],
                "updated_at": item["updated_at"],
            }
        )

    return [
        {
            "id": s["id"],
            "name": s["name"],
            "slug": s["slug"],
            "icon": s["icon"],
            "color": s["color"],
            "section_type": s["section_type"],
            "description": s["description"],
            "items": by_section.get(int(s["id"]), []),
            "created_at": s["created_at"],
        }
        for s in sections
    ]


@router.get("/sections")
def list_sections(request: Request) -> list[dict[str, Any]]:
    return _fetch_sections_with_items(request.app.state.db)


@router.post("/sections", status_code=201)
def create_section(payload: CustomSectionCreate, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    now = utc_now()
    slug = _slugify(payload.name)
    with db.connect() as conn:
        if conn.execute("SELECT 1 FROM custom_sections WHERE slug = ?", (slug,)).fetchone():
            next_id = int(conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM custom_sections").fetchone()[0])
            slug = f"{slug}-{next_id}"
        cur = conn.execute(
            """
            INSERT INTO custom_sections (name, slug, icon, color, section_type, description, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.name.strip(),
                slug,
                payload.icon.strip() or "★",
                payload.color,
                payload.section_type,
                payload.description.strip(),
                now,
                now,
            ),
        )
        sid = cur.lastrowid
    db.log_activity("section.created", f"Created personal section '{payload.name.strip()}'")
    return next(s for s in _fetch_sections_with_items(db) if s["id"] == sid)


@router.patch("/sections/{section_id}")
def update_section(section_id: int, payload: CustomSectionUpdate, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    updates = payload.model_dump(exclude_none=True)
    if not updates:
        raise HTTPException(status_code=400, detail="No fields provided")
    updates["updated_at"] = utc_now()
    assignments = ", ".join(f"{k} = ?" for k in updates)
    with db.connect() as conn:
        cur = conn.execute(f"UPDATE custom_sections SET {assignments} WHERE id = ?", list(updates.values()) + [section_id])
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Section not found")
    return next(s for s in _fetch_sections_with_items(db) if s["id"] == section_id)


@router.delete("/sections/{section_id}")
def delete_section(section_id: int, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    with db.connect() as conn:
        cur = conn.execute("DELETE FROM custom_sections WHERE id = ?", (section_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Section not found")
    return {"deleted": True, "id": section_id}


@router.post("/sections/{section_id}/items", status_code=201)
def create_section_item(section_id: int, payload: SectionItemCreate, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    now = utc_now()
    with db.connect() as conn:
        if not conn.execute("SELECT 1 FROM custom_sections WHERE id = ?", (section_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Section not found")
        cur = conn.execute(
            """
            INSERT INTO section_items (section_id, title, content, is_done, priority, created_at, updated_at)
            VALUES (?, ?, ?, 0, ?, ?, ?)
            """,
            (section_id, payload.title.strip(), payload.content.strip(), payload.priority, now, now),
        )
        row = conn.execute("SELECT * FROM section_items WHERE id = ?", (cur.lastrowid,)).fetchone()
    return {
        "id": row["id"],
        "section_id": row["section_id"],
        "title": row["title"],
        "content": row["content"],
        "is_done": bool(row["is_done"]),
        "priority": row["priority"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


@router.patch("/sections/items/{item_id}")
def update_section_item(item_id: int, payload: SectionItemUpdate, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    raw = payload.model_dump(exclude_unset=True)
    if not raw:
        raise HTTPException(status_code=400, detail="No fields provided")
    updates: dict[str, Any] = {}
    for k, v in raw.items():
        if v is None:
            continue
        updates[k] = int(bool(v)) if k == "is_done" else v
    updates["updated_at"] = utc_now()
    assignments = ", ".join(f"{k} = ?" for k in updates)
    with db.connect() as conn:
        cur = conn.execute(f"UPDATE section_items SET {assignments} WHERE id = ?", list(updates.values()) + [item_id])
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Item not found")
        row = conn.execute("SELECT * FROM section_items WHERE id = ?", (item_id,)).fetchone()
    return {
        "id": row["id"],
        "section_id": row["section_id"],
        "title": row["title"],
        "content": row["content"],
        "is_done": bool(row["is_done"]),
        "priority": row["priority"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


@router.delete("/sections/items/{item_id}")
def delete_section_item(item_id: int, request: Request) -> dict[str, Any]:
    db = request.app.state.db
    with db.connect() as conn:
        cur = conn.execute("DELETE FROM section_items WHERE id = ?", (item_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Item not found")
    return {"deleted": True, "id": item_id}


@router.get("/voice/voices")
def get_voices(request: Request) -> dict[str, Any]:
    s = request.app.state.db.get_settings_map()
    piper_models = list_piper_models()
    default_engine = "piper" if piper_models else s.get("voice_engine", "sapi")
    default_voice = next((m["name"] for m in piper_models if "kristin" in m["name"].lower()), None) or (
        piper_models[0]["name"] if piper_models else s.get("voice_name", "Microsoft Zira Desktop")
    )
    return {
        "voices": list_available_voices(),
        "character_profile": {
            "label": "SARA AGENT — Bold High-Pitch Neural Voice",
            "voice_name": s.get("voice_name") or default_voice,
            "pitch": _safe_int(s.get("voice_pitch", "5"), 5),
            "rate": _safe_int(s.get("voice_rate", "2"), 2),
            "engine": s.get("voice_engine") or default_engine,
            "auto_speak": s.get("voice_auto_speak", "true") == "true",
        },
    }


@router.post("/voice/speak")
def speak_text(payload: VoiceSpeakRequest, request: Request) -> Response:
    s = request.app.state.db.get_settings_map()
    piper_models = list_piper_models()
    engine = s.get("voice_engine") or ("piper" if piper_models else "sapi")
    fallback_voice = next((m["name"] for m in piper_models if "kristin" in m["name"].lower()), None) or (
        piper_models[0]["name"] if piper_models else "Microsoft Zira Desktop"
    )
    voice_name = payload.voice_name or s.get("voice_name") or fallback_voice
    pitch = payload.pitch if payload.pitch is not None else _safe_int(s.get("voice_pitch", "5"), 5)
    rate = payload.rate if payload.rate is not None else _safe_int(s.get("voice_rate", "2"), 2)
    try:
        wav_bytes = synthesize_character_speech(
            text=payload.text,
            voice_name=voice_name,
            pitch=pitch,
            rate=rate,
            engine=engine,
        )
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"TTS synthesis failed: {exc}") from exc
    return Response(content=wav_bytes, media_type="audio/wav")


@router.post("/voice/transcribe")
def transcribe_voice(audio: UploadFile = File(...)) -> dict[str, str]:
    raw = audio.file.read()
    suffix = Path(audio.filename or "recording.webm").suffix or ".webm"
    try:
        text = transcribe_audio(raw, suffix=suffix)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Transcription failed: {exc}") from exc
    return {"text": text}


@router.post("/voice/interact")
def interact_voice(
    request: Request,
    audio: UploadFile | None = File(default=None),
    text: str | None = Form(default=None),
    conversation_id: int | None = Form(default=None),
    speak: bool = Form(default=True),
) -> dict[str, Any]:
    """Single-roundtrip interactive voice pipeline: STT -> AI Agent -> Bold High-Pitch TTS WAV."""
    import base64
    import time

    t0 = time.monotonic()
    transcript = (text or "").strip()
    if not transcript and audio is not None:
        raw = audio.file.read()
        suffix = Path(audio.filename or "recording.webm").suffix or ".webm"
        transcript = transcribe_audio(raw, suffix=suffix).strip()

    if not transcript:
        return {"transcript": "", "reply": "", "audio_wav_b64": "", "latency_ms": int((time.monotonic() - t0) * 1000)}

    res = request.app.state.agent.handle_chat(
        user_message=transcript,
        conversation_id=conversation_id,
        voice_fast_path=True,
    )
    reply = (res.get("reply") or "").strip()

    audio_b64 = ""
    if speak and reply:
        s = request.app.state.db.get_settings_map()
        piper_models = list_piper_models()
        engine = s.get("voice_engine") or ("piper" if piper_models else "sapi")
        fallback_voice = next((m["name"] for m in piper_models if "kristin" in m["name"].lower()), None) or (
            piper_models[0]["name"] if piper_models else "Microsoft Zira Desktop"
        )
        voice_name = s.get("voice_name") or fallback_voice
        pitch = _safe_int(s.get("voice_pitch", "5"), 5)
        rate = _safe_int(s.get("voice_rate", "2"), 2)
        try:
            wav_bytes = synthesize_character_speech(
                text=reply,
                voice_name=voice_name,
                pitch=pitch,
                rate=rate,
                engine=engine,
            )
            if wav_bytes:
                audio_b64 = base64.b64encode(wav_bytes).decode("ascii")
        except Exception:
            audio_b64 = ""

    return {
        "transcript": transcript,
        "reply": reply,
        "conversation_id": res.get("conversation_id"),
        "model_used": res.get("model_used", ""),
        "tool_events": res.get("tool_events", []),
        "audio_wav_b64": audio_b64,
        "latency_ms": int((time.monotonic() - t0) * 1000),
    }


@router.get("/voice/wake-status")
def wake_status(request: Request) -> dict[str, Any]:
    wl = getattr(request.app.state, "wake_listener", None)
    return wl.status() if wl is not None else {"running": False, "wake_word": "SARA"}


@router.post("/voice/wake-toggle")
def wake_toggle(payload: dict[str, bool], request: Request) -> dict[str, Any]:
    wl = getattr(request.app.state, "wake_listener", None)
    if wl is None:
        raise HTTPException(status_code=503, detail="Wake listener not initialized")
    enabled = bool(payload.get("enabled", True))
    request.app.state.db.set_setting("wake_word_enabled", "true" if enabled else "false")
    if enabled:
        wl.start()
    else:
        wl.stop()
    return wl.status()


@router.post("/voice/wake-calibrate")
def wake_calibrate(request: Request) -> dict[str, Any]:
    wl = getattr(request.app.state, "wake_listener", None)
    if wl is None:
        raise HTTPException(status_code=503, detail="Wake listener not initialized")
    return wl.calibrate_once(seconds=2.5)


@router.post("/voice/open-app")
def voice_open_app() -> dict[str, Any]:
    from app.services.wake_word import open_sara_app
    from app.config import settings as cfg

    return open_sara_app(f"http://127.0.0.1:{cfg.port}", fullscreen=True)


@router.get("/voice/wake-words")
def get_wake_words(request: Request) -> dict[str, Any]:
    from app.services.wake_word import DEFAULT_WAKE_WORDS, sanitize_wake_words

    wl = getattr(request.app.state, "wake_listener", None)
    words = wl.get_custom_words() if wl else sanitize_wake_words(DEFAULT_WAKE_WORDS)
    return {"wake_words": words, "strict_app_open_only": ["Hey SARA", "SARA"]}


@router.post("/voice/wake-words")
def set_wake_words(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    from app.services.wake_word import sanitize_wake_words

    raw = payload.get("wake_words")
    sanitized = sanitize_wake_words(raw)
    clean = ", ".join(sanitized)
    request.app.state.db.set_setting("wake_word_list", clean)
    wl = getattr(request.app.state, "wake_listener", None)
    return {
        "wake_words": wl.get_custom_words() if wl else sanitized,
        "strict_app_open_only": ["Hey SARA", "SARA"],
    }


@router.post("/voice/interrupt")
def interrupt_speaking(request: Request) -> dict[str, Any]:
    """Capability #4: Immediately interrupt SARA TTS & release wake suppression when user talks."""
    from app.services.voice import clear_tts_wake_suppression

    clear_tts_wake_suppression()
    request.app.state.db.log_activity("voice.interrupted", "User interrupted SARA speech playback (barge-in)")
    return {"interrupted": True}


@router.post("/voice/preset")
def apply_voice_preset(payload: dict[str, str], request: Request) -> dict[str, Any]:
    key = (payload.get("preset") or "bold_high").strip()
    preset = VOICE_PRESETS.get(key)
    if not preset:
        raise HTTPException(status_code=400, detail=f"Unknown preset '{key}'. Valid: {', '.join(VOICE_PRESETS)}")
    db = request.app.state.db
    db.set_setting("voice_engine", str(preset["engine"]))
    db.set_setting("voice_name", str(preset["voice_name"]))
    db.set_setting("voice_pitch", str(preset["pitch"]))
    db.set_setting("voice_rate", str(preset["rate"]))
    db.set_setting("voice_auto_speak", "true")
    return {"preset": key, **preset}


@router.post("/voice/alexa-turn")
def alexa_unified_turn(
    request: Request,
    audio: UploadFile | None = File(default=None),
    text: str | None = Form(default=None),
    language: str | None = Form(default="auto"),
    conversation_id: int | None = Form(default=None),
    speak: bool = Form(default=True),
) -> dict[str, Any]:
    """Phase 8 complete Alexa-like turn: multilingual STT -> wake-word parse -> Multi-Agent + Memory + Windows -> Voice WAV."""
    import base64
    import time
    from app.services.wake_word import match_wake_phrase

    t0 = time.monotonic()
    detected_lang = (language or "en").strip() or "en"
    transcript = (text or "").strip()
    if not transcript and audio is not None:
        raw = audio.file.read()
        suffix = Path(audio.filename or "recording.webm").suffix or ".webm"
        meta = transcribe_audio_with_meta(raw, suffix=suffix, language=language)
        transcript = meta["text"]
        detected_lang = meta["language"]

    if not transcript:
        return {
            "transcript": "",
            "detected_language": detected_lang,
            "reply": "",
            "audio_wav_b64": "",
            "follow_up_listen": False,
            "latency_ms": int((time.monotonic() - t0) * 1000),
        }

    wl = getattr(request.app.state, "wake_listener", None)
    matched, trailing = match_wake_phrase(transcript, wl.get_custom_words() if wl else None)
    command_text = trailing if (matched and trailing) else transcript
    cmd_low = command_text.lower().strip(" .!?")

    ui_action = ""
    if cmd_low in ("open projects", "show projects", "go to projects"):
        ui_action = "view:projects"
        res = {"reply": "Opened Projects and Tasks, Boss.", "conversation_id": conversation_id, "model_used": "sara-voice-ui", "tool_events": []}
    elif cmd_low in ("open settings", "voice settings", "go to settings"):
        ui_action = "view:system"
        res = {"reply": "Opened Settings, Boss.", "conversation_id": conversation_id, "model_used": "sara-voice-ui", "tool_events": []}
    elif cmd_low in ("open sessions", "show sessions", "show history"):
        ui_action = "view:sessions"
        res = {"reply": "Opened Sessions history, Boss.", "conversation_id": conversation_id, "model_used": "sara-voice-ui", "tool_events": []}
    elif cmd_low in ("new chat", "new session", "start new chat"):
        ui_action = "new_chat"
        res = {"reply": "Started a fresh chat session, Boss.", "conversation_id": None, "model_used": "sara-voice-ui", "tool_events": []}
    elif cmd_low in ("fullscreen", "full screen", "toggle fullscreen", "exit fullscreen"):
        ui_action = "fullscreen"
        res = {"reply": "Toggled full screen mode, Boss.", "conversation_id": conversation_id, "model_used": "sara-voice-ui", "tool_events": []}
    elif cmd_low in ("open phone screen", "show phone screen"):
        ui_action = "phone_screen"
        res = {"reply": "Opened the Phone Screen Guild window, Boss.", "conversation_id": conversation_id, "model_used": "sara-voice-ui", "tool_events": []}
    else:
        res = request.app.state.agent.handle_chat(
            user_message=command_text,
            conversation_id=conversation_id,
            voice_fast_path=True,
        )
    reply = (res.get("reply") or "").strip()
    audio_b64 = ""
    if speak and reply:
        s = request.app.state.db.get_settings_map()
        piper_models = list_piper_models()
        engine = s.get("voice_engine") or ("piper" if piper_models else "sapi")
        fallback_voice = next((m["name"] for m in piper_models if "kristin" in m["name"].lower()), None) or (
            piper_models[0]["name"] if piper_models else "Microsoft Zira Desktop"
        )
        voice_name = s.get("voice_name") or fallback_voice
        pitch = _safe_int(s.get("voice_pitch", "5"), 5)
        rate = _safe_int(s.get("voice_rate", "2"), 2)
        try:
            wav_bytes = synthesize_character_speech(reply, voice_name=voice_name, pitch=pitch, rate=rate, engine=engine)
            if wav_bytes:
                audio_b64 = base64.b64encode(wav_bytes).decode("ascii")
        except Exception:
            audio_b64 = ""

    return {
        "transcript": transcript,
        "command_executed": command_text,
        "wake_word_matched": matched,
        "ui_action": ui_action,
        "detected_language": detected_lang,
        "reply": reply,
        "conversation_id": res.get("conversation_id"),
        "model_used": res.get("model_used", ""),
        "tool_events": res.get("tool_events", []),
        "audio_wav_b64": audio_b64,
        "follow_up_listen": True,
        "latency_ms": int((time.monotonic() - t0) * 1000),
    }
