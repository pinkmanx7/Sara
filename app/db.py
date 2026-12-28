"""SQLite persistence layer with FTS5 full-text search and numpy vector similarity."""

from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

import numpy as np


def utc_now() -> str:
    """Return an ISO-8601 UTC timestamp string."""
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


SCHEMA_SQL = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    slug TEXT NOT NULL UNIQUE,
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active', 'paused', 'completed', 'archived')),
    priority TEXT NOT NULL DEFAULT 'medium' CHECK (priority IN ('low', 'medium', 'high', 'urgent')),
    repo_path TEXT NOT NULL DEFAULT '',
    goals TEXT NOT NULL DEFAULT '',
    deadline TEXT,
    color TEXT NOT NULL DEFAULT '#38bdf8',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'todo' CHECK (status IN ('todo', 'in_progress', 'blocked', 'done')),
    priority TEXT NOT NULL DEFAULT 'medium' CHECK (priority IN ('low', 'medium', 'high', 'urgent')),
    due_at TEXT,
    estimated_mins INTEGER NOT NULL DEFAULT 30,
    tags_json TEXT NOT NULL DEFAULT '[]',
    completed_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);
CREATE INDEX IF NOT EXISTS idx_tasks_project ON tasks(project_id);
CREATE INDEX IF NOT EXISTS idx_tasks_due ON tasks(due_at);

CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
    kind TEXT NOT NULL DEFAULT 'note' CHECK (kind IN ('fact', 'decision', 'note', 'daily_summary')),
    content TEXT NOT NULL,
    tags_json TEXT NOT NULL DEFAULT '[]',
    embedding BLOB,
    embedding_dim INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    content,
    kind,
    content='memories',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, content, kind) VALUES (new.id, new.content, new.kind);
END;

CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content, kind) VALUES ('delete', old.id, old.content, old.kind);
END;

CREATE TRIGGER IF NOT EXISTS memories_au AFTER UPDATE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, content, kind) VALUES ('delete', old.id, old.content, old.kind);
    INSERT INTO memories_fts(rowid, content, kind) VALUES (new.id, new.content, new.kind);
END;

CREATE TABLE IF NOT EXISTS conversations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    project_id INTEGER REFERENCES projects(id) ON DELETE SET NULL,
    title TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    role TEXT NOT NULL CHECK (role IN ('user', 'assistant', 'system', 'tool')),
    content TEXT NOT NULL,
    tool_calls_json TEXT NOT NULL DEFAULT '[]',
    context_used_json TEXT NOT NULL DEFAULT '{}',
    model_used TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, id);

CREATE TABLE IF NOT EXISTS action_proposals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    conversation_id INTEGER REFERENCES conversations(id) ON DELETE SET NULL,
    tool_name TEXT NOT NULL,
    arguments_json TEXT NOT NULL,
    summary TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'approved', 'rejected', 'executed', 'failed')),
    result_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    resolved_at TEXT
);

CREATE TABLE IF NOT EXISTS habits (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    target_cadence TEXT NOT NULL DEFAULT 'daily',
    streak INTEGER NOT NULL DEFAULT 0,
    last_checked_date TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS activity_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type TEXT NOT NULL,
    summary TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS custom_sections (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    slug TEXT NOT NULL UNIQUE,
    icon TEXT NOT NULL DEFAULT '★',
    color TEXT NOT NULL DEFAULT '#38bdf8',
    section_type TEXT NOT NULL DEFAULT 'checklist' CHECK (section_type IN ('checklist', 'notes', 'prompts')),
    description TEXT NOT NULL DEFAULT '',
    sort_order INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS section_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    section_id INTEGER NOT NULL REFERENCES custom_sections(id) ON DELETE CASCADE,
    title TEXT NOT NULL,
    content TEXT NOT NULL DEFAULT '',
    is_done INTEGER NOT NULL DEFAULT 0,
    priority TEXT NOT NULL DEFAULT 'medium' CHECK (priority IN ('low', 'medium', 'high', 'urgent')),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_section_items_sec ON section_items(section_id, id);

CREATE TABLE IF NOT EXISTS reminders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    remind_at TEXT NOT NULL,
    task_id INTEGER REFERENCES tasks(id) ON DELETE SET NULL,
    google_event_id TEXT NOT NULL DEFAULT '',
    email_notify INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'triggered', 'done', 'dismissed')),
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_reminders_status ON reminders(status, remind_at);

CREATE TABLE IF NOT EXISTS phone_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    direction TEXT NOT NULL DEFAULT 'inbound' CHECK (direction IN ('inbound', 'outbound')),
    channel TEXT NOT NULL DEFAULT 'sms' CHECK (channel IN ('sms', 'notification')),
    sender TEXT NOT NULL DEFAULT '',
    phone_number TEXT NOT NULL DEFAULT '',
    app_name TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL DEFAULT '',
    body TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'received' CHECK (status IN ('received', 'queued', 'sent', 'read')),
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_phone_messages_dir ON phone_messages(direction, channel, id);

