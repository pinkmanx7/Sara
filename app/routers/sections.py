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
    from app.services.voice import infer_engine_for_voice

    s = request.app.state.db.get_settings_map()
    piper_models = list_piper_models()
    db_engine = s.get("voice_engine") or ("piper" if piper_models else "sapi")
    fallback_voice = next((m["name"] for m in piper_models if "kristin" in m["name"].lower()), None) or (
        piper_models[0]["name"] if piper_models else "Microsoft Zira Desktop"
    )
    voice_name = payload.voice_name or s.get("voice_name") or fallback_voice
    engine = infer_engine_for_voice(voice_name, requested_engine=payload.engine or db_engine)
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
    from app.services.voice import mark_tts_active

    mark_tts_active(8.0)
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
    from app.services.voice import mark_tts_active

    mark_tts_active(10.0)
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

    return open_sara_app(f"http://127.0.0.1:{cfg.port}", fullscreen=False)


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


@router.post("/voice/mic-busy")
def set_voice_mic_busy(payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Pause background wake-word CPU loop cleanly while the browser mic captures a command."""
    from app.services.voice import clear_tts_wake_suppression, mark_tts_active

    active = bool((payload or {}).get("active", True))
    if active:
        mark_tts_active(15.0)
    else:
        clear_tts_wake_suppression()
    return {"ok": True, "mic_busy": active}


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


@router.get("/voice/catalog")
def voice_model_catalog(request: Request) -> dict[str, Any]:
    from app.services.voice import get_voice_catalog

    return get_voice_catalog(request.app.state.db)


@router.post("/voice/switch")
def switch_voice_model(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    from app.services.voice import infer_engine_for_voice

    voice_name = str(payload.get("voice_name") or "").strip()
    if not voice_name:
        raise HTTPException(status_code=400, detail="voice_name is required")
    engine = infer_engine_for_voice(voice_name, requested_engine=str(payload.get("engine") or ""))
    db = request.app.state.db
    db.set_setting("voice_engine", engine)
    db.set_setting("voice_name", voice_name)
    if payload.get("pitch") is not None:
        db.set_setting("voice_pitch", str(_safe_int(payload.get("pitch"), 2)))
    if payload.get("rate") is not None:
        db.set_setting("voice_rate", str(_safe_int(payload.get("rate"), 1)))
    db.set_setting("voice_auto_speak", "true")
    s = db.get_settings_map()
    db.log_activity("voice.switch", f"Switched voice model to {engine}:{voice_name}")
    return {
        "ok": True,
        "engine": engine,
        "voice_name": voice_name,
        "pitch": _safe_int(s.get("voice_pitch", "2"), 2),
        "rate": _safe_int(s.get("voice_rate", "1"), 1),
    }


@router.post("/voice/install")
def install_voice_pack(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    from app.services.voice import PIPER_DOWNLOAD_CATALOG, get_voice_catalog, install_voice_model

    if bool(payload.get("install_all")):
        results = []
        for entry in PIPER_DOWNLOAD_CATALOG:
            if entry.get("repo_path"):
                results.append(install_voice_model(entry["id"]))
        return {"ok": True, "installed": results, "catalog": get_voice_catalog(request.app.state.db)}

    model_id = str(payload.get("model_id") or "").strip()
    if not model_id:
        raise HTTPException(status_code=400, detail="model_id or install_all=true is required")
    try:
        res = install_voice_model(model_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {**res, "catalog": get_voice_catalog(request.app.state.db)}


@router.post("/voice/test-all")
def run_test_all_voices(payload: dict[str, Any] | None = None, request: Request = None) -> dict[str, Any]:
    from app.services.voice import test_all_voice_models

    body = payload or {}
    rep = test_all_voice_models(
        include_all_kokoro=bool(body.get("include_all_kokoro", True)),
        verify_stt_roundtrip=bool(body.get("verify_stt_roundtrip", True)),
    )
    if request is not None:
        request.app.state.db.log_activity(
            "voice.test_all",
            f"Tested all voice models: {rep['passed_voices']}/{rep['total_voices']} passed ({rep['pass_rate']}%)",
        )
    return rep


@router.post("/voice/train-suite")
def run_train_voice_suite(request: Request) -> dict[str, Any]:
    from app.services.voice import train_voice_suite

    return train_voice_suite(request.app.state.db)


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
    from app.services.voice import mark_tts_active
    from app.services.wake_word import match_wake_phrase

    mark_tts_active(10.0)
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
    elif cmd_low in ("voice", "voice mode", "start voice", "open voice", "voice listening", "voice listen"):
        ui_action = "voice:listen"
        res = {"reply": "Voice listening active, Boss. Go ahead.", "conversation_id": conversation_id, "model_used": "sara-voice-trainer", "tool_events": []}
    elif cmd_low in ("stop voice", "voice stop", "pause voice"):
        ui_action = "voice:stop"
        res = {"reply": "Voice listening paused, Boss.", "conversation_id": conversation_id, "model_used": "sara-voice-trainer", "tool_events": []}
    elif cmd_low in ("open phone screen", "show phone screen"):
        ui_action = "phone_screen"
        res = {"reply": "Opened the Phone Screen Guild window, Boss.", "conversation_id": conversation_id, "model_used": "sara-voice-ui", "tool_events": []}
    else:
        from app.services.voice_command_trainer import analyze_voice_command

        trained_hit = analyze_voice_command(request.app.state.db, command_text)
        if trained_hit.get("matched"):
            ui_action = str(trained_hit.get("ui_action") or "")
            res = {
                "reply": str(trained_hit.get("reply") or "Done, Boss."),
                "conversation_id": conversation_id,
                "model_used": f"sara-voice-trained ({trained_hit.get('latency_ms', 1)}ms)",
                "tool_events": [],
            }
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


@router.get("/pro/telemetry")
def get_pro_telemetry(request: Request) -> dict[str, Any]:
    """Unified telemetry for Mini-Dock Pill, System Monitor (RTX 4050 GPU), FX Ticker, and Daemon."""
    from app.services.live_sync import live_sync
    from app.services.system_monitor import collect_hardware_telemetry

    db = request.app.state.db
    hw = collect_hardware_telemetry(str(db.db_path.anchor or "/"))
    settings_map = db.get_settings_map()
    try:
        fx_call = request.app.state.tool_executor.invoke(
            "convert_currency", {"amount": 1.0, "from_currency": "USD", "to_currency": "INR"}
        )
        usd_inr = float((fx_call.get("output") or {}).get("rate") or 84.50)
    except Exception:
        usd_inr = 84.50

    with db.connect() as conn:
        open_tasks = conn.execute(
            "SELECT id, title, priority, status FROM tasks WHERE status != 'done' ORDER BY id DESC LIMIT 5"
        ).fetchall()
        pending_rems = conn.execute(
            "SELECT id, title, remind_at, status FROM reminders WHERE status = 'pending' ORDER BY remind_at ASC LIMIT 5"
        ).fetchall()
        jobs = conn.execute(
            "SELECT id, name, run_at, interval_mins, status FROM scheduled_jobs ORDER BY id DESC LIMIT 6"
        ).fetchall()
        inbox_unread = conn.execute("SELECT COUNT(*) AS c FROM phone_messages").fetchone()["c"]
        pending_approvals = conn.execute("SELECT COUNT(*) AS c FROM action_proposals WHERE status = 'pending'").fetchone()["c"]

    wl = getattr(request.app.state, "wake_listener", None)
    return {
        "cpu_percent": hw["cpu"]["percent"],
        "cpu": hw["cpu"],
        "gpu": hw["gpu"],
        "ram_percent": hw["ram"]["percent"],
        "ram_used_gb": hw["ram"]["used_gb"],
        "ram_total_gb": hw["ram"]["total_gb"],
        "storage": hw["storage"],
        "network": hw["network"],
        "active_model": settings_map.get("ollama_model", "qwen2.5:7b"),
        "cloud_model": settings_map.get("cloud_model", "") or "Ollama Local Primary",
        "permission_level2_mode": settings_map.get("permission_level2_mode", "auto"),
        "wake_running": bool(wl.status().get("running")) if wl else False,
        "phone_connected": live_sync.phone_count() > 0,
        "fx_usd_inr": round(usd_inr, 2),
        "inbox_count": int(inbox_unread or 0),
        "pending_approvals": int(pending_approvals or 0),
        "open_tasks": [dict(r) for r in open_tasks],
        "pending_reminders": [dict(r) for r in pending_rems],
        "daemon_jobs": [dict(r) for r in jobs],
    }


@router.get("/system/telemetry")
def get_system_telemetry_snapshot(request: Request) -> dict[str, Any]:
    """Screen 04 real-time Windows hardware telemetry (CPU, RTX 4050 GPU, RAM, Disk, Network)."""
    from app.llm import OllamaClient
    from app.services.system_monitor import collect_hardware_telemetry

    db = request.app.state.db
    s = db.get_settings_map()
    hw = collect_hardware_telemetry(str(db.db_path.anchor or "/"))
    ollama_status = OllamaClient(s.get("ollama_base_url", "http://localhost:11434")).status()
    return {
        **hw,
        "ai_engine": {
            "active_model": s.get("ollama_model", "qwen2.5:7b"),
            "embed_model": s.get("ollama_embed_model", "nomic-embed-text"),
            "ollama_connected": bool(ollama_status.get("connected")),
            "models_count": len(ollama_status.get("models") or []),
            "voice_engine": s.get("voice_engine", "piper"),
            "voice_language": s.get("voice_language", "auto"),
        },
    }


@router.post("/pro/screen-vision/capture")
def capture_screen_vision(request: Request) -> dict[str, Any]:
    """Capture a desktop screenshot and pair it with workspace code & git telemetry."""
    import time
    from app.services.windows_auto import run_windows_automation

    shot = run_windows_automation(action="screenshot")
    findings: list[dict[str, str]] = []
    if shot.get("path"):
        latest_marker = request.app.state.db.get_settings_map()
        request.app.state.db.set_setting("last_screen_vision_path", str(shot["path"]))

    try:
        git_st = (request.app.state.tool_executor.invoke("git_workspace_status", {}).get("output") or {})
        findings.append(
            {
                "kind": "git",
                "label": f"Branch: {git_st.get('branch', 'main')}",
                "detail": f"{len(git_st.get('changed_files', []))} modified files",
            }
        )
    except Exception:
        pass

    with request.app.state.db.connect() as conn:
        proj = conn.execute("SELECT id, name, repo_path FROM projects ORDER BY id ASC LIMIT 1").fetchone()
    if proj:
        try:
            scan = (request.app.state.tool_executor.invoke("scan_project_workspace", {"project_id": int(proj["id"])}).get("output") or {})
            findings.append(
                {
                    "kind": "scan",
                    "label": f"Project: {proj['name']}",
                    "detail": f"{len(scan.get('files', []))} files · {len(scan.get('todos', []))} TODO markers",
                }
            )
        except Exception:
            pass

    request.app.state.db.log_activity("pro.screen_vision", "Captured Screen-Vision frame + workspace diagnostics")
    return {
        "ok": bool(shot.get("ok", True)),
        "screenshot_url": f"/api/pro/screen-vision/latest.png?t={int(time.time() * 1000)}",
        "path": shot.get("path", ""),
        "findings": findings,
    }


@router.get("/pro/screen-vision/latest.png")
def get_latest_screen_vision(request: Request):
    """Serve the most recently captured screenshot safely inside data/screenshots."""
    from fastapi.responses import FileResponse
    from app.config import settings

    screenshots_dir = (Path(settings.workspace_root) / "data" / "screenshots").resolve()
    saved = request.app.state.db.get_settings_map().get("last_screen_vision_path", "")
    candidate = Path(saved).resolve() if saved else None
    if candidate is None or not str(candidate).startswith(str(screenshots_dir)) or not candidate.exists():
        files = sorted(screenshots_dir.glob("*.png"), key=lambda p: p.stat().st_mtime, reverse=True) if screenshots_dir.exists() else []
        if not files:
            raise HTTPException(status_code=404, detail="No screen capture yet")
        candidate = files[0]
    return FileResponse(path=str(candidate), media_type="image/png")


@router.post("/pro/screen-vision/autofix")
def run_screen_vision_autofix(request: Request) -> dict[str, Any]:
    """Run Code Agent workspace diagnostics & verification summary."""
    return request.app.state.agents_hub.dispatch(
        "code_agent",
        "Inspect git workspace status and summarize any open TODOs or pending approvals cleanly.",
    )


@router.get("/pro/memory-graph")
def get_pro_memory_graph(request: Request, q: str = "") -> dict[str, Any]:
    """Build semantic Memory + Project + Schedule constellation graph for Concept 3 UI."""
    db = request.app.state.db
    query = q.strip().lower()
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    with db.connect() as conn:
        projects = conn.execute("SELECT id, name, priority, status FROM projects ORDER BY id DESC LIMIT 6").fetchall()
        memories = conn.execute("SELECT id, kind, content FROM memories ORDER BY id DESC LIMIT 10").fetchall()
        reminders = conn.execute(
            "SELECT id, title, remind_at FROM reminders WHERE status = 'pending' ORDER BY remind_at ASC LIMIT 4"
        ).fetchall()

    for p in projects:
        label = str(p["name"])
        if query and query not in label.lower():
            continue
        nodes.append({"id": f"proj_{p['id']}", "label": label[:26], "kind": "project", "meta": p["priority"]})

    for m in memories:
        text = str(m["content"] or "")
        if query and query not in text.lower():
            continue
        short = " ".join(text.split()[:4])
        nodes.append({"id": f"mem_{m['id']}", "label": short[:26], "kind": "memory", "meta": m["kind"], "full": text})

    for r in reminders:
        title = str(r["title"] or "")
        if query and query not in title.lower():
            continue
        nodes.append(
            {
                "id": f"rem_{r['id']}",
                "label": title[:24],
                "kind": "schedule",
                "meta": str(r["remind_at"])[11:16],
            }
        )

    # Fallback core cluster nodes if DB is brand new
    if not nodes:
        nodes = [
            {"id": "core_sara", "label": "SARA // MK-V", "kind": "project", "meta": "active"},
            {"id": "core_voice", "label": "Voice Pipeline", "kind": "memory", "meta": "kokoro"},
            {"id": "core_apk", "label": "Android Guild", "kind": "memory", "meta": "wss"},
            {"id": "core_shield", "label": "L1/L2/L3 Firewall", "kind": "schedule", "meta": "armed"},
        ]

    # Build semantic links between adjacent and keyword-overlapping nodes
    for i in range(len(nodes)):
        tokens_i = {w.lower() for w in nodes[i]["label"].split() if len(w) > 2}
        for j in range(i + 1, min(i + 4, len(nodes))):
            tokens_j = {w.lower() for w in nodes[j]["label"].split() if len(w) > 2}
            overlap = len(tokens_i & tokens_j)
            score = round(min(0.97, 0.78 + overlap * 0.08 + (0.06 if nodes[i]["kind"] != nodes[j]["kind"] else 0.0)), 2)
            edges.append({"source": nodes[i]["id"], "target": nodes[j]["id"], "weight": score})

    return {"nodes": nodes[:14], "edges": edges[:24], "total_nodes": len(nodes)}


@router.post("/pro/harness/run")
def run_pro_harness_endpoint(payload: dict[str, Any] | None = None, request: Request = None) -> dict[str, Any]:
    """Run the SARA Agent & Model evaluation harness across replying, generation, context, and safety."""
    import tempfile
    from app.db import Database
    from app.llm import JarvisAgent
    from app.services.boss_brain import BossBrainService
    from app.services.harness import format_harness_markdown, run_sara_harness
    from app.services.memory import MemoryService
    from app.tools import ToolExecutor

    body = payload or {}
    include_live = bool(body.get("include_live_llm", False))
    models = body.get("models")

    # Validate live configured workspace & projects read-only, while running chat/memory mutations in isolated temp DB
    live_db = request.app.state.db
    with tempfile.TemporaryDirectory() as td:
        td_path = Path(td)
        tmp_db = Database(td_path / "harness.db")
        tmp_db.seed_defaults(live_db.get_settings_map())
        with live_db.connect() as lconn, tmp_db.connect() as tconn:
            for proj in lconn.execute("SELECT name, slug, description, repo_path, goals, status, priority FROM projects").fetchall():
                tconn.execute(
                    "INSERT INTO projects (name, slug, description, repo_path, goals, status, priority, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, datetime('now'), datetime('now'))",
                    (proj["name"], proj["slug"], proj["description"], proj["repo_path"], proj["goals"], proj["status"], proj["priority"]),
                )
        boss = BossBrainService(td_path / "harness_boss.db", main_db=tmp_db)
        mem = MemoryService(tmp_db)
        tools = ToolExecutor(tmp_db, mem, boss_brain=boss)
        agent = JarvisAgent(tmp_db, mem, tools, boss_brain=boss)
        report = run_sara_harness(tmp_db, mem, agent, tools, include_live_llm=include_live, models=models)
    live_db.log_activity("harness.run", f"Pro Harness check: {report['passed']}/{report['total']} passed ({report['pass_rate']}%)")
    report["markdown"] = format_harness_markdown(report)
    return report


@router.get("/pro/harness/latest")
def get_latest_pro_harness() -> dict[str, Any]:
    """Return the latest SARA evaluation harness report if one has run."""
    from app.services.harness import format_harness_markdown, get_latest_harness_report

    rep = get_latest_harness_report()
    if rep is None:
        return {"has_report": False}
    return {"has_report": True, "report": rep, "markdown": format_harness_markdown(rep)}


@router.get("/pro/clipboard")
def read_pro_clipboard() -> dict[str, Any]:
    """Safely read Windows clipboard text for 1-click Chatspace context attach."""
    from app.services.windows_auto import run_windows_automation

    return run_windows_automation(action="clipboard_get")


@router.post("/pro/undo")
def undo_pro_action(payload: dict[str, str], request: Request) -> dict[str, Any]:
    """Safely roll back a reversible Level-2 action (created file, task, or reminder)."""
    from app.config import settings

    kind = str(payload.get("kind") or "").strip()
    target = str(payload.get("target") or "").strip()
    if not kind or not target:
        raise HTTPException(status_code=400, detail="kind and target are required")

    db = request.app.state.db
    if kind == "delete_task":
        with db.connect() as conn:
            cur = conn.execute("DELETE FROM tasks WHERE id = ?", (int(target),))
            if cur.rowcount == 0:
                raise HTTPException(status_code=404, detail="Task not found")
        db.log_activity("pro.undo", f"Undid created task #{target}")
        return {"ok": True, "undone": kind, "target": target}

    if kind == "delete_reminder":
        with db.connect() as conn:
            cur = conn.execute("DELETE FROM reminders WHERE id = ?", (int(target),))
            if cur.rowcount == 0:
                raise HTTPException(status_code=404, detail="Reminder not found")
        db.log_activity("pro.undo", f"Undid created reminder #{target}")
        return {"ok": True, "undone": kind, "target": target}

    if kind == "delete_file":
        ws_root = Path(db.get_settings_map().get("workspace_root") or settings.workspace_root).resolve()
        fp = Path(target)
        resolved = fp.resolve() if fp.is_absolute() else (ws_root / fp).resolve()
        if not str(resolved).startswith(str(ws_root)) or not resolved.exists() or not resolved.is_file():
            raise HTTPException(status_code=400, detail="File outside workspace or already removed")
        resolved.unlink()
        db.log_activity("pro.undo", f"Undid created file {resolved.name}")
        return {"ok": True, "undone": kind, "target": str(resolved)}

    raise HTTPException(status_code=400, detail=f"Unsupported undo kind: {kind}")


@router.get("/plane/status")
def plane_status(request: Request) -> dict[str, Any]:
    from app.services.plane_bridge import get_plane_status

    return get_plane_status(request.app.state.db)


@router.post("/plane/config")
def save_plane_config(payload: dict[str, str], request: Request) -> dict[str, Any]:
    from app.services.plane_bridge import get_plane_status

    db = request.app.state.db
    for field in ("plane_base_url", "plane_workspace_slug", "plane_project_id", "plane_api_key"):
        if field in payload and payload[field] is not None:
            db.set_setting(field, str(payload[field]).strip())
    db.log_activity("plane.config", "Updated Plane Web App connection configuration")
    return get_plane_status(db)


@router.get("/plane/works")
def plane_list_works(request: Request, category: str | None = None, state: str | None = None) -> list[dict[str, Any]]:
    from app.services.plane_bridge import list_work_items

    return list_work_items(request.app.state.db, category=category, state=state)


@router.post("/plane/works", status_code=201)
def plane_create_work(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    from app.services.plane_bridge import create_work_item

    title = str(payload.get("title") or "").strip()
    if not title:
        raise HTTPException(status_code=400, detail="title is required")
    return create_work_item(
        request.app.state.db,
        title=title,
        description=str(payload.get("description") or ""),
        category=str(payload.get("category") or ""),
        state=str(payload.get("state") or "todo"),
        priority=str(payload.get("priority") or ""),
        push_remote=bool(payload.get("push_remote", True)),
    )


@router.patch("/plane/works/{item_id}")
def plane_update_work(item_id: int, payload: dict[str, Any], request: Request) -> dict[str, Any]:
    from app.services.plane_bridge import update_work_item

    try:
        return update_work_item(
            request.app.state.db,
            item_id=item_id,
            state=payload.get("state"),
            category=payload.get("category"),
            priority=payload.get("priority"),
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@router.post("/plane/categorize")
def plane_auto_categorize(request: Request) -> dict[str, Any]:
    from app.services.plane_bridge import auto_categorize_all

    return auto_categorize_all(request.app.state.db)


@router.post("/plane/sync")
def plane_sync_remote(request: Request) -> dict[str, Any]:
    from app.services.plane_bridge import sync_with_plane_api

    return sync_with_plane_api(request.app.state.db)


@router.get("/github/repos")
def get_github_studio_repos(request: Request) -> dict[str, Any]:
    """Developer & Research Studio GitHub + Local Git Explorer."""
    import os
    from app.net import get_client

    db = request.app.state.db
    git_info = (request.app.state.tool_executor.invoke("git_workspace_status", {}).get("output") or {})
    repos: list[dict[str, Any]] = []
    with db.connect() as conn:
        for proj in conn.execute("SELECT id, name, repo_path, priority, status FROM projects ORDER BY id ASC LIMIT 8").fetchall():
            repos.append(
                {
                    "name": str(proj["name"]),
                    "source": "local_workspace",
                    "branch": str(git_info.get("branch") or "main"),
                    "path": str(proj["repo_path"] or ""),
                    "changed_files": len(git_info.get("changed_files") or []) if proj["name"] == "SARA AGENT Core" else 0,
                    "status": str(proj["status"]),
                }
            )

    gh_token = db.get_settings_map().get("github_token", "").strip() or os.getenv("GITHUB_TOKEN", "").strip()
    remote_repos: list[dict[str, Any]] = []
    if gh_token:
        try:
            r = get_client().get(
                "https://api.github.com/user/repos?sort=updated&per_page=8",
                headers={"Authorization": f"Bearer {gh_token}", "Accept": "application/vnd.github+json"},
                timeout=6.0,
            )
            if r.status_code == 200:
                for item in r.json():
                    remote_repos.append(
                        {
                            "name": item.get("full_name", ""),
                            "source": "github_api",
                            "branch": item.get("default_branch", "main"),
                            "url": item.get("html_url", ""),
                            "open_issues": item.get("open_issues_count", 0),
                            "private": bool(item.get("private")),
                        }
                    )
        except Exception:
            pass
    return {"local_git": git_info, "repos": remote_repos + repos, "github_authenticated": bool(gh_token)}


@router.post("/github/research-report")
def generate_studio_research_report(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    """Run web research + code context synthesis and store optional note in Memory Vault."""
    topic = str(payload.get("topic") or "").strip()
    if not topic:
        raise HTTPException(status_code=400, detail="topic is required")
    res = request.app.state.agents_hub.dispatch(
        "web_agent",
        f"Research and produce a structured engineering summary with sources for: {topic}",
    )
    report_text = str(res.get("output") or "")
    if payload.get("save_memory") and report_text:
        request.app.state.memory_service.add_memory(content=f"[Research: {topic}] {report_text[:600]}", kind="note", tags=["research"])
    return {"topic": topic, "report": report_text, "agent": res.get("agent")}


@router.get("/system/storage")
def get_system_storage(request: Request, budget_gb: float = 10.0) -> dict[str, Any]:
    from app.services.backup_storage import measure_storage_footprint

    return measure_storage_footprint(request.app.state.db, budget_gb=budget_gb)


@router.post("/system/storage/prune")
def post_system_storage_prune(payload: dict[str, Any] | None = None, request: Request = None) -> dict[str, Any]:
    from app.services.backup_storage import prune_storage

    body = payload or {}
    return prune_storage(
        request.app.state.db,
        keep_backups=int(body.get("keep_backups", 7)),
        max_screenshot_days=int(body.get("max_screenshot_days", 7)),
        remove_unsloth_cache=bool(body.get("remove_unsloth_cache", False)),
    )


@router.get("/system/backups")
def get_system_backups(request: Request) -> dict[str, Any]:
    from app.services.backup_storage import list_backups

    return {"backups": list_backups(request.app.state.db)}


@router.post("/system/backup")
def create_system_backup(payload: dict[str, Any] | None = None, request: Request = None) -> dict[str, Any]:
    from app.services.backup_storage import create_safe_backup

    body = payload or {}
    return create_safe_backup(
        request.app.state.db,
        keep_latest=int(body.get("keep_latest", 7)),
        reason=str(body.get("reason") or "manual"),
    )


@router.post("/system/backup/restore")
def restore_system_backup(payload: dict[str, str], request: Request) -> dict[str, Any]:
    from app.services.backup_storage import restore_backup

    fname = str((payload or {}).get("filename") or "").strip()
    if not fname:
        raise HTTPException(status_code=400, detail="filename is required")
    try:
        return restore_backup(request.app.state.db, fname)
    except (ValueError, FileNotFoundError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/system/backup/encrypted")
def create_encrypted_system_backup(payload: dict[str, Any] | None = None, request: Request = None) -> dict[str, Any]:
    from app.services.backup_storage import create_encrypted_backup

    body = payload or {}
    return create_encrypted_backup(
        request.app.state.db,
        passphrase=body.get("passphrase"),
        keep_latest=int(body.get("keep_latest", 7)),
        reason=str(body.get("reason") or "encrypted_vault"),
    )


@router.post("/system/backup/decrypt-restore")
def decrypt_restore_system_backup(payload: dict[str, Any], request: Request) -> dict[str, Any]:
    from app.services.backup_storage import decrypt_and_restore_backup

    fname = str((payload or {}).get("filename") or "").strip()
    if not fname:
        raise HTTPException(status_code=400, detail="filename is required")
    try:
        return decrypt_and_restore_backup(request.app.state.db, fname, passphrase=payload.get("passphrase"))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/system/backup/sync-dir")
def set_backup_sync_directory(payload: dict[str, str], request: Request) -> dict[str, Any]:
    sync_dir = str((payload or {}).get("backup_sync_dir") or "").strip()
    request.app.state.db.set_setting("backup_sync_dir", sync_dir)
    return {"ok": True, "backup_sync_dir": sync_dir}


@router.get("/voice/engine-status")
def voice_engine_status() -> dict[str, Any]:
    from app.services.voice import get_voice_engine_telemetry

    return get_voice_engine_telemetry()


@router.get("/voice/analytics")
def voice_command_analytics(request: Request) -> dict[str, Any]:
    from app.services.voice_command_trainer import get_voice_analytics

    return get_voice_analytics(request.app.state.db)


@router.post("/voice/train-command", status_code=201)
def train_voice_command_route(payload: dict[str, str], request: Request) -> dict[str, Any]:
    from app.services.voice_command_trainer import train_voice_command

    phrase = str(payload.get("phrase") or "").strip()
    if not phrase:
        raise HTTPException(status_code=400, detail="phrase is required")
    return train_voice_command(
        request.app.state.db,
        phrase=phrase,
        reply_template=str(payload.get("reply_template") or ""),
        ui_action=str(payload.get("ui_action") or ""),
        intent=str(payload.get("intent") or "custom_voice"),
    )


@router.get("/system/memory-optimize")
def get_low_mem_status(request: Request) -> dict[str, Any]:
    from app.services.low_mem import get_memory_stats

    s = request.app.state.db.get_settings_map()
    return {
        "low_memory_mode": s.get("low_memory_mode", "true") == "true",
        "ollama_keep_alive": s.get("ollama_keep_alive", "5m"),
        **get_memory_stats(),
    }


@router.post("/system/memory-optimize")
def run_low_mem_optimize(payload: dict[str, Any] | None = None, request: Request = None) -> dict[str, Any]:
    from app.services.low_mem import apply_low_memory_profile

    body = payload or {}
    enabled = bool(body.get("enabled", True))
    eco_mic = bool(body.get("eco_mic", True))
    wl = getattr(request.app.state, "wake_listener", None)
    return apply_low_memory_profile(request.app.state.db, enabled=enabled, stop_continuous_mic=eco_mic, wake_listener=wl)


@router.post("/system/cache-sweep")
def run_deep_cache_sweep(payload: dict[str, Any] | None = None, request: Request = None) -> dict[str, Any]:
    from app.services.backup_storage import deep_junk_and_cache_sweep
    from app.services.low_mem import trim_process_memory
    from app.services.voice import unload_idle_voice_models

    body = payload or {}
    unloaded = unload_idle_voice_models(force=True)
    mem_trim = trim_process_memory(deep=True)
    sweep = deep_junk_and_cache_sweep(
        request.app.state.db,
        evict_ollama=bool(body.get("evict_ollama", True)),
        clean_logs=bool(body.get("clean_logs", True)),
        max_screenshot_days=max(0, int(body.get("max_screenshot_days", 1))),
        keep_backups=max(3, int(body.get("keep_backups", 7))),
    )
    sweep["voice_models_unloaded"] = unloaded
    sweep["memory_trim"] = mem_trim
    return sweep


@router.get("/docs")
def list_vault_docs(request: Request) -> list[dict[str, Any]]:
    from app.services.doc_vault import list_documents

    return list_documents(request.app.state.db)


@router.post("/docs/upload", status_code=201)
def upload_vault_doc(
    request: Request,
    file: UploadFile = File(...),
    title: str = Form(default=""),
) -> dict[str, Any]:
    from app.services.doc_vault import index_document_bytes

    raw = file.file.read()
    try:
        return index_document_bytes(request.app.state.db, title=title or (file.filename or "doc"), filename=file.filename or "doc.txt", raw=raw)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/docs/index-text", status_code=201)
def index_text_vault_doc(payload: dict[str, str], request: Request) -> dict[str, Any]:
    from app.services.doc_vault import index_document_bytes

    title = str(payload.get("title") or "Quick Note").strip()
    filename = str(payload.get("filename") or f"{_slugify(title)}.md").strip()
    content = str(payload.get("content") or "").strip()
    if not content:
        raise HTTPException(status_code=400, detail="content is required")
    return index_document_bytes(request.app.state.db, title=title, filename=filename, raw=content.encode("utf-8"))


@router.get("/docs/search")
def search_vault_docs(request: Request, q: str = "", limit: int = 5) -> dict[str, Any]:
    from app.services.doc_vault import search_documents

    return {"query": q, "results": search_documents(request.app.state.db, q, limit=limit)}


@router.delete("/docs/{doc_id}")
def remove_vault_doc(doc_id: int, request: Request) -> dict[str, Any]:
    from app.services.doc_vault import delete_document

    if not delete_document(request.app.state.db, doc_id):
        raise HTTPException(status_code=404, detail="Document not found")
    return {"deleted": True, "id": doc_id}


@router.get("/pro/tray-status")
def get_tray_hotkey_status() -> dict[str, Any]:
    from app.config import BASE_DIR

    tray_path = BASE_DIR / "scripts" / "sara_tray.pyw"
    return {
        "tray_script_ready": tray_path.exists(),
        "hotkey": "Alt+Space",
        "launcher_script": str(tray_path),
    }


@router.get("/eval/history")
def list_eval_history(request: Request, limit: int = 10) -> dict[str, Any]:
    from app.services.harness import get_eval_history, get_latest_harness_report

    return {
        "latest": get_latest_harness_report(),
        "history": get_eval_history(request.app.state.db, limit=limit),
    }


@router.post("/eval/run")
def run_eval_now(payload: dict[str, Any] | None = None, request: Request = None) -> dict[str, Any]:
    from app.services.harness import run_sara_harness

    body = payload or {}
    return run_sara_harness(
        db=request.app.state.db,
        memory_service=request.app.state.memory_service,
        agent=request.app.state.agent,
        tool_executor=request.app.state.tool_executor,
        include_live_llm=bool(body.get("include_live_llm", False)),
        models=body.get("models"),
    )


@router.get("/security/llm-review")
def api_llm_security_review(request: Request) -> dict[str, Any]:
    from app.security import run_llm_security_review

    return run_llm_security_review(request.app.state.db, request.app.state.tool_executor)


@router.post("/security/scan-prompt")
def api_scan_prompt(payload: dict[str, Any]) -> dict[str, Any]:
    from app.security import redact_secrets, scan_prompt_injection

    raw = str(payload.get("text") or "")
    red_text, count = redact_secrets(raw)
    scan = scan_prompt_injection(raw)
    return {**scan, "secrets_redacted": count, "redacted_preview": red_text}


@router.get("/mcp/info")
def api_mcp_info(request: Request) -> dict[str, Any]:
    from app.mcp_server import get_mcp_server_metadata, list_mcp_prompts, list_mcp_resources, list_mcp_tools

    base = f"{request.url.scheme}://{request.headers.get('host', '127.0.0.1:8000')}"
    return {
        **get_mcp_server_metadata(base_url=base),
        "tools": list_mcp_tools(),
        "resources": list_mcp_resources(),
        "prompts": list_mcp_prompts(),
    }


@router.get("/monitoring/models")
def api_model_monitoring(request: Request) -> dict[str, Any]:
    from app.services.model_monitoring import get_model_monitoring_summary

    return get_model_monitoring_summary(request.app.state.db)


@router.post("/safety/check-url")
def api_safety_url(payload: dict[str, Any]) -> dict[str, Any]:
    from app.services.online_safety import inspect_url_safety

    return inspect_url_safety(str(payload.get("url") or ""))


@router.post("/safety/check-message")
def api_safety_message(payload: dict[str, Any]) -> dict[str, Any]:
    from app.services.online_safety import inspect_message_safety

    return inspect_message_safety(str(payload.get("text") or ""), str(payload.get("sender") or ""))


@router.post("/safety/password-hygiene")
def api_safety_password(payload: dict[str, Any]) -> dict[str, Any]:
    from app.services.online_safety import check_password_hygiene

    return check_password_hygiene(str(payload.get("password") or ""))


@router.get("/finance/money-basics")
def api_money_basics(
    request: Request,
    monthly_income: float | None = None,
    sip_monthly: float = 5000.0,
    annual_return_pct: float = 12.0,
    years: int = 5,
    current_emergency_fund: float = 0.0,
) -> dict[str, Any]:
    from app.services.finance import compute_money_basics_plan

    return compute_money_basics_plan(
        request.app.state.db,
        monthly_income=monthly_income,
        sip_monthly=sip_monthly,
        annual_return_pct=annual_return_pct,
        years=years,
        current_emergency_fund=current_emergency_fund,
    )
