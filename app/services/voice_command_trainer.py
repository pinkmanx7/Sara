"""Fast Voice Command Analyzer, Intent Classifier, and Live Phrase Trainer."""

from __future__ import annotations

import difflib
import re
import time
from typing import Any

from app.db import utc_now

BUILTIN_VOICE_INTENTS: list[dict[str, str]] = [
    {
        "phrase": "voice",
        "intent": "activate_voice",
        "reply_template": "Voice listening active, Boss. Go ahead.",
        "ui_action": "voice:listen",
    },
    {
        "phrase": "start voice",
        "intent": "activate_voice",
        "reply_template": "Voice listening started, Boss. Speak your command.",
        "ui_action": "voice:listen",
    },
    {
        "phrase": "voice mode",
        "intent": "activate_voice",
        "reply_template": "Voice mode engaged, Boss.",
        "ui_action": "voice:listen",
    },
    {
        "phrase": "stop voice",
        "intent": "stop_voice",
        "reply_template": "Paused voice listening, Boss.",
        "ui_action": "voice:stop",
    },
    {
        "phrase": "voice stop",
        "intent": "stop_voice",
        "reply_template": "Voice listening paused.",
        "ui_action": "voice:stop",
    },
    {
        "phrase": "good morning sara",
        "intent": "greeting_morning",
        "reply_template": "Good morning, Boss! All SARA systems and RTX 4050 cores are online and ready.",
        "ui_action": "",
    },
    {
        "phrase": "open monitor",
        "intent": "nav_monitor",
        "reply_template": "Opened System & RTX 4050 GPU Monitor, Boss.",
        "ui_action": "view:monitor",
    },
    {
        "phrase": "open dev studio",
        "intent": "nav_devstudio",
        "reply_template": "Opened Developer & Research Studio, Boss.",
        "ui_action": "view:devstudio",
    },
    {
        "phrase": "open memory",
        "intent": "nav_memory",
        "reply_template": "Opened Personal Memory & PDF Semantic Vault, Boss.",
        "ui_action": "view:memory",
    },
    {
        "phrase": "open agents",
        "intent": "nav_agents",
        "reply_template": "Opened Multi-Agent Command Center, Boss.",
        "ui_action": "view:studio",
    },
]

_FILLER_RE = re.compile(r"^(?:hey\s+sara|sara|please|can\s+you|kindly)\s+", re.IGNORECASE)


def _normalize_phrase(text: str) -> str:
    clean = re.sub(r"[^\w\s\u0B80-\u0BFF]", " ", (text or "").strip().lower())
    clean = re.sub(r"\s+", " ", clean).strip()
    clean = _FILLER_RE.sub("", clean).strip()
    return clean


def ensure_default_voice_commands(db: Any) -> None:
    now = utc_now()
    with db.connect() as conn:
        for item in BUILTIN_VOICE_INTENTS:
            conn.execute(
                """
                INSERT OR IGNORE INTO voice_commands_trained (phrase, intent, reply_template, ui_action, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (item["phrase"], item["intent"], item["reply_template"], item["ui_action"], now),
            )


def train_voice_command(
    db: Any,
    phrase: str,
    reply_template: str,
    ui_action: str = "",
    intent: str = "custom_voice",
) -> dict[str, Any]:
    """Train or update a fast deterministic voice phrase -> response/UI-action mapping."""
    ensure_default_voice_commands(db)
    norm = _normalize_phrase(phrase)
    if not norm:
        raise ValueError("Voice phrase cannot be empty.")
    reply_clean = (reply_template or "").strip() or f"Executed '{norm}', Boss."
    now = utc_now()
    with db.connect() as conn:
        conn.execute(
            """
            INSERT INTO voice_commands_trained (phrase, intent, reply_template, ui_action, created_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(phrase) DO UPDATE SET
                intent = excluded.intent,
                reply_template = excluded.reply_template,
                ui_action = excluded.ui_action
            """,
            (norm, (intent or "custom_voice").strip(), reply_clean, (ui_action or "").strip(), now),
        )
        row = conn.execute("SELECT * FROM voice_commands_trained WHERE phrase = ?", (norm,)).fetchone()
    db.log_activity("voice.trained", f"Trained voice command '{norm}' -> '{reply_clean[:60]}'")
    return dict(row)


def analyze_voice_command(db: Any, text: str) -> dict[str, Any]:
    """Analyze spoken/typed command with sub-10ms exact & fuzzy intent matching."""
    t0 = time.monotonic()
    ensure_default_voice_commands(db)
    norm = _normalize_phrase(text)
    if not norm:
        return {"matched": False, "confidence": 0.0, "normalized": "", "latency_ms": 0}

    with db.connect() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM voice_commands_trained").fetchall()]

    best_row: dict[str, Any] | None = None
    best_score = 0.0
    for r in rows:
        p = str(r["phrase"]).strip().lower()
        if norm == p:
            best_row = r
            best_score = 1.0
            break
        # Fuzzy similarity handles mild STT accents / noise cleanly
        ratio = difflib.SequenceMatcher(None, norm, p).ratio()
        if ratio >= 0.84 and ratio > best_score:
            best_row = r
            best_score = ratio

    latency_ms = max(1, int((time.monotonic() - t0) * 1000))
    if best_row is None:
        return {"matched": False, "confidence": round(best_score, 2), "normalized": norm, "latency_ms": latency_ms}

    new_hits = int(best_row.get("hit_count") or 0) + 1
    prev_avg = float(best_row.get("avg_latency_ms") or 0.0)
    new_avg = round(((prev_avg * (new_hits - 1)) + latency_ms) / new_hits, 2)
    with db.connect() as conn:
        conn.execute(
            "UPDATE voice_commands_trained SET hit_count = ?, avg_latency_ms = ? WHERE id = ?",
            (new_hits, new_avg, best_row["id"]),
        )

    return {
        "matched": True,
        "id": best_row["id"],
        "phrase": best_row["phrase"],
        "intent": best_row["intent"],
        "reply": best_row["reply_template"],
        "ui_action": best_row["ui_action"],
        "confidence": round(best_score, 2),
        "normalized": norm,
        "latency_ms": latency_ms,
    }


def get_voice_analytics(db: Any) -> dict[str, Any]:
    ensure_default_voice_commands(db)
    with db.connect() as conn:
        rows = [dict(r) for r in conn.execute("SELECT * FROM voice_commands_trained ORDER BY hit_count DESC, id ASC").fetchall()]
    total_hits = sum(int(r.get("hit_count") or 0) for r in rows)
    active = [float(r.get("avg_latency_ms") or 0.0) for r in rows if int(r.get("hit_count") or 0) > 0]
    avg_ms = round(sum(active) / len(active), 2) if active else 2.0
    return {
        "trained_count": len(rows),
        "total_fast_hits": total_hits,
        "avg_fast_latency_ms": avg_ms,
        "commands": rows[:30],
    }