CREATE TABLE IF NOT EXISTS guild_messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    sender TEXT NOT NULL DEFAULT 'pc' CHECK (sender IN ('pc', 'phone')),
    body TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scheduled_jobs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    command_text TEXT NOT NULL,
    run_at TEXT NOT NULL,
    interval_mins INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'running', 'completed', 'failed')),
    last_run_at TEXT,
    last_result TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_scheduled_jobs_due ON scheduled_jobs(status, run_at);

CREATE TABLE IF NOT EXISTS plane_work_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    remote_id TEXT NOT NULL DEFAULT '',
    sequence_id TEXT NOT NULL DEFAULT '',
    title TEXT NOT NULL,
    description TEXT NOT NULL DEFAULT '',
    category TEXT NOT NULL DEFAULT 'Engineering',
    state TEXT NOT NULL DEFAULT 'todo' CHECK (state IN ('backlog', 'todo', 'in_progress', 'review', 'done', 'cancelled')),
    priority TEXT NOT NULL DEFAULT 'medium' CHECK (priority IN ('urgent', 'high', 'medium', 'low')),
    project_slug TEXT NOT NULL DEFAULT 'SARA',
    labels_json TEXT NOT NULL DEFAULT '[]',
    source TEXT NOT NULL DEFAULT 'local' CHECK (source IN ('local', 'plane_cloud', 'plane_self_hosted')),
    synced_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_plane_work_cat_state ON plane_work_items(category, state, id);

CREATE TABLE IF NOT EXISTS finance_transactions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL DEFAULT 'expense' CHECK (kind IN ('expense', 'income')),
    amount REAL NOT NULL,
    category TEXT NOT NULL DEFAULT 'General',
    description TEXT NOT NULL,
    tx_date TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'manual' CHECK (source IN ('manual', 'csv')),
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_finance_tx_date ON finance_transactions(tx_date, kind, id);

CREATE TABLE IF NOT EXISTS finance_budgets (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL UNIQUE,
    monthly_limit REAL NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS vault_documents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    title TEXT NOT NULL,
    filename TEXT NOT NULL,
    file_type TEXT NOT NULL DEFAULT 'text',
    file_size_bytes INTEGER NOT NULL DEFAULT 0,
    chunk_count INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS vault_chunks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    doc_id INTEGER NOT NULL REFERENCES vault_documents(id) ON DELETE CASCADE,
    chunk_index INTEGER NOT NULL DEFAULT 0,
    content TEXT NOT NULL,
    embedding BLOB,
    embedding_dim INTEGER NOT NULL DEFAULT 0
);

CREATE VIRTUAL TABLE IF NOT EXISTS vault_chunks_fts USING fts5(
    content,
    content='vault_chunks',
    content_rowid='id'
);

CREATE TRIGGER IF NOT EXISTS vault_chunks_ai AFTER INSERT ON vault_chunks BEGIN
    INSERT INTO vault_chunks_fts(rowid, content) VALUES (new.id, new.content);
END;

CREATE TRIGGER IF NOT EXISTS vault_chunks_ad AFTER DELETE ON vault_chunks BEGIN
    INSERT INTO vault_chunks_fts(vault_chunks_fts, rowid, content) VALUES ('delete', old.id, old.content);
END;

