"""Typed Jarvis tool registry with auto-execution and human-in-the-loop approval gates."""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

import psutil

from app.config import settings
from app.db import Database, utc_now
from app.net import get_client
from app.security import is_safe_workspace_path
from app.services.briefing import build_daily_briefing
from app.services.google_workspace import list_recent_emails, send_gmail
from app.services.memory import MemoryService
from app.services.phone_bridge import push_to_ntfy_if_configured, record_phone_event
from app.services.reminders import create_reminder_record, parse_remind_at


def _slugify(name: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "project"
    return base


OLLAMA_TOOLS_SCHEMA: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "list_projects",
            "description": "List active and paused projects with task counts.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_project",
            "description": "Create a new project to track goals, tasks, and optional local repo path.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "description": {"type": "string"},
                    "priority": {"type": "string", "enum": ["low", "medium", "high", "urgent"]},
                    "goals": {"type": "string"},
                    "deadline": {"type": "string"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_tasks",
            "description": "List tasks filtered optionally by status or project_id.",
            "parameters": {
                "type": "object",
                "properties": {
                    "status": {"type": "string", "enum": ["todo", "in_progress", "blocked", "done"]},
                    "project_id": {"type": "integer"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_task",
            "description": "Create a new task under an optional project_id.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "project_id": {"type": "integer"},
                    "priority": {"type": "string", "enum": ["low", "medium", "high", "urgent"]},
                    "due_at": {"type": "string"},
                    "estimated_mins": {"type": "integer"},
                    "description": {"type": "string"},
                },
                "required": ["title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_task_status",
            "description": "Update an existing task status (todo, in_progress, blocked, done).",
            "parameters": {
                "type": "object",
                "properties": {
                    "task_id": {"type": "integer"},
                    "status": {"type": "string", "enum": ["todo", "in_progress", "blocked", "done"]},
                },
                "required": ["task_id", "status"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "save_memory",
            "description": "Store a long-term fact, decision, or note in Jarvis memory.",
            "parameters": {
                "type": "object",
                "properties": {
                    "content": {"type": "string"},
                    "kind": {"type": "string", "enum": ["fact", "decision", "note"]},
                    "project_id": {"type": "integer"},
                },
                "required": ["content"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_memory",
            "description": "Search stored Jarvis memories semantically and by keyword.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "project_id": {"type": "integer"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_daily_briefing",
            "description": "Get today's daily briefing including top focus tasks, overdue items, and habits.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_system_status",
            "description": "Inspect local CPU, memory, and disk telemetry.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "scan_project_workspace",
            "description": "List top files and TODO markers inside a project's repo_path.",
            "parameters": {
                "type": "object",
                "properties": {"project_id": {"type": "integer"}},
                "required": ["project_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_task",
            "description": "Delete a task permanently (requires user approval).",
            "parameters": {
                "type": "object",
                "properties": {"task_id": {"type": "integer"}},
                "required": ["task_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "archive_project",
            "description": "Archive a project (requires user approval).",
            "parameters": {
                "type": "object",
                "properties": {"project_id": {"type": "integer"}},
                "required": ["project_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_custom_section",
            "description": "Create a new personal custom section for the user's workspace.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "section_type": {"type": "string", "enum": ["checklist", "notes", "prompts"]},
                    "icon": {"type": "string"},
                    "description": {"type": "string"},
                },
                "required": ["name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_section_item",
            "description": "Add an item to a personal custom section by section name or id.",
            "parameters": {
                "type": "object",
                "properties": {
                    "section_name": {"type": "string"},
                    "title": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["section_name", "title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_reminder",
            "description": "Set a reminder for a task or event (syncs to Google Calendar if connected).",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "remind_at": {"type": "string"},
                },
                "required": ["title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_reminders",
            "description": "List upcoming pending reminders.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_emails",
            "description": "Read recent emails from the connected Gmail account.",
            "parameters": {
                "type": "object",
                "properties": {"limit": {"type": "integer"}},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "send_email",
            "description": "Send an email via Gmail (requires user approval).",
            "parameters": {
                "type": "object",
                "properties": {
                    "to": {"type": "string"},
                    "subject": {"type": "string"},
                    "body": {"type": "string"},
                },
                "required": ["to", "subject", "body"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_phone_messages",
            "description": "List synced phone SMS text messages and mobile notifications.",
            "parameters": {
                "type": "object",
                "properties": {"limit": {"type": "integer"}},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "send_phone_notification",
            "description": "Push a notification to the user's connected phone.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "body": {"type": "string"},
                },
                "required": ["body"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "send_sms_message",
            "description": "Queue an outbound SMS text message to the user's phone (requires user approval).",
            "parameters": {
                "type": "object",
                "properties": {
                    "phone_number": {"type": "string"},
                    "body": {"type": "string"},
                },
                "required": ["phone_number", "body"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "convert_currency",
            "description": "Convert an amount from one currency to another using live exchange rates (e.g. USD to INR).",
            "parameters": {
                "type": "object",
                "properties": {
                    "amount": {"type": "number"},
                    "from_currency": {"type": "string"},
                    "to_currency": {"type": "string"},
                },
                "required": ["from_currency", "to_currency"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "schedule_background_job",
            "description": "Schedule a persistent background task or recurring job that runs even when the UI is closed.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "command_text": {"type": "string"},
                    "run_at": {"type": "string"},
                    "interval_mins": {"type": "integer"},
                },
                "required": ["name", "command_text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_boss_profile",
            "description": "Read SARA's dedicated Boss database (profile, learned facts about Boss, and Boss-assigned todos).",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "assign_boss_todo",
            "description": "Assign a work/todo item to SARA's Boss execution queue and optionally run it immediately.",
            "parameters": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "instruction": {"type": "string"},
                    "priority": {"type": "string", "enum": ["low", "medium", "high", "urgent"]},
                    "run_now": {"type": "boolean"},
                },
                "required": ["title"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_linked_phone_details",
            "description": "Fetch the linked Android phone's real hardware details (phone name, model, OS, battery, network, IP) immediately.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "web_search",
            "description": "Search the live web for current news, facts, documentation, or prices.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "max_results": {"type": "integer"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "fetch_url_summary",
            "description": "Fetch and summarize text from a web page URL or YouTube video transcript.",
            "parameters": {
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "git_workspace_status",
            "description": "Inspect local workspace Git branch, modified files, and recent commits.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "open_sara_app",
            "description": "Open or focus the SARA AGENT app window in full screen strictly when Boss says 'SARA' or 'Hey SARA'.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "windows_automation",
            "description": "Level 1 & Level 2 Windows desktop controls using subprocess (open apps), psutil (system monitoring), pathlib (local files), and pyautogui (GUI/media). Never runs unrestricted shell.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {
                        "type": "string",
                        "enum": [
                            "launch_app",
                            "list_apps",
                            "window_control",
                            "type_text",
                            "hotkey",
                            "system_info",
                            "calculate",
                            "create_file",
                            "list_files",
                            "search_files",
                            "read_file",
                            "open_file",
                            "routine",
                            "volume_up",
                            "volume_down",
                            "volume_mute",
                            "volume_unmute",
                            "volume_set",
                            "play_pause",
                            "media_next",
                            "media_prev",
                            "screenshot",
                            "clipboard_get",
                            "clipboard_set",
                        ],
                    },
                    "target": {"type": "string"},
                    "query": {"type": "string"},
                    "content": {"type": "string"},
                    "value": {"type": "integer"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "calculate",
            "description": "Level 1 Automatic: Evaluate an arithmetic calculation safely without invoking shell commands.",
            "parameters": {
                "type": "object",
                "properties": {"expression": {"type": "string"}},
                "required": ["expression"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_local_file",
            "description": "Level 2 Configurable: Create an ordinary local text/document file using pathlib inside approved folders.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string"},
                    "content": {"type": "string"},
                },
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_local_files",
            "description": "Level 3 Explicit Confirmation: Delete files inside an approved local folder via pathlib. Always requires explicit confirmation.",
            "parameters": {
                "type": "object",
                "properties": {
                    "target": {"type": "string"},
                    "recursive": {"type": "boolean"},
                },
                "required": ["target"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "install_software",
            "description": "Level 3 Explicit Confirmation: Install a software package via winget after explicit confirmation.",
            "parameters": {
                "type": "object",
                "properties": {"package": {"type": "string"}},
                "required": ["package"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "purchase_item",
            "description": "Level 3 Explicit Confirmation: Prepare an online purchase request. Always requires explicit confirmation before execution.",
            "parameters": {
                "type": "object",
                "properties": {
                    "item": {"type": "string"},
                    "amount": {"type": "string"},
                },
                "required": ["item"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_admin_powershell",
            "description": "Level 3 Explicit Confirmation ONLY: Run an explicitly approved administrative PowerShell task. Never runs unapproved commands.",
            "parameters": {
                "type": "object",
                "properties": {"command": {"type": "string"}},
                "required": ["command"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delegate_to_agent",
            "description": "Capability #6: Delegate a task to an existing specialist AI agent (boss_brain, code_agent, memory_agent, windows_agent, web_agent, voice_agent, phone_guild).",
            "parameters": {
                "type": "object",
                "properties": {
                    "agent_id": {
                        "type": "string",
                        "enum": ["boss_brain", "code_agent", "memory_agent", "windows_agent", "web_agent", "voice_agent", "phone_guild"],
                    },
                    "instruction": {"type": "string"},
                },
                "required": ["agent_id", "instruction"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "recall_past_conversations",
            "description": "Capability #8: Search previous conversations, project notes, and memories to answer questions about earlier discussions.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "project_id": {"type": "integer"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "plane_work_manager",
            "description": "Manage and auto-categorize Boss works and issues in SARA's Plane Web App bridge / local Plane clone.",
            "parameters": {
                "type": "object",
                "properties": {
                    "action": {"type": "string", "enum": ["list", "create", "categorize", "update_state", "sync"]},
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "category": {"type": "string"},
                    "state": {"type": "string", "enum": ["backlog", "todo", "in_progress", "review", "done", "cancelled"]},
                    "priority": {"type": "string", "enum": ["urgent", "high", "medium", "low"]},
                    "item_id": {"type": "integer"},
                },
                "required": ["action"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "doc_search",
            "description": "Search indexed local documents and PDFs in SARA's zero-cloud semantic document vault.",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                "required": ["query"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "money_basics_advisor",
            "description": "Analyze Boss's 50/30/20 Needs/Wants/Savings split, 6-month emergency fund runway, and SIP compound growth.",
            "parameters": {
                "type": "object",
                "properties": {
                    "monthly_income": {"type": "number"},
                    "sip_monthly": {"type": "number"},
                    "annual_return_pct": {"type": "number"},
                    "years": {"type": "integer"},
                    "current_emergency_fund": {"type": "number"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_online_safety",
            "description": "Scan a URL, SMS/email text, or password pattern locally for phishing, lookalike domains, OTP/UPI scams, or weak hygiene.",
            "parameters": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "message": {"type": "string"},
                    "password": {"type": "string"},
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "model_monitoring_summary",
            "description": "Check live LLM inference latency (p50/p95), tokens/sec throughput, error rate, and VRAM model residency.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "run_security_review",
            "description": "Run live LLM & MCP security review checking prompt-injection guards, secret redaction, Level 3 gates, and path sandboxing.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
]

CONFIRM_REQUIRED_TOOLS = {
    "delete_task",
    "archive_project",
    "send_email",
    "send_sms_message",
    "delete_local_files",
    "install_software",
    "purchase_item",
    "run_admin_powershell",
}

LEVEL1_WIN_ACTIONS = {
    "list_files", "search_files", "read_file", "list_apps",
    "system_info", "diagnostics", "screenshot", "capture_screen",
    "clipboard_get", "calculate", "calc_math",
}
LEVEL2_TOOLS = {
    "open_sara_app", "create_project", "create_task", "update_task",
    "create_reminder", "save_memory", "create_custom_section",
    "add_section_item", "create_local_file", "plane_work_manager",
}
LEVEL3_WIN_ACTIONS = {
    "delete_files", "delete_file", "close_app", "close", "quit_app",
    "install_software", "run_admin_powershell", "run_command", "powershell",
}


def get_tool_permission_level(tool_name: str, args: dict[str, Any] | None = None) -> tuple[int, str]:
    """Classify every action into Level 1 (Automatic), Level 2 (Configurable), or Level 3 (Explicit confirmation)."""
    a = args or {}
    if tool_name in CONFIRM_REQUIRED_TOOLS:
        return 3, "explicit_confirmation"
    if tool_name == "windows_automation":
        act = str(a.get("action") or "").strip().lower()
        if act in LEVEL3_WIN_ACTIONS:
            return 3, "explicit_confirmation"
        if act in LEVEL1_WIN_ACTIONS:
            return 1, "automatic"
        return 2, "configurable"
    if tool_name in LEVEL2_TOOLS:
        return 2, "configurable"
    return 1, "automatic"


class ToolExecutor:
    """Enforces 3-tier Windows & Agent permissions: Level 1 Automatic, Level 2 Configurable, Level 3 Explicit."""

    def __init__(
        self,
        db: Database,
        memory_service: MemoryService,
        boss_brain: Any = None,
        agents_hub: Any = None,
    ) -> None:
        self.db = db
        self.memory_service = memory_service
        self.boss_brain = boss_brain
        self.agents_hub = agents_hub

    def invoke(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        conversation_id: int | None = None,
        bypass_approval: bool = False,
    ) -> dict[str, Any]:
        level, policy_kind = get_tool_permission_level(tool_name, arguments)
        l2_mode = self.db.get_settings_map().get("permission_level2_mode", "auto")
        needs_confirm = (level == 3) or (level == 2 and l2_mode == "confirm")

        if needs_confirm and not bypass_approval:
            summary = self._describe_proposal(tool_name, arguments)
            now = utc_now()
            with self.db.connect() as conn:
                cur = conn.execute(
                    """
                    INSERT INTO action_proposals (conversation_id, tool_name, arguments_json, summary, status, created_at)
                    VALUES (?, ?, ?, ?, 'pending', ?)
                    """,
                    (conversation_id, tool_name, json.dumps(arguments), summary, now),
                )
                proposal_id = cur.lastrowid
            self.db.log_activity(
                "approval.requested",
                f"[Level {level}] {summary}",
                {"proposal_id": proposal_id, "tool": tool_name, "permission_level": level},
            )
            prompt_msg = (
                f"This operation could permanently delete files ({summary}). Please confirm the exact folder and action (Approval #{proposal_id})."
                if tool_name == "delete_local_files"
                else f"Level {level} explicit confirmation required (#{proposal_id}): {summary}"
            )
            return {
                "tool_name": tool_name,
                "permission_level": level,
                "policy": policy_kind,
                "ok": True,
                "requires_approval": True,
                "proposal_id": proposal_id,
                "output": {
                    "message": prompt_msg,
                    "proposal_id": proposal_id,
                },
            }

        try:
            output = self._dispatch(tool_name, arguments, bypass_approval=bypass_approval)
            return {
                "tool_name": tool_name,
                "permission_level": level,
                "policy": policy_kind,
                "ok": True,
                "requires_approval": False,
                "output": output,
            }
        except Exception as exc:
            return {
                "tool_name": tool_name,
                "permission_level": level,
                "policy": policy_kind,
                "ok": False,
                "requires_approval": False,
                "output": {"error": str(exc)},
            }

    def resolve_proposal(self, proposal_id: int, approve: bool) -> dict[str, Any]:
        with self.db.connect() as conn:
            row = conn.execute("SELECT * FROM action_proposals WHERE id = ?", (proposal_id,)).fetchone()
            if not row:
                raise KeyError(f"Proposal {proposal_id} not found")
            if row["status"] != "pending":
                return {
                    "id": row["id"],
                    "status": row["status"],
                    "tool_name": row["tool_name"],
                    "summary": row["summary"],
                    "result": json.loads(row["result_json"] or "{}"),
                }

        now = utc_now()
        if not approve:
            with self.db.connect() as conn:
                cur = conn.execute(
                    "UPDATE action_proposals SET status = 'rejected', resolved_at = ? WHERE id = ? AND status = 'pending'",
                    (now, proposal_id),
                )
                if cur.rowcount == 0:
                    current = conn.execute(
                        "SELECT status, tool_name, summary, result_json FROM action_proposals WHERE id = ?",
                        (proposal_id,),
                    ).fetchone()
                    return {
                        "id": proposal_id,
                        "status": current["status"],
                        "tool_name": current["tool_name"],
                        "summary": current["summary"],
                        "result": json.loads(current["result_json"] or "{}"),
                    }
            self.db.log_activity("approval.rejected", f"Rejected proposal #{proposal_id}: {row['summary']}")
            return {"id": proposal_id, "status": "rejected", "tool_name": row["tool_name"], "summary": row["summary"], "result": {}}

        # Atomically claim the proposal so two concurrent approvals cannot both
        # execute a destructive action (email/SMS/task deletion).
        with self.db.connect() as conn:
            cur = conn.execute(
                "UPDATE action_proposals SET status = 'approved' WHERE id = ? AND status = 'pending'",
                (proposal_id,),
            )
            if cur.rowcount == 0:
                current = conn.execute(
                    "SELECT status, tool_name, summary, result_json FROM action_proposals WHERE id = ?",
                    (proposal_id,),
                ).fetchone()
                return {
                    "id": proposal_id,
                    "status": current["status"],
                    "tool_name": current["tool_name"],
                    "summary": current["summary"],
                    "result": json.loads(current["result_json"] or "{}"),
                }

        args = json.loads(row["arguments_json"] or "{}")
        exec_res = self.invoke(row["tool_name"], args, bypass_approval=True)
        final_status = "executed" if exec_res["ok"] else "failed"
        with self.db.connect() as conn:
            conn.execute(
                """
                UPDATE action_proposals
                SET status = ?, result_json = ?, resolved_at = ?
                WHERE id = ?
                """,
                (final_status, json.dumps(exec_res["output"]), now, proposal_id),
            )
        self.db.log_activity(f"approval.{final_status}", f"Approved & {final_status} #{proposal_id}: {row['summary']}")
        return {
            "id": proposal_id,
            "status": final_status,
            "tool_name": row["tool_name"],
            "summary": row["summary"],
            "result": exec_res["output"],
        }

    def _dispatch(self, tool_name: str, args: dict[str, Any], bypass_approval: bool = False) -> Any:
        if tool_name == "list_projects":
            with self.db.connect() as conn:
                rows = conn.execute(
                    """
                    SELECT p.id, p.name, p.status, p.priority, p.deadline, p.repo_path,
                           COUNT(t.id) AS total_tasks,
                           SUM(CASE WHEN t.status = 'done' THEN 1 ELSE 0 END) AS done_tasks
                    FROM projects p
                    LEFT JOIN tasks t ON t.project_id = p.id
                    WHERE p.status != 'archived'
                    GROUP BY p.id
                    ORDER BY p.id DESC
                    """
                ).fetchall()
            return [dict(r) for r in rows]

        if tool_name == "create_project":
            name = str(args["name"]).strip()
            now = utc_now()
            slug = _slugify(name)
            with self.db.connect() as conn:
                existing = conn.execute("SELECT id FROM projects WHERE slug = ?", (slug,)).fetchone()
                if existing:
                    slug = f"{slug}-{int(os.getpid()) % 1000}-{len(name)}"
                cur = conn.execute(
                    """
                    INSERT INTO projects (name, slug, description, status, priority, goals, deadline, created_at, updated_at)
                    VALUES (?, ?, ?, 'active', ?, ?, ?, ?, ?)
                    """,
                    (
                        name,
                        slug,
                        args.get("description", ""),
                        args.get("priority", "medium"),
                        args.get("goals", ""),
                        args.get("deadline"),
                        now,
                        now,
                    ),
                )
                pid = cur.lastrowid
            self.db.log_activity("project.created", f"Created project '{name}'", {"project_id": pid})
            return {"id": pid, "name": name, "status": "active"}

        if tool_name == "list_tasks":
            sql = """
                SELECT t.id, t.title, t.status, t.priority, t.due_at, t.estimated_mins,
                       t.project_id, p.name AS project_name
                FROM tasks t LEFT JOIN projects p ON p.id = t.project_id
                WHERE 1=1
            """
            params: list[Any] = []
            if args.get("status"):
                sql += " AND t.status = ?"
                params.append(args["status"])
            if args.get("project_id") is not None:
                sql += " AND t.project_id = ?"
                params.append(int(args["project_id"]))
            sql += " ORDER BY CASE t.priority WHEN 'urgent' THEN 1 WHEN 'high' THEN 2 WHEN 'medium' THEN 3 ELSE 4 END, t.id DESC LIMIT 30"
            with self.db.connect() as conn:
                rows = conn.execute(sql, params).fetchall()
            return [dict(r) for r in rows]

        if tool_name == "create_task":
            title = str(args["title"]).strip()
            now = utc_now()
            project_id = args.get("project_id")
            with self.db.connect() as conn:
                cur = conn.execute(
                    """
                    INSERT INTO tasks (project_id, title, description, status, priority, due_at, estimated_mins, tags_json, created_at, updated_at)
                    VALUES (?, ?, ?, 'todo', ?, ?, ?, '[]', ?, ?)
                    """,
                    (
                        int(project_id) if project_id is not None else None,
                        title,
                        args.get("description", ""),
                        args.get("priority", "medium"),
                        args.get("due_at"),
                        int(args.get("estimated_mins", 30)),
                        now,
                        now,
                    ),
                )
                tid = cur.lastrowid
            self.db.log_activity("task.created", f"Created task '{title}'", {"task_id": tid})
            return {"id": tid, "title": title, "status": "todo", "undo": {"kind": "delete_task", "target": str(tid)}}

        if tool_name == "update_task_status":
            task_id = int(args["task_id"])
            status = str(args["status"])
            now = utc_now()
            completed_at = now if status == "done" else None
            with self.db.connect() as conn:
                cur = conn.execute(
                    "UPDATE tasks SET status = ?, completed_at = ?, updated_at = ? WHERE id = ?",
                    (status, completed_at, now, task_id),
                )
                if cur.rowcount == 0:
                    raise KeyError(f"Task #{task_id} not found")
            self.db.log_activity("task.updated", f"Task #{task_id} -> {status}")
            return {"id": task_id, "status": status}

        if tool_name == "save_memory":
            return self.memory_service.add_memory(
                content=str(args["content"]),
                kind=str(args.get("kind", "note")),
                project_id=int(args["project_id"]) if args.get("project_id") is not None else None,
            )

        if tool_name == "search_memory":
            return self.memory_service.search(
                query=str(args["query"]),
                project_id=int(args["project_id"]) if args.get("project_id") is not None else None,
            )

        if tool_name == "get_daily_briefing":
            return build_daily_briefing(self.db)

        if tool_name == "get_system_status":
            mem = psutil.virtual_memory()
            disk = psutil.disk_usage(str(self.db.db_path.anchor or "/"))
            return {
                "cpu_percent": psutil.cpu_percent(interval=0.1),
                "memory_used_gb": round(mem.used / (1024**3), 2),
                "memory_total_gb": round(mem.total / (1024**3), 2),
                "memory_percent": mem.percent,
                "disk_free_gb": round(disk.free / (1024**3), 2),
                "disk_percent": disk.percent,
            }

        if tool_name == "scan_project_workspace":
            pid = int(args["project_id"])
            with self.db.connect() as conn:
                proj = conn.execute("SELECT name, repo_path FROM projects WHERE id = ?", (pid,)).fetchone()
            if not proj:
                raise KeyError(f"Project #{pid} not found")
            repo_path = (proj["repo_path"] or "").strip()
            if not repo_path:
                return {"project": proj["name"], "error": "No repo_path configured for this project."}
            root = Path(repo_path).resolve()
            configured = (self.db.get_settings_map().get("workspace_root") or "").strip()
            strict_root = settings.workspace_sandbox_enabled or (
                bool(configured) and configured != str(settings.workspace_root)
            )
            sandbox = Path(configured or settings.workspace_root) if strict_root else None
            if not is_safe_workspace_path(root, sandbox):
                return {"project": proj["name"], "error": f"Blocked or invalid workspace path: {root}"}
            files: list[str] = []
            todos: list[str] = []
            skip_dirs = {".git", "node_modules", "__pycache__", ".venv", "venv", "data"}
            for current_root, dirs, filenames in os.walk(root):
                dirs[:] = [d for d in dirs if d not in skip_dirs]
                for fname in filenames:
                    full = Path(current_root) / fname
                    rel = str(full.relative_to(root))
                    files.append(rel)
                    if full.suffix in {".py", ".ts", ".tsx", ".js", ".md"} and len(todos) < 15:
                        try:
                            text = full.read_text(encoding="utf-8", errors="ignore")
                            for idx, line in enumerate(text.splitlines(), start=1):
                                if "TODO" in line or "FIXME" in line:
                                    todos.append(f"{rel}:{idx}: {line.strip()[:120]}")
                                    if len(todos) >= 15:
                                        break
                        except OSError:
                            pass
                    if len(files) >= 60:
                        break
                if len(files) >= 60:
                    break
            return {"project": proj["name"], "root": str(root), "files": files, "todos": todos}

        if tool_name == "delete_task":
            task_id = int(args["task_id"])
            with self.db.connect() as conn:
                cur = conn.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
                if cur.rowcount == 0:
                    raise KeyError(f"Task #{task_id} not found")
            return {"deleted_task_id": task_id}

        if tool_name == "archive_project":
            pid = int(args["project_id"])
            with self.db.connect() as conn:
                cur = conn.execute(
                    "UPDATE projects SET status = 'archived', updated_at = ? WHERE id = ?",
                    (utc_now(), pid),
                )
                if cur.rowcount == 0:
                    raise KeyError(f"Project #{pid} not found")
            return {"archived_project_id": pid}

        if tool_name == "create_custom_section":
            name = str(args["name"]).strip()
            now = utc_now()
            slug = _slugify(name)
            with self.db.connect() as conn:
                if conn.execute("SELECT 1 FROM custom_sections WHERE slug = ?", (slug,)).fetchone():
                    slug = f"{slug}-{len(name)}"
                cur = conn.execute(
                    """
                    INSERT INTO custom_sections (name, slug, icon, color, section_type, description, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        name,
                        slug,
                        args.get("icon", "★"),
                        args.get("color") or "#38bdf8",
                        args.get("section_type", "checklist"),
                        args.get("description", ""),
                        now,
                        now,
                    ),
                )
                sid = cur.lastrowid
            self.db.log_activity("section.created", f"Created personal section '{name}'")
            return {"id": sid, "name": name}

        if tool_name == "add_section_item":
            sec_name = str(args["section_name"]).strip()
            title = str(args["title"]).strip()
            now = utc_now()
            with self.db.connect() as conn:
                sec = conn.execute(
                    "SELECT id, name FROM custom_sections WHERE LOWER(name) = ? LIMIT 1",
                    (sec_name.lower(),),
                ).fetchone()
                if not sec:
                    raise KeyError(f"Custom section '{sec_name}' not found")
                cur = conn.execute(
                    """
                    INSERT INTO section_items (section_id, title, content, is_done, priority, created_at, updated_at)
                    VALUES (?, ?, ?, 0, 'medium', ?, ?)
                    """,
                    (sec["id"], title, str(args.get("content", "")), now, now),
                )
                item_id = cur.lastrowid
            return {"id": item_id, "section_id": sec["id"], "section_name": sec["name"], "title": title}

        if tool_name == "create_reminder":
            title = str(args["title"]).strip()
            remind_at = parse_remind_at(title, explicit_iso=args.get("remind_at"))
            rec = create_reminder_record(self.db, title, remind_at)
            if isinstance(rec, dict) and rec.get("id"):
                rec["undo"] = {"kind": "delete_reminder", "target": str(rec["id"])}
            return rec

        if tool_name == "list_reminders":
            with self.db.connect() as conn:
                rows = conn.execute(
                    "SELECT id, title, remind_at, google_event_id, status FROM reminders WHERE status = 'pending' ORDER BY remind_at ASC LIMIT 20"
                ).fetchall()
            return [dict(r) for r in rows]

        if tool_name == "list_emails":
            return list_recent_emails(limit=int(args.get("limit", 6)))

        if tool_name == "send_email":
            return send_gmail(str(args["to"]), str(args["subject"]), str(args["body"]))

        if tool_name == "list_phone_messages":
            limit = int(args.get("limit", 10))
            with self.db.connect() as conn:
                rows = conn.execute(
                    "SELECT id, direction, channel, sender, phone_number, title, body, status, created_at FROM phone_messages ORDER BY id DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [dict(r) for r in rows]

        if tool_name == "send_phone_notification":
            title = str(args.get("title", "SARA AGENT"))
            body = str(args["body"])
            ntfy_ok = push_to_ntfy_if_configured(self.db, title, body)
            item = record_phone_event(
                self.db,
                direction="outbound",
                channel="notification",
                body=body,
                title=title,
                status="sent" if ntfy_ok else "queued",
            )
            item["ntfy_pushed"] = ntfy_ok
            return item

        if tool_name == "send_sms_message":
            return record_phone_event(
                self.db,
                direction="outbound",
                channel="sms",
                body=str(args["body"]),
                phone_number=str(args["phone_number"]),
                status="queued",
            )

        if tool_name == "convert_currency":
            amount = float(args.get("amount", 1.0))
            src = str(args["from_currency"]).strip().upper()
            dst = str(args["to_currency"]).strip().upper()
            resp = get_client().get(f"https://open.er-api.com/v6/latest/{src}", timeout=5.0)
            resp.raise_for_status()
            data = resp.json()
            rates = data.get("rates") or {}
            if dst not in rates:
                raise ValueError(f"Unsupported currency code: {dst}")
            rate = float(rates[dst])
            return {
                "amount": amount,
                "from": src,
                "to": dst,
                "rate": round(rate, 4),
                "converted": round(amount * rate, 2),
                "updated_utc": data.get("time_last_update_utc", ""),
            }

        if tool_name == "schedule_background_job":
            name = str(args["name"]).strip()
            cmd = str(args["command_text"]).strip()
            run_at = parse_remind_at(cmd, explicit_iso=args.get("run_at"))
            interval = int(args.get("interval_mins", 0))
            with self.db.connect() as conn:
                cur = conn.execute(
                    """
                    INSERT INTO scheduled_jobs (name, command_text, run_at, interval_mins, status, created_at)
                    VALUES (?, ?, ?, ?, 'pending', ?)
                    """,
                    (name, cmd, run_at, interval, utc_now()),
                )
                jid = cur.lastrowid
            self.db.log_activity("job.scheduled", f"Scheduled background job '{name}' for {run_at}")
            return {"id": jid, "name": name, "run_at": run_at, "interval_mins": interval, "status": "pending"}

        if tool_name == "get_boss_profile":
            if self.boss_brain is None:
                return {"error": "Boss brain database is not initialized."}
            return {
                "profile": self.boss_brain.get_profile(),
                "todos": self.boss_brain.list_todos(limit=10),
            }

        if tool_name == "assign_boss_todo":
            if self.boss_brain is None:
                return {"error": "Boss brain database is not initialized."}
            todo = self.boss_brain.assign_todo(
                title=str(args["title"]),
                instruction=str(args.get("instruction", "")),
                priority=str(args.get("priority", "medium")),
                auto_execute=True,
            )
            if args.get("run_now"):
                todo = self.boss_brain.execute_todo(int(todo["id"]))
            return todo

        if tool_name == "get_linked_phone_details":
            import json, time
            from app.services.live_sync import live_sync

            connected = live_sync.phone_count() > 0
            if connected:
                prev_ts = live_sync.get_phone_device().get("updated_at")
                live_sync.broadcast("phone.request_device", {"requested_at": utc_now()})
                for _ in range(12):
                    time.sleep(0.1)
                    cur = live_sync.get_phone_device()
                    if cur.get("updated_at") and cur.get("updated_at") != prev_ts:
                        break
            dev = live_sync.get_phone_device()
            if not dev:
                raw = self.db.get_settings_map().get("last_phone_device_json")
                if raw:
                    try:
                        dev = json.loads(raw)
                    except Exception:
                        dev = {}
            return {
                "phone_connected": connected,
                "phone_device": dev or {"status": "No phone has reported hardware details yet."},
            }

        if tool_name == "web_search":
            query = str(args["query"]).strip()
            max_res = min(max(int(args.get("max_results", 5)), 1), 10)
            try:
                from ddgs import DDGS
                results = []
                with DDGS() as ddgs:
                    for item in ddgs.text(query, max_results=max_res):
                        results.append(
                            {
                                "title": item.get("title", ""),
                                "url": item.get("href", ""),
                                "snippet": item.get("body", ""),
                            }
                        )
                return {"query": query, "results": results}
            except Exception as exc:
                return {"query": query, "results": [], "error": str(exc)}

        if tool_name == "fetch_url_summary":
            url = str(args["url"]).strip()
            if not url.startswith(("http://", "https://")):
                raise ValueError("URL must start with http:// or https://")
            if "youtube.com/watch" in url or "youtu.be/" in url:
                try:
                    import re
                    from youtube_transcript_api import YouTubeTranscriptApi
                    m = re.search(r"(?:v=|youtu\.be/)([A-Za-z0-9_-]{6,})", url)
                    if m:
                        vid = m.group(1)
                        transcript = YouTubeTranscriptApi().fetch(vid)
                        text = " ".join(seg.text for seg in transcript)[:2500]
                        return {"url": url, "type": "youtube_transcript", "excerpt": text}
                except Exception:
                    pass
            resp = get_client().get(url, timeout=8.0)
            resp.raise_for_status()
            from bs4 import BeautifulSoup
            soup = BeautifulSoup(resp.text, "html.parser")
            for tag in soup(["script", "style", "noscript"]):
                tag.decompose()
            title = soup.title.get_text(strip=True) if soup.title else url
            text = " ".join(soup.get_text(" ", strip=True).split())[:2500]
            return {"url": url, "title": title, "excerpt": text}

        if tool_name == "git_workspace_status":
            import shutil, subprocess, sys
            from app.config import BASE_DIR
            no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0
            git_bin = shutil.which("git") or r"C:\Program Files\Git\cmd\git.exe"
            if not Path(git_bin).exists():
                alt = r"C:\Users\hogri\AppData\Local\github-copilot-git-2.56.0-2\cmd\git.exe"
                git_bin = alt if Path(alt).exists() else "git"
            try:
                branch = subprocess.check_output([git_bin, "rev-parse", "--abbrev-ref", "HEAD"], cwd=str(BASE_DIR), text=True, timeout=4, creationflags=no_win).strip()
                status = subprocess.check_output([git_bin, "status", "--short"], cwd=str(BASE_DIR), text=True, timeout=4, creationflags=no_win).strip()
                commits = subprocess.check_output([git_bin, "log", "--oneline", "-n", "5"], cwd=str(BASE_DIR), text=True, timeout=4, creationflags=no_win).strip()
                return {
                    "branch": branch,
                    "changed_files": [line for line in status.splitlines() if line.strip()][:20],
                    "recent_commits": commits.splitlines(),
                }
            except Exception as exc:
                return {"error": str(exc)}

        if tool_name == "open_sara_app":
            from app.services.wake_word import open_sara_app
            from app.config import settings as cfg

            res = open_sara_app(f"http://127.0.0.1:{cfg.port}", fullscreen=False)
            self.db.log_activity("app.opened", "Opened SARA AGENT fullscreen desktop window via voice command")
            return res

        if tool_name == "windows_automation":
            from app.services.windows_auto import run_windows_automation

            action = str(args.get("action", "")).strip()
            target = str(
                args.get("target")
                or args.get("app")
                or args.get("path")
                or args.get("file")
                or args.get("routine")
                or args.get("query")
                or (args.get("content") if action not in ("type_text", "write_file") else "")
                or ""
            ).strip()
            query = str(args.get("query", "")).strip()
            val = args.get("value")
            res = run_windows_automation(
                action=action,
                target=target,
                value=int(val) if val is not None else None,
                query=query,
                content=str(args.get("content") or ""),
            )
            self.db.log_activity("windows.automation", f"Windows control: {action} {target or query}".strip())
            return res

        if tool_name == "calculate":
            from app.services.windows_auto import calculate_expression

            return calculate_expression(str(args.get("expression") or ""))

        if tool_name == "create_local_file":
            from app.services.windows_auto import create_local_file

            res = create_local_file(str(args.get("target") or ""), content=str(args.get("content") or ""))
            self.db.log_activity("file.created", f"Created local file: {args.get('target')}")
            if isinstance(res, dict) and res.get("ok") and res.get("path"):
                res["undo"] = {"kind": "delete_file", "target": str(res["path"])}
            return res

        if tool_name == "delete_local_files":
            from app.services.windows_auto import delete_local_files

            res = delete_local_files(
                str(args.get("target") or ""),
                recursive=bool(args.get("recursive", False)),
                confirm_explicit=bypass_approval,
            )
            self.db.log_activity("file.deleted", f"Deleted local files in {args.get('target')}")
            return res

        if tool_name == "install_software":
            from app.services.windows_auto import install_software

            return install_software(str(args.get("package") or ""), confirm_explicit=bypass_approval)

        if tool_name == "purchase_item":
            if not bypass_approval:
                return {"ok": False, "requires_confirmation": True, "error": "Purchases require Level 3 confirmation."}
            item = str(args.get("item") or "").strip()
            amount = str(args.get("amount") or "unspecified").strip()
            self.db.log_activity("purchase.approved", f"Approved purchase request: {item} ({amount})")
            return {"ok": True, "item": item, "amount": amount, "status": f"Purchase request confirmed for {item}"}

        if tool_name == "run_admin_powershell":
            from app.services.windows_auto import run_admin_powershell

            res = run_admin_powershell(str(args.get("command") or ""), confirm_explicit=bypass_approval)
            self.db.log_activity("powershell.admin", f"Approved admin PowerShell: {str(args.get('command') or '')[:80]}")
            return res

        if tool_name == "delegate_to_agent":
            aid = str(args.get("agent_id") or "boss_brain").strip().lower()
            inst = str(args.get("instruction") or "").strip()
            if not inst:
                return {"ok": False, "error": "instruction is required"}
            if self.agents_hub is not None:
                return self.agents_hub.dispatch(aid, inst)
            if aid == "memory_agent":
                return {"agent": aid, "memories": self.memory_service.search(inst, limit=5)}
            if aid == "boss_brain" and self.boss_brain is not None:
                todo = self.boss_brain.assign_todo(title=inst[:120], instruction=inst, category="delegated", priority="high")
                return {"agent": aid, "todo": self.boss_brain.execute_todo(int(todo["id"]))}
            return {"agent": aid, "status": "queued", "instruction": inst}

        if tool_name == "recall_past_conversations":
            q = str(args.get("query") or "").strip()
            pid = int(args["project_id"]) if args.get("project_id") is not None else None
            convs = self.memory_service.search_past_conversations(q, project_id=pid, limit=5)
            mems = self.memory_service.search(q, project_id=pid, limit=5)
            return {"query": q, "conversation_matches": convs, "memory_matches": mems}

        if tool_name == "plane_work_manager":
            from app.services.plane_bridge import (
                auto_categorize_all,
                create_work_item,
                get_plane_status,
                list_work_items,
                sync_with_plane_api,
                update_work_item,
            )

            act = str(args.get("action") or "list").strip().lower()
            if act == "create":
                return create_work_item(
                    self.db,
                    title=str(args.get("title") or "Untitled Work"),
                    description=str(args.get("description") or ""),
                    category=str(args.get("category") or ""),
                    state=str(args.get("state") or "todo"),
                    priority=str(args.get("priority") or ""),
                )
            if act == "categorize":
                return auto_categorize_all(self.db)
            if act == "update_state":
                return update_work_item(
                    self.db,
                    item_id=int(args.get("item_id") or 0),
                    state=args.get("state"),
                    category=args.get("category"),
                    priority=args.get("priority"),
                )
            if act == "sync":
                return sync_with_plane_api(self.db)
            return {
                "status": get_plane_status(self.db),
                "works": list_work_items(self.db, category=args.get("category"), state=args.get("state")),
            }

        if tool_name == "doc_search":
            from app.services.doc_vault import search_documents

            q = str(args.get("query") or "").strip()
            lim = int(args.get("limit") or 5)
            return {"query": q, "results": search_documents(self.db, q, limit=lim)}

        if tool_name == "money_basics_advisor":
            from app.services.finance import compute_money_basics_plan

            return compute_money_basics_plan(
                self.db,
                monthly_income=args.get("monthly_income"),
                sip_monthly=float(args.get("sip_monthly") or 5000.0),
                annual_return_pct=float(args.get("annual_return_pct") or 12.0),
                years=int(args.get("years") or 5),
                current_emergency_fund=float(args.get("current_emergency_fund") or 0.0),
            )

        if tool_name == "check_online_safety":
            from app.services.online_safety import check_password_hygiene, inspect_message_safety, inspect_url_safety

            if args.get("password"):
                return check_password_hygiene(str(args.get("password") or ""))
            if args.get("message"):
                return inspect_message_safety(str(args.get("message") or ""))
            if args.get("url"):
                return inspect_url_safety(str(args.get("url") or ""))
            return {"ok": False, "error": "Provide url, message, or password to inspect"}

        if tool_name == "model_monitoring_summary":
            from app.services.model_monitoring import get_model_monitoring_summary

            return get_model_monitoring_summary(self.db)

        if tool_name == "run_security_review":
            from app.security import run_llm_security_review

            return run_llm_security_review(self.db, self)

        raise ValueError(f"Unknown tool: {tool_name}")

    @staticmethod
    def _describe_proposal(tool_name: str, args: dict[str, Any]) -> str:
        if tool_name == "delete_task":
            return f"Permanently delete task #{args.get('task_id')}"
        if tool_name == "archive_project":
            return f"Archive project #{args.get('project_id')}"
        if tool_name == "delete_local_files":
            return f"Delete files in local folder '{args.get('target')}'"
        if tool_name == "install_software":
            return f"Install software package '{args.get('package')}'"
        if tool_name == "purchase_item":
            return f"Authorize purchase of '{args.get('item')}' ({args.get('amount', 'unspecified')})"
        if tool_name == "run_admin_powershell":
            return f"Run administrative PowerShell command: {str(args.get('command') or '')[:100]}"
        if tool_name == "windows_automation":
            return f"Windows Level {get_tool_permission_level(tool_name, args)[0]} action: {args.get('action')} '{args.get('target', '')}'"
        return f"Execute {tool_name} with {args}"
