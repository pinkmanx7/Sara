"""Reminder parsing, persistence, and Google Calendar sync."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from typing import Any

from app.db import Database, utc_now
from app.services.google_workspace import create_google_calendar_reminder

IST = timezone(timedelta(hours=5, minutes=30))


def parse_remind_at(text: str, explicit_iso: str | None = None) -> str:
    """Parse an ISO-8601 timestamp or natural-language time/date expression into ISO-8601 IST."""
    if explicit_iso:
        raw = str(explicit_iso).strip()
        try:
            parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=IST)
            return parsed.isoformat()
        except ValueError:
            # Fall back to natural-language parsing (e.g. "in 30 minutes", "today 23:00")
            text = raw

    now = datetime.now(IST).replace(second=0, microsecond=0)
    lower = text.lower()

    in_mins = re.search(r"\bin\s+(\d+)\s*(min|mins|minutes)\b", lower)
    if in_mins:
        return (now + timedelta(minutes=int(in_mins.group(1)))).isoformat()

    in_hrs = re.search(r"\bin\s+(\d+)\s*(hr|hrs|hour|hours)\b", lower)
    if in_hrs:
        return (now + timedelta(hours=int(in_hrs.group(1)))).isoformat()

    target_date = now.date()
    if "tomorrow" in lower:
        target_date = target_date + timedelta(days=1)
    elif "next week" in lower:
        target_date = target_date + timedelta(days=7)

    time_match = re.search(r"\b(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", lower)
    if time_match:
        hour = int(time_match.group(1))
        minute = int(time_match.group(2) or 0)
        ampm = time_match.group(3)
        if ampm == "pm" and hour != 12:
            hour += 12
        elif ampm == "am" and hour == 12:
            hour = 0
        dt = datetime(target_date.year, target_date.month, target_date.day, hour % 24, minute % 60, tzinfo=IST)
        if dt <= now and "tomorrow" not in lower:
            dt += timedelta(days=1)
        return dt.isoformat()

    mil_match = re.search(r"\b(?:at\s+)?(\d{1,2}):(\d{2})\b", lower)
    if mil_match:
        hour = int(mil_match.group(1)) % 24
        minute = int(mil_match.group(2)) % 60
        dt = datetime(target_date.year, target_date.month, target_date.day, hour, minute, tzinfo=IST)
        if dt <= now and "tomorrow" not in lower:
            dt += timedelta(days=1)
        return dt.isoformat()

    if "tomorrow" in lower or "next week" in lower:
        return datetime(target_date.year, target_date.month, target_date.day, 9, 0, tzinfo=IST).isoformat()

    return (now + timedelta(hours=1)).isoformat()


def create_reminder_record(
    db: Database,
    title: str,
    remind_at: str,
    task_id: int | None = None,
    email_notify: bool = False,
) -> dict[str, Any]:
    """Store a reminder in SQLite and sync to Google Calendar if connected."""
    clean_title = title.strip()[:240]
    if task_id is not None:
        # Ignore stale/invalid references instead of violating the FK constraint
        # and turning a reminder request into an opaque 500.
        with db.connect() as conn:
            if not conn.execute("SELECT 1 FROM tasks WHERE id = ?", (task_id,)).fetchone():
                task_id = None
    google_event_id = create_google_calendar_reminder(clean_title, remind_at)
    now = utc_now()
    with db.connect() as conn:
        cur = conn.execute(
            """
            INSERT INTO reminders (title, remind_at, task_id, google_event_id, email_notify, status, created_at)
            VALUES (?, ?, ?, ?, ?, 'pending', ?)
            """,
            (clean_title, remind_at, task_id, google_event_id, int(bool(email_notify)), now),
        )
        row = conn.execute("SELECT * FROM reminders WHERE id = ?", (cur.lastrowid,)).fetchone()
    db.log_activity("reminder.created", f"Reminder set: '{clean_title}' at {remind_at}")
    return {
        "id": row["id"],
        "title": row["title"],
        "remind_at": row["remind_at"],
        "task_id": row["task_id"],
        "google_event_id": row["google_event_id"],
        "email_notify": bool(row["email_notify"]),
        "status": row["status"],
        "created_at": row["created_at"],
    }
