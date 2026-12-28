"""Persistent backend worker that triggers due reminders & executes background jobs even when UI is closed."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from app.db import Database, utc_now
from app.services.live_sync import live_sync
from app.services.phone_bridge import push_to_ntfy_if_configured, record_phone_event

IST = timezone(timedelta(hours=5, minutes=30))


def send_windows_notification(title: str, message: str) -> None:
    """Show a native Windows toast notification without blocking the scheduler loop."""
    def _notify() -> None:
        try:
            from win10toast import ToastNotifier

            toaster = ToastNotifier()
            toaster.show_toast(title[:64], message[:240], duration=6, threaded=False)
        except Exception:
            pass

    threading.Thread(target=_notify, daemon=True, name="sara-win-toast").start()


class BackgroundScheduler:
    """Runs continuously in the backend to fire reminders and scheduled tasks independent of browser tabs."""

    def __init__(self, db: Database, agent: Any, poll_seconds: float = 10.0, boss_brain: Any = None) -> None:
        self.db = db
        self.agent = agent
        self.poll_seconds = poll_seconds
        self.boss_brain = boss_brain
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_backup_check_mono = 0.0

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        # A job left in 'running' by a previous crash must be retried, not stuck forever.
        with self.db.connect() as conn:
            conn.execute("UPDATE scheduled_jobs SET status = 'pending' WHERE status = 'running'")
        self._thread = threading.Thread(target=self._loop, daemon=True, name="sara-bg-scheduler")
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def _loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.tick_once()
            except Exception:
                pass
            self._stop_event.wait(self.poll_seconds)

    def tick_once(self) -> dict[str, int]:
        """Process any due reminders, scheduled background jobs, and Boss todos right now."""
        now_ist = datetime.now(IST)
        triggered_reminders = self._process_due_reminders(now_ist)
        executed_jobs = self._process_due_jobs(now_ist)
        boss_todos_run = 0
        if self.boss_brain is not None:
            boss_todos_run = len(self.boss_brain.run_pending_todos(limit=2))
        now_m = time.monotonic()
        if (now_m - self._last_backup_check_mono) >= 120.0:
            self._last_backup_check_mono = now_m
            try:
                from app.services.backup_storage import run_auto_backup_if_due
                from app.services.low_mem import trim_process_memory

                run_auto_backup_if_due(self.db, interval_hours=24.0)
                if self.db.get_settings_map().get("low_memory_mode", "true") == "true":
                    trim_process_memory(deep=False, max_voice_idle_seconds=90.0)
            except Exception:
                pass
        return {
            "reminders_triggered": triggered_reminders,
            "jobs_executed": executed_jobs,
            "boss_todos_run": boss_todos_run,
        }

    def _process_due_reminders(self, now_ist: datetime) -> int:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT id, title, remind_at FROM reminders WHERE status = 'pending' ORDER BY remind_at ASC LIMIT 25"
            ).fetchall()

        count = 0
        for r in rows:
            try:
                due_dt = datetime.fromisoformat(str(r["remind_at"]).replace("Z", "+00:00"))
                if due_dt.tzinfo is None:
                    due_dt = due_dt.replace(tzinfo=IST)
            except ValueError:
                continue

            if due_dt <= now_ist:
                with self.db.connect() as conn:
                    cur = conn.execute(
                        "UPDATE reminders SET status = 'triggered' WHERE id = ? AND status = 'pending'",
                        (r["id"],),
                    )
                    if cur.rowcount == 0:
                        continue
                count += 1
                msg = f"Reminder: {r['title']}"
                self.db.log_activity("reminder.triggered", msg, {"reminder_id": r["id"]})
                send_windows_notification("SARA AGENT Reminder", r["title"])
                ntfy_ok = push_to_ntfy_if_configured(self.db, "SARA AGENT Reminder", r["title"])
                record_phone_event(
                    self.db,
                    direction="outbound",
                    channel="notification",
                    body=r["title"],
                    title="SARA AGENT Reminder",
                    status="sent" if ntfy_ok else "queued",
                )
                live_sync.broadcast("reminder.triggered", {"id": r["id"], "title": r["title"], "status": "triggered"})
        return count

    def _process_due_jobs(self, now_ist: datetime) -> int:
        with self.db.connect() as conn:
            rows = conn.execute(
                "SELECT * FROM scheduled_jobs WHERE status = 'pending' ORDER BY run_at ASC LIMIT 10"
            ).fetchall()

        count = 0
        for job in rows:
            try:
                due_dt = datetime.fromisoformat(str(job["run_at"]).replace("Z", "+00:00"))
                if due_dt.tzinfo is None:
                    due_dt = due_dt.replace(tzinfo=IST)
            except ValueError:
                continue

            if due_dt > now_ist:
                continue

            with self.db.connect() as conn:
                cur = conn.execute(
                    "UPDATE scheduled_jobs SET status = 'running' WHERE id = ? AND status = 'pending'",
                    (job["id"],),
                )
                if cur.rowcount == 0:
                    continue

            try:
                res = self.agent.handle_chat(user_message=job["command_text"])
                reply = (res.get("reply") or "Completed.")[:1000]
                interval = int(job["interval_mins"] or 0)
                if interval > 0:
                    next_run = (now_ist + timedelta(minutes=interval)).replace(microsecond=0).isoformat()
                    next_status = "pending"
                else:
                    next_run = job["run_at"]
                    next_status = "completed"

                with self.db.connect() as conn:
                    conn.execute(
                        """
                        UPDATE scheduled_jobs
                        SET status = ?, run_at = ?, last_run_at = ?, last_result = ?
                        WHERE id = ?
                        """,
                        (next_status, next_run, utc_now(), reply, job["id"]),
                    )
                self.db.log_activity("job.executed", f"Background job '{job['name']}' ran", {"job_id": job["id"]})
                send_windows_notification(f"SARA Task: {job['name']}", reply)
                push_to_ntfy_if_configured(self.db, f"SARA Task: {job['name']}", reply)
                count += 1
            except Exception as exc:
                with self.db.connect() as conn:
                    conn.execute(
                        "UPDATE scheduled_jobs SET status = 'failed', last_run_at = ?, last_result = ? WHERE id = ?",
                        (utc_now(), str(exc)[:500], job["id"]),
                    )
        return count
