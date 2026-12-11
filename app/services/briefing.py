"""Daily briefing generator and natural-language brain dump parser."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
from typing import Any

from app.db import Database, utc_now
from app.services.memory import MemoryService
from app.services.reminders import create_reminder_record, parse_remind_at

PRIORITY_WEIGHT = {"urgent": 4, "high": 3, "medium": 2, "low": 1}


def _parse_iso_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).date()
    except ValueError:
        try:
            return date.fromisoformat(value[:10])
        except ValueError:
            return None


def build_daily_briefing(db: Database) -> dict[str, Any]:
    """Assemble today's priorities, overdue alerts, project health, and habit check-ins."""
    today = datetime.now(IST).date()
    with db.connect() as conn:
        projects = conn.execute(
            "SELECT id, name, status, priority, deadline, color, updated_at FROM projects WHERE status != 'archived' ORDER BY id DESC"
        ).fetchall()
        tasks = conn.execute(
            """
            SELECT t.*, p.name AS project_name, p.color AS project_color
            FROM tasks t
            LEFT JOIN projects p ON p.id = t.project_id
            ORDER BY t.id DESC
            """
        ).fetchall()
        habits = conn.execute("SELECT * FROM habits ORDER BY id ASC").fetchall()
        pending_approvals = conn.execute(
            "SELECT COUNT(*) FROM action_proposals WHERE status = 'pending'"
        ).fetchone()[0]
        # Single-pass aggregate instead of rescanning the task list per project.
        project_counts = {
            row["project_id"]: (int(row["total"]), int(row["done"]))
            for row in conn.execute(
                """
                SELECT project_id,
                       COUNT(*) AS total,
                       SUM(CASE WHEN status = 'done' THEN 1 ELSE 0 END) AS done
                FROM tasks
                WHERE project_id IS NOT NULL
                GROUP BY project_id
                """
            ).fetchall()
        }
        recent_memories = conn.execute(
            """
            SELECT m.id, m.kind, m.content, m.created_at, p.name AS project_name
            FROM memories m
            LEFT JOIN projects p ON p.id = m.project_id
            ORDER BY m.id DESC LIMIT 5
            """
        ).fetchall()

    open_tasks: list[dict[str, Any]] = []
    overdue_tasks: list[dict[str, Any]] = []
    due_today: list[dict[str, Any]] = []
    completed_today = 0

    for row in tasks:
        if row["status"] == "done":
            done_date = _parse_iso_date(row["completed_at"])
            if done_date == today:
                completed_today += 1
            continue

        item = {
            "id": row["id"],
            "project_id": row["project_id"],
            "project_name": row["project_name"] or "Personal",
            "project_color": row["project_color"] or "#64748b",
            "title": row["title"],
            "status": row["status"],
            "priority": row["priority"],
            "due_at": row["due_at"],
            "estimated_mins": row["estimated_mins"],
            "tags": json.loads(row["tags_json"] or "[]"),
        }
        open_tasks.append(item)
        due_date = _parse_iso_date(row["due_at"])
        if due_date is not None:
            if due_date < today:
                overdue_tasks.append(item)
            elif due_date == today:
                due_today.append(item)

    def focus_score(task: dict[str, Any]) -> tuple[int, int, int]:
        due_date = _parse_iso_date(task["due_at"])
        urgency_boost = 0
        if due_date is not None:
            if due_date < today:
                urgency_boost = 3
            elif due_date == today:
                urgency_boost = 2
            elif due_date <= today + timedelta(days=2):
                urgency_boost = 1
        in_prog = 1 if task["status"] == "in_progress" else 0
        return (urgency_boost, PRIORITY_WEIGHT.get(task["priority"], 2), in_prog)

    top_focus = sorted(open_tasks, key=focus_score, reverse=True)[:3]

    project_summaries = []
    for proj in projects:
        total, done = project_counts.get(proj["id"], (0, 0))
        project_summaries.append(
            {
                "id": proj["id"],
                "name": proj["name"],
                "status": proj["status"],
                "priority": proj["priority"],
                "color": proj["color"],
                "deadline": proj["deadline"],
                "total_tasks": total,
                "done_tasks": done,
                "progress_pct": int((done / total) * 100) if total else 0,
            }
        )

    habit_list = [
        {
            "id": h["id"],
            "name": h["name"],
            "target_cadence": h["target_cadence"],
            "streak": h["streak"],
            "checked_today": h["last_checked_date"] == today.isoformat(),
        }
        for h in habits
    ]

    summary_lines = [
        f"You have {len(open_tasks)} open tasks across {len(project_summaries)} projects.",
        f"{len(overdue_tasks)} overdue, {len(due_today)} due today, and {completed_today} completed today.",
    ]
    if top_focus:
        summary_lines.append("Top focus: " + "; ".join(t["title"] for t in top_focus) + ".")

    return {
        "date": today.isoformat(),
        "headline": " ".join(summary_lines),
        "stats": {
            "open_tasks": len(open_tasks),
            "overdue_tasks": len(overdue_tasks),
            "due_today": len(due_today),
            "completed_today": completed_today,
            "active_projects": sum(1 for p in project_summaries if p["status"] == "active"),
            "pending_approvals": pending_approvals,
        },
        "top_focus": top_focus,
        "overdue": overdue_tasks,
        "projects": project_summaries,
        "habits": habit_list,
        "recent_memories": [dict(m) for m in recent_memories],
    }