CREATE TABLE IF NOT EXISTS voice_commands_trained (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    phrase TEXT NOT NULL UNIQUE,
    intent TEXT NOT NULL DEFAULT 'custom_voice',
    reply_template TEXT NOT NULL,
    ui_action TEXT NOT NULL DEFAULT '',
    hit_count INTEGER NOT NULL DEFAULT 0,
    avg_latency_ms REAL NOT NULL DEFAULT 0.0,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS model_telemetry (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    model TEXT NOT NULL,
    prompt_tokens INTEGER NOT NULL DEFAULT 0,
    eval_tokens INTEGER NOT NULL DEFAULT 0,
    tokens_per_sec REAL NOT NULL DEFAULT 0.0,
    latency_ms REAL NOT NULL DEFAULT 0.0,
    fallback_used INTEGER NOT NULL DEFAULT 0,
    ok INTEGER NOT NULL DEFAULT 1,
    error_msg TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_model_telemetry_created ON model_telemetry(id DESC, model);

CREATE TABLE IF NOT EXISTS llm_evaluations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    model TEXT NOT NULL,
    total INTEGER NOT NULL DEFAULT 0,
    passed INTEGER NOT NULL DEFAULT 0,
    pass_rate REAL NOT NULL DEFAULT 0.0,
    avg_latency_ms REAL NOT NULL DEFAULT 0.0,
    report_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL
);
"""


class Database:
    """Thread-safe lightweight SQLite wrapper with schema initialization and seeding."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._settings_cache: dict[str, str] | None = None
        self._settings_lock = threading.Lock()
        self.init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, check_same_thread=False, timeout=15.0)
        conn.row_factory = sqlite3.Row
        # Perf pragmas: WAL is persistent, but these are per-connection and cheap to set.
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA synchronous = NORMAL;")
        conn.execute("PRAGMA cache_size = -20000;")
        conn.execute("PRAGMA temp_store = MEMORY;")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(SCHEMA_SQL)

    def seed_defaults(self, default_settings: dict[str, str]) -> None:
        """Seed initial runtime settings, starter project, tasks, and habits if empty."""
        self._invalidate_settings_cache()
        now = utc_now()
        with self.connect() as conn:
            for key, value in default_settings.items():
                conn.execute(
                    """
                    INSERT OR IGNORE INTO settings(key, value, updated_at)
                    VALUES (?, ?, ?)
                    """,
                    (key, value, now),
                )

            marker = conn.execute(
                "SELECT value FROM settings WHERE key = 'starter_data_seeded'"
            ).fetchone()
            project_count = conn.execute("SELECT COUNT(*) FROM projects").fetchone()[0]
            if marker is None and project_count > 0:
                # Existing installation: remember that its data is already user-owned.
                conn.execute(
                    "INSERT INTO settings(key, value, updated_at) VALUES (?, '1', ?)",
                    ("starter_data_seeded", now),
                )
            if marker is None and project_count == 0:
                cur = conn.execute(
                    """
                    INSERT INTO projects (name, slug, description, status, priority, repo_path, goals, color, created_at, updated_at)
                    VALUES (?, ?, ?, 'active', 'high', ?, ?, '#38bdf8', ?, ?)
                    """,
                    (
                        "SARA AGENT Core",
                        "sara-agent-core",
                        "Personal local-first AI command center for projects, memory, and daily execution.",
                        str(self.db_path.parent.parent),
                        "Keep local model fast, maintain clean daily focus, automate routine workflows.",
                        now,
                        now,
                    ),
                )
                proj_id = cur.lastrowid
                starter_tasks = [
                    (
                        proj_id,
                        "Pull medium local model in Ollama (qwen2.5:7b)",
                        "Run `ollama pull qwen2.5:7b` and `ollama pull nomic-embed-text` for local reasoning & embeddings.",
                        "todo",
                        "high",
                        20,
                        json.dumps(["ai", "setup"]),
                    ),
                    (
                        proj_id,
                        "Add your active coding & life projects",
                        "Create project entries with repo paths and deadlines so Jarvis can track context automatically.",
                        "todo",
                        "medium",
                        15,
                        json.dumps(["planning"]),
                    ),
                    (
                        None,
                        "Review Morning Briefing & Top 3 Priorities",
                        "Use the Daily Briefing tab or ask Jarvis for today's focus plan.",
                        "in_progress",
                        "medium",
                        10,
                        json.dumps(["daily"]),
                    ),
                ]
                for pid, title, desc, status, prio, mins, tags in starter_tasks:
                    conn.execute(
                        """
                        INSERT INTO tasks (project_id, title, description, status, priority, estimated_mins, tags_json, created_at, updated_at)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (pid, title, desc, status, prio, mins, tags, now, now),
                    )

                conn.execute(
                    """
                    INSERT OR IGNORE INTO habits (name, target_cadence, streak, created_at)
                    VALUES (?, 'daily', 0, ?), (?, 'daily', 0, ?)
                    """,
                    ("Deep Work Block (90m)", now, "Evening Shutdown & Brain Dump", now),
                )

                conn.execute(
                    """
                    INSERT INTO activity_logs (event_type, summary, metadata_json, created_at)
                    VALUES ('system.init', 'J.A.R.V.I.S. workspace initialized', '{}', ?)
                    """,
                    (now,),
                )
                conn.execute(
                    "INSERT INTO settings(key, value, updated_at) VALUES (?, '1', ?)",
                    ("starter_data_seeded", now),
                )

    def log_activity(self, event_type: str, summary: str, metadata: dict[str, Any] | None = None) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO activity_logs (event_type, summary, metadata_json, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (event_type, summary, json.dumps(metadata or {}), utc_now()),
            )

    def _invalidate_settings_cache(self) -> None:
        with self._settings_lock:
            self._settings_cache = None

    def get_settings_map(self) -> dict[str, str]:
        """Return runtime settings, cached after the first read and invalidated on writes."""
        cached = self._settings_cache
        if cached is not None:
            return dict(cached)
        with self.connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
        result = {row["key"]: row["value"] for row in rows}
        with self._settings_lock:
            self._settings_cache = result
        return dict(result)

    def set_setting(self, key: str, value: str) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO settings(key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at
                """,
                (key, value, utc_now()),
            )
        self._invalidate_settings_cache()


def encode_vector(vec: np.ndarray) -> bytes:
    """Serialize a float32 numpy vector to compact bytes."""
    arr = np.asarray(vec, dtype=np.float32)
    return arr.tobytes()


def decode_vector(blob: bytes | None, dim: int) -> np.ndarray | None:
    """Deserialize bytes back into a float32 numpy vector."""
    if not blob or dim <= 0:
        return None
    arr = np.frombuffer(blob, dtype=np.float32)
    if arr.size != dim:
        return None
    return arr
