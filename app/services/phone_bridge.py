"""Secure Phone Bridge for SMS text messages and mobile notifications."""

from __future__ import annotations

import hmac
import secrets
import socket
from typing import Any

import httpx

from app.db import Database, utc_now


def get_lan_ip() -> str:
    """Best-effort local Wi-Fi IP so the user's phone can reach SARA AGENT."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except Exception:
        return "127.0.0.1"


def ensure_phone_token(db: Database) -> str:
    """Return existing phone pairing token or generate a fresh cryptographic token."""
    s = db.get_settings_map()
    token = (s.get("phone_api_token") or "").strip()
    if not token:
        token = secrets.token_urlsafe(24)
        db.set_setting("phone_api_token", token)
    return token


def rotate_phone_token(db: Database) -> str:
    """Generate a new pairing token, invalidating old phone connections."""
    token = secrets.token_urlsafe(24)
    db.set_setting("phone_api_token", token)
    db.log_activity("phone.token_rotated", "Rotated phone pairing security token")
    return token


def verify_phone_token(db: Database, provided_token: str | None) -> bool:
    """Constant-time verification of X-Sara-Phone-Token header."""
    if not provided_token:
        return False
    expected = ensure_phone_token(db)
    return hmac.compare_digest(expected.encode("utf-8"), provided_token.strip().encode("utf-8"))


def record_phone_event(
    db: Database,
    direction: str,
    channel: str,
    body: str,
    sender: str = "",
    phone_number: str = "",
    app_name: str = "",
    title: str = "",
    status: str = "received",
) -> dict[str, Any]:
    now = utc_now()
    with db.connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO phone_messages (direction, channel, sender, phone_number, app_name, title, body, status, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (direction, channel, sender.strip(), phone_number.strip(), app_name.strip(), title.strip(), body.strip(), status, now),
        )
        row = conn.execute("SELECT * FROM phone_messages WHERE id = ?", (cur.lastrowid,)).fetchone()
    db.log_activity(f"phone.{channel}.{direction}", f"{channel.upper()} {direction}: {title or sender or phone_number}")
    return dict(row)


def push_to_ntfy_if_configured(db: Database, title: str, body: str, topic_url: str | None = None) -> bool:
    """Optionally push an instant notification to an ntfy.sh / self-hosted ntfy topic."""
    url = (topic_url or db.get_settings_map().get("phone_ntfy_url") or "").strip()
    if not url or not url.startswith(("https://", "http://")):
        return False
    try:
        with httpx.Client(timeout=4.0) as client:
            resp = client.post(url, content=body.encode("utf-8"), headers={"Title": title[:100]})
            return resp.status_code < 400
    except Exception:
        return False


def triage_phone_message(item: dict[str, Any]) -> dict[str, Any]:
    """Score incoming SMS/notification by OTP, Finance/Bank, Security, or Call urgency."""
    import re

    text = f"{item.get('title', '')} {item.get('sender', '')} {item.get('app_name', '')} {item.get('body', '')}"
    low = text.lower()
    score = 15
    category = "general"
    otp_code = ""

    otp_hit = re.search(r"(?:otp|verification code|code|pin)\D{0,16}(\b\d{4,8}\b)", text, flags=re.IGNORECASE)
    if otp_hit or ("otp" in low and re.search(r"\b\d{4,8}\b", text)):
        code_m = otp_hit.group(1) if otp_hit else re.search(r"\b(\d{4,8})\b", text).group(1)
        otp_code = code_m
        score = max(score, 95)
        category = "otp"

    if any(k in low for k in ("debited", "credited", "upi", "bank", "rs.", "inr", "payment", "card ending", "txn", "balance")):
        score = max(score, 85 if category != "otp" else 96)
        if category == "general":
            category = "finance"

    if any(k in low for k in ("security alert", "suspicious", "login", "password reset", "2fa", "unauthorized")):
        score = max(score, 90)
        if category == "general":
            category = "security"

    if any(k in low for k in ("missed call", "urgent", "asap", "emergency", "deadline", "boss", "meeting now")):
        score = max(score, 78)
        if category == "general":
            category = "urgent"

    tier = "critical" if score >= 90 else ("high" if score >= 75 else "normal")
    return {"category": category, "priority_score": score, "urgency_tier": tier, "otp_code": otp_code}


def get_urgent_phone_digest(db: Database, limit: int = 25) -> dict[str, Any]:
    """Produce a priority-sorted phone OTP, finance, and urgent SMS digest."""
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM phone_messages WHERE direction = 'inbound' ORDER BY id DESC LIMIT ?",
            (max(5, int(limit)),),
        ).fetchall()

    triaged: list[dict[str, Any]] = []
    latest_otps: list[dict[str, Any]] = []
    finance_count = 0
    urgent_count = 0
    for r in rows:
        item = dict(r)
        meta = triage_phone_message(item)
        item["triage"] = meta
        triaged.append(item)
        if meta["otp_code"]:
            latest_otps.append({"otp_code": meta["otp_code"], "sender": item.get("sender") or item.get("app_name"), "id": item["id"]})
        if meta["category"] == "finance":
            finance_count += 1
        if meta["priority_score"] >= 75:
            urgent_count += 1

    triaged.sort(key=lambda x: (x["triage"]["priority_score"], x["id"]), reverse=True)
    summary_parts: list[str] = []
    if latest_otps:
        summary_parts.append(f"Latest OTP {latest_otps[0]['otp_code']}")
    if finance_count:
        summary_parts.append(f"{finance_count} finance/bank alerts")
    if urgent_count:
        summary_parts.append(f"{urgent_count} high-priority messages")
    summary = " · ".join(summary_parts) if summary_parts else "Inbox calm — no urgent OTP or financial alerts."
    return {
        "total_scanned": len(triaged),
        "urgent_count": urgent_count,
        "finance_count": finance_count,
        "latest_otps": latest_otps[:5],
        "summary": summary,
        "items": triaged[:15],
    }