def parse_and_store_brain_dump(
    db: Database,
    memory_service: MemoryService,
    text: str,
    default_project_id: int | None = None,
) -> dict[str, Any]:
    """Split a messy brain dump into structured tasks and long-term notes."""
    chunks = [
        c.strip(" -\t•")
        for c in re.split(r"(?:\n+|;\s+|\band also\b)", text, flags=re.IGNORECASE)
        if c.strip(" -\t•")
    ]
    if not chunks:
        chunks = [text.strip()]

    with db.connect() as conn:
        projects = conn.execute("SELECT id, name FROM projects WHERE status != 'archived'").fetchall()

    today = datetime.now(IST).date()
    created_tasks: list[dict[str, Any]] = []
    created_memories: list[dict[str, Any]] = []
    created_reminders: list[dict[str, Any]] = []
    now = utc_now()

    for chunk in chunks:
        lower = chunk.lower()
        is_note = any(
            prefix in lower
            for prefix in ("note:", "remember:", "fact:", "decision:", "i prefer", "my ")
        ) and not any(verb in lower for verb in ("todo", "remind", "fix", "build", "call", "email", "finish", "review"))

        matched_project_id = default_project_id
        for proj in projects:
            if proj["name"].lower() in lower:
                matched_project_id = proj["id"]
                break

        if is_note:
            clean_note = re.sub(r"^(note|remember|fact|decision)\s*:\s*", "", chunk, flags=re.IGNORECASE)
            kind = "decision" if "decision:" in lower else ("fact" if "fact:" in lower else "note")
            created_memories.append(memory_service.add_memory(clean_note, kind=kind, project_id=matched_project_id, tags=["brain-dump"]))
            continue

        priority = "medium"
        if any(w in lower for w in ("urgent", "asap", "immediately", "critical")):
            priority = "urgent"
        elif any(w in lower for w in ("important", "high priority", "must")):
            priority = "high"
        elif "low priority" in lower:
            priority = "low"

        due_at: str | None = None
        if "today" in lower:
            due_at = today.isoformat()
        elif "tomorrow" in lower:
            due_at = (today + timedelta(days=1)).isoformat()
        elif "next week" in lower:
            due_at = (today + timedelta(days=7)).isoformat()

        est_mins = 30
        mins_match = re.search(r"(\d+)\s*(min|mins|minutes|m\b)", lower)
        hrs_match = re.search(r"(\d+)\s*(hr|hrs|hour|hours|h\b)", lower)
        if mins_match:
            est_mins = max(5, min(480, int(mins_match.group(1))))
        elif hrs_match:
            est_mins = max(15, min(600, int(hrs_match.group(1)) * 60))

        clean_title = re.sub(r"^(todo|task|remind me to|reminder:?)\s*", "", chunk, flags=re.IGNORECASE).strip()
        if not clean_title:
            clean_title = chunk

        with db.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO tasks (project_id, title, description, status, priority, due_at, estimated_mins, tags_json, created_at, updated_at)
                VALUES (?, ?, ?, 'todo', ?, ?, ?, ?, ?, ?)
                """,
                (
                    matched_project_id,
                    clean_title[:240],
                    f"Captured via Brain Dump: {chunk}",
                    priority,
                    due_at,
                    est_mins,
                    json.dumps(["brain-dump"]),
                    now,
                    now,
                ),
            )
            task_id = cur.lastrowid
            row = conn.execute(
                """
                SELECT t.*, p.name AS project_name
                FROM tasks t LEFT JOIN projects p ON p.id = t.project_id
                WHERE t.id = ?
                """,
                (task_id,),
            ).fetchone()
            created_tasks.append(
                {
                    "id": row["id"],
                    "project_id": row["project_id"],
                    "project_name": row["project_name"],
                    "title": row["title"],
                    "priority": row["priority"],
                    "due_at": row["due_at"],
                    "estimated_mins": row["estimated_mins"],
                    "status": row["status"],
                }
            )

        if "remind" in lower or re.search(r"\b(?:at\s+\d{1,2}|\d{1,2}\s*(?:am|pm)|in\s+\d+\s*(?:min|mins|hr|hrs))\b", lower):
            created_reminders.append(
                create_reminder_record(db, clean_title, parse_remind_at(chunk), task_id=task_id)
            )

    db.log_activity(
        "brain_dump.processed",
        f"Processed brain dump into {len(created_tasks)} tasks, {len(created_reminders)} reminders, and {len(created_memories)} memories",
    )
    return {
        "tasks_created": created_tasks,
        "memories_created": created_memories,
        "reminders_created": created_reminders,
    }
