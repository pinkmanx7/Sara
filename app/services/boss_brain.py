"""Dedicated Boss Profile & Autonomous Task Execution SQLite database (data/boss_sara.db)."""

from __future__ import annotations

import sqlite3
import threading
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

from app.config import BASE_DIR
from app.db import Database, utc_now
from app.services.live_sync import live_sync

BOSS_SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS boss_profile (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS boss_facts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL DEFAULT 'general',
    fact TEXT NOT NULL UNIQUE,
    source_db TEXT NOT NULL DEFAULT 'manual',
    confidence REAL NOT NULL DEFAULT 1.0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS boss_todos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    instruction TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'general',
    priority TEXT NOT NULL DEFAULT 'medium' CHECK (priority IN ('low', 'medium', 'high', 'urgent')),
    status TEXT NOT NULL DEFAULT 'queued' CHECK (status IN ('queued', 'running', 'completed', 'failed')),
    auto_execute INTEGER NOT NULL DEFAULT 1,
    result_summary TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    started_at TEXT,
    completed_at TEXT,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_boss_todos_status ON boss_todos(status, priority);

CREATE TABLE IF NOT EXISTS boss_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    todo_id INTEGER NOT NULL REFERENCES boss_todos(id) ON DELETE CASCADE,
    status TEXT NOT NULL,
    output TEXT NOT NULL,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    ran_at TEXT NOT NULL
);
"""


class BossBrainService:
    """Maintains SARA's own Boss database, analyzes legacy/active DBs, and runs Boss todos."""

    def __init__(
        self,
        boss_db_path: Path,
        main_db: Database | None = None,
        tool_executor: Any = None,
        agent: Any = None,
    ) -> None:
        self.db_path = Path(boss_db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.main_db = main_db
        self.tool_executor = tool_executor
        self.agent = agent
        self._lock = threading.RLock()
        self._init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        with self._lock:
            conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=30.0)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON;")
            try:
                yield conn
                conn.commit()
            except Exception:
                conn.rollback()
                raise
            finally:
                conn.close()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(BOSS_SCHEMA_SQL)
            # Recover any stale 'running' todos from a prior crash so queue never stalls
            conn.execute("UPDATE boss_todos SET status = 'queued' WHERE status = 'running'")

    def set_profile(self, key: str, value: str) -> None:
        now = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO boss_profile (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
                """,
                (key, value, now),
            )

    def add_fact(self, category: str, fact: str, source_db: str = "analysis", confidence: float = 0.95) -> bool:
        clean = fact.strip()
        if not clean:
            return False
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO boss_facts (category, fact, source_db, confidence, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (category, clean, source_db, confidence, utc_now()),
            )
            return cur.rowcount > 0

    def analyze_existing_databases(self, db_paths: list[Path] | None = None) -> dict[str, Any]:
        """Scan jarvis.db, sara.db, and any provided SQLite DBs to build Boss's profile and facts."""
        targets = db_paths or [
            BASE_DIR / "data" / "jarvis.db",
            BASE_DIR / "data" / "sara.db",
        ]
        # Avoid duplicates if main_db points to a custom test path
        if self.main_db is not None and Path(self.main_db.db_path) not in targets:
            targets.append(Path(self.main_db.db_path))

        # Core Boss identity defaults
        self.set_profile("preferred_address", "Boss")
        self.set_profile("role", "Owner & Creator of SARA AGENT (SARA // MK-IV)")
        self.set_profile("timezone", "Asia/Kolkata (IST, UTC+05:30)")
        self.set_profile("github_repo", "https://github.com/pinkmanx7/Sara")
        self.set_profile("workspace_root", str(BASE_DIR))

        sources_scanned: list[str] = []
        facts_added = 0
        imported_todos = 0
        user_prompts: list[str] = []
        project_names: list[str] = []
        reminder_titles: list[str] = []
        legacy_open_tasks: list[tuple[str, str]] = []

        for path in targets:
            if not path.exists():
                continue
            sources_scanned.append(path.name)
            conn = sqlite3.connect(path, timeout=15.0)
            conn.row_factory = sqlite3.Row
            try:
                tables = {
                    r[0]
                    for r in conn.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    ).fetchall()
                }
                if "projects" in tables:
                    for row in conn.execute("SELECT name, status FROM projects").fetchall():
                        project_names.append(f"{row['name']} ({row['status']})")
                if "messages" in tables:
                    for row in conn.execute(
                        "SELECT content FROM messages WHERE role='user' ORDER BY id DESC LIMIT 100"
                    ).fetchall():
                        user_prompts.append(str(row["content"]))
                if "reminders" in tables:
                    for row in conn.execute("SELECT title, remind_at, status FROM reminders").fetchall():
                        reminder_titles.append(f"{row['title']} [{row['remind_at']}]")
                if "tasks" in tables:
                    for row in conn.execute(
                        "SELECT title, priority, status FROM tasks WHERE status != 'done'"
                    ).fetchall():
                        legacy_open_tasks.append((str(row["title"]), str(row["priority"] or "medium")))
            finally:
                conn.close()

        # Derive behavioral & workflow facts from real DB signals
        joined_prompts = " ".join(user_prompts).lower()
        facts_to_store: list[tuple[str, str, str]] = [
            ("identity", "User is Boss, creator and owner of SARA AGENT (https://github.com/pinkmanx7/Sara).", "system"),
            ("schedule", "Boss operates in Indian Standard Time (IST, UTC+05:30).", "sara.db"),
        ]
        if any("usd" in p and "inr" in p for p in user_prompts) or "inr" in joined_prompts:
            facts_to_store.append(
                ("workflow", "Boss frequently runs live USD to INR currency conversions (including micro-amounts).", "sara.db")
            )
            self.set_profile("primary_currency_pair", "USD -> INR")
        if "github" in joined_prompts or "sara repo" in joined_prompts:
            facts_to_store.append(
                ("workflow", "Boss tracks and updates the pinkmanx7/Sara GitHub repository directly.", "jarvis.db")
            )
        if any("sleep" in t.lower() for t in reminder_titles) or "sleeping" in joined_prompts:
            facts_to_store.append(
                ("schedule", "Boss sets a nightly sleep reminder around 11:00 PM IST (23:00).", "sara.db")
            )
            self.set_profile("sleep_reminder", "23:00 IST")
        if project_names:
            unique_projects = sorted(set(project_names))
            self.set_profile("tracked_projects", ", ".join(unique_projects))
            facts_to_store.append(
                ("projects", f"Active workspace projects detected: {', '.join(unique_projects)}.", "analysis")
            )

        for cat, text, src in facts_to_store:
            if self.add_fact(cat, text, source_db=src):
                facts_added += 1

        # Seed any unimported legacy tasks into boss_todos only if boss_todos is currently empty
        with self.connect() as conn:
            existing_todos = conn.execute("SELECT COUNT(*) FROM boss_todos").fetchone()[0]
        if existing_todos == 0 and legacy_open_tasks:
            for title, priority in legacy_open_tasks[:5]:
                self.assign_todo(
                    title=title,
                    instruction=f"Review and progress legacy task: {title}",
                    category="general",
                    priority=priority if priority in ("low", "medium", "high", "urgent") else "medium",
                    auto_execute=False,
                )
                imported_todos += 1

        self.set_profile("analyzed_sources", ", ".join(sources_scanned) or "none")
        self.set_profile("last_analyzed_at", utc_now())

        return {
            "boss_db_path": str(self.db_path),
            "sources_scanned": sources_scanned,
            "facts_added": facts_added,
            "imported_todos": imported_todos,
            "prompts_analyzed": len(user_prompts),
        }

    def get_profile(self) -> dict[str, Any]:
        with self.connect() as conn:
            profile_rows = conn.execute("SELECT key, value, updated_at FROM boss_profile ORDER BY key").fetchall()
            fact_rows = conn.execute(
                "SELECT id, category, fact, source_db, confidence, created_at FROM boss_facts ORDER BY id DESC LIMIT 30"
            ).fetchall()
            counts = conn.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN status = 'queued' THEN 1 ELSE 0 END) AS queued,
                    SUM(CASE WHEN status = 'running' THEN 1 ELSE 0 END) AS running,
                    SUM(CASE WHEN status = 'completed' THEN 1 ELSE 0 END) AS completed,
                    SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed
                FROM boss_todos
                """
            ).fetchone()
        return {
            "boss_db_path": str(self.db_path),
            "profile": {r["key"]: r["value"] for r in profile_rows},
            "facts": [dict(r) for r in fact_rows],
            "todo_stats": {
                "total": counts["total"] or 0,
                "queued": counts["queued"] or 0,
                "running": counts["running"] or 0,
                "completed": counts["completed"] or 0,
                "failed": counts["failed"] or 0,
            },
        }

    def assign_todo(
        self,
        title: str,
        instruction: str = "",
        category: str = "general",
        priority: str = "medium",
        auto_execute: bool = True,
    ) -> dict[str, Any]:
        clean_title = title.strip()
        if not clean_title:
            raise ValueError("Todo title cannot be empty.")
        clean_priority = priority if priority in ("low", "medium", "high", "urgent") else "medium"
        now = utc_now()
        with self.connect() as conn:
            cur = conn.execute(
                """
                INSERT INTO boss_todos (title, instruction, category, priority, status, auto_execute, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'queued', ?, ?, ?)
                """,
                (clean_title, instruction.strip() or clean_title, category.strip() or "general", clean_priority, 1 if auto_execute else 0, now, now),
            )
            todo_id = int(cur.lastrowid)
            row = conn.execute("SELECT * FROM boss_todos WHERE id = ?", (todo_id,)).fetchone()
        if self.main_db is not None:
            self.main_db.log_activity("boss.todo.assigned", f"Boss assigned todo #{todo_id}: {clean_title}")
        live_sync.broadcast("boss_todo.updated", dict(row))
        return dict(row)

    def list_todos(self, status: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        sql = "SELECT * FROM boss_todos"
        params: list[Any] = []
        if status:
            sql += " WHERE status = ?"
            params.append(status)
        sql += " ORDER BY CASE status WHEN 'running' THEN 1 WHEN 'queued' THEN 2 WHEN 'failed' THEN 3 ELSE 4 END, id DESC LIMIT ?"
        params.append(limit)
        with self.connect() as conn:
            rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]

    def execute_todo(self, todo_id: int) -> dict[str, Any]:
        """Run a Boss-assigned todo using SARA's live tools/agent and persist the result."""
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM boss_todos WHERE id = ?", (todo_id,)).fetchone()
            if not row:
                raise KeyError(f"Boss todo #{todo_id} not found")
            if row["status"] == "running":
                return dict(row)
            now = utc_now()
            conn.execute(
                "UPDATE boss_todos SET status = 'running', started_at = ?, updated_at = ? WHERE id = ?",
                (now, now, todo_id),
            )

        t0 = time.monotonic()
        command = (row["instruction"] or row["title"]).strip()
        status = "completed"
        output = ""
        try:
            if self.agent is not None:
                direct = None
                try:
                    direct = self.agent._try_direct_command(command, conv_id=0, project_id=None)
                except Exception:
                    direct = None
                if direct is not None:
                    output = (direct[0] or "Task executed.").strip()
                else:
                    res = self.agent.handle_chat(user_message=command, voice_fast_path=True)
                    output = (res.get("reply") or "Task executed.").strip()
            elif self.tool_executor is not None:
                res = self.tool_executor.invoke("get_daily_briefing", {})
                output = f"Executed briefing fallback for '{row['title']}': {res.get('output')}"
            else:
                output = f"Acknowledged and logged Boss todo: {row['title']}"
        except Exception as exc:
            status = "failed"
            output = f"Execution error: {exc}"

        elapsed_ms = int((time.monotonic() - t0) * 1000)
        done_at = utc_now()
        with self.connect() as conn:
            conn.execute(
                """
                UPDATE boss_todos
                SET status = ?, result_summary = ?, completed_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (status, output[:2000], done_at, done_at, todo_id),
            )
            conn.execute(
                "INSERT INTO boss_runs (todo_id, status, output, duration_ms, ran_at) VALUES (?, ?, ?, ?, ?)",
                (todo_id, status, output[:2000], elapsed_ms, done_at),
            )
            updated = dict(conn.execute("SELECT * FROM boss_todos WHERE id = ?", (todo_id,)).fetchone())

        if self.main_db is not None:
            self.main_db.log_activity(
                f"boss.todo.{status}",
                f"Boss todo #{todo_id} ({row['title']}): {status}",
                {"todo_id": todo_id, "duration_ms": elapsed_ms},
            )
        live_sync.broadcast("boss_todo.updated", updated)
        return updated

    def run_pending_todos(self, limit: int = 5) -> list[dict[str, Any]]:
        """Execute queued auto-executable Boss todos concurrently with fast deterministic priority."""
        from concurrent.futures import ThreadPoolExecutor

        with self.connect() as conn:
            rows = conn.execute(
                """
                SELECT id FROM boss_todos
                WHERE status = 'queued' AND auto_execute = 1
                ORDER BY CASE priority WHEN 'urgent' THEN 1 WHEN 'high' THEN 2 WHEN 'medium' THEN 3 ELSE 4 END, id ASC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        todo_ids = [int(r["id"]) for r in rows]
        if not todo_ids:
            return []
        if len(todo_ids) == 1:
            return [self.execute_todo(todo_ids[0])]
        results: list[dict[str, Any]] = []
        with ThreadPoolExecutor(max_workers=min(4, len(todo_ids))) as pool:
            for res in pool.map(self.execute_todo, todo_ids):
                results.append(res)
        return results

    def get_prompt_context(self) -> str:
        """Compact Boss profile & active todos block injected into SARA's system prompt."""
        data = self.get_profile()
        profile = data["profile"]
        facts = data["facts"][:6]
        queued = self.list_todos(status="queued", limit=5)

        lines = [
            f"Boss Profile: Address user as {profile.get('preferred_address', 'Boss')} "
            f"({profile.get('role', 'Owner')}, TZ={profile.get('timezone', 'IST')})."
        ]
        if facts:
            lines.append("Known Boss Facts:\n" + "\n".join(f"- {f['fact']}" for f in facts))
        if queued:
            lines.append(
                "Boss Assigned Todo Queue:\n"
                + "\n".join(f"- Todo #{t['id']} [{t['priority']}]: {t['title']}" for t in queued)
            )
        return "\n".join(lines)
