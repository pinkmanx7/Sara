"""Phase 4+: Trained Multi-Agent Orchestrator Hub linking Voice, Boss Brain, Memory, Windows, Code, Web & Phone."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


AGENT_SPECIALIZATIONS: dict[str, dict[str, Any]] = {
    "voice_agent": {
        "name": "Voice & Wake Agent",
        "role": "Bilingual voice co-pilot (English & Tamil), strict Hey SARA wake control, and fast concise spoken replies.",
        "preferred_tools": ["open_sara_app", "windows_automation", "calculate"],
        "directive": (
            "[SPECIALIST: VOICE_AGENT] Optimize for crisp 1-2 sentence spoken clarity, "
            "bilingual English/Tamil fluency, strict Hey SARA app opening via open_sara_app, "
            "and instant execution without markdown tables."
        ),
    },
    "boss_brain": {
        "name": "Boss Brain & Scheduler",
        "role": "Proactive personal planner, priority task queue, calendar reminders, and autonomous background scheduler.",
        "preferred_tools": ["assign_boss_todo", "create_task", "create_reminder", "schedule_background_job"],
        "directive": (
            "[SPECIALIST: BOSS_BRAIN] Prioritize Boss's schedule, convert instructions into concrete tasks, "
            "reminders, or persistent background jobs, and report actionable next steps."
        ),
    },
    "memory_agent": {
        "name": "Long-Term Memory Vault",
        "role": "Hybrid FTS5 + vector recall, habit learning, and semantic context consolidation.",
        "preferred_tools": ["save_memory", "search_memory"],
        "directive": (
            "[SPECIALIST: MEMORY_AGENT] Retrieve relevant saved preferences/facts accurately via search_memory "
            "and store durable insights cleanly via save_memory."
        ),
    },
    "windows_agent": {
        "name": "Windows Automation Agent",
        "role": "3-tier permission-gated local Windows controller (apps, system telemetry, controlled files, admin confirmation).",
        "preferred_tools": ["windows_automation", "calculate", "create_local_file", "delete_local_files", "install_software", "run_admin_powershell"],
        "directive": (
            "[SPECIALIST: WINDOWS_AGENT] Execute Level 1/2 local automation cleanly (launch_app, system_info, volume, files) "
            "and ALWAYS require explicit Level 3 confirmation for destructive deletes, installs, emails, purchases, or admin PowerShell."
        ),
    },
    "code_agent": {
        "name": "Workspace Code Agent",
        "role": "Repository analysis, bug triage, git telemetry, and local workspace test verification.",
        "preferred_tools": ["scan_project_workspace", "git_workspace_status", "windows_automation"],
        "directive": (
            "[SPECIALIST: CODE_AGENT] Inspect code, git workspace status, and run deterministic workspace checks concisely."
        ),
    },
    "web_agent": {
        "name": "Live Web & Currency Agent",
        "role": "Real-time web search, URL summarization, and live FX currency conversion (e.g. USD to INR).",
        "preferred_tools": ["web_search", "convert_currency"],
        "directive": (
            "[SPECIALIST: WEB_AGENT] Fetch fresh live data via web_search or convert_currency with exact numerical citations."
        ),
    },
    "phone_guild": {
        "name": "Android & Guild Link Agent",
        "role": "Live WebSocket/Termux bridge, phone hardware telemetry, SMS/notification triage, and Guild commands.",
        "preferred_tools": ["get_linked_phone_details", "list_phone_messages", "send_phone_notification", "send_sms_message"],
        "directive": (
            "[SPECIALIST: PHONE_GUILD] Bridge PC and Android phone securely; surface live device metrics and push notifications."
        ),
    },
    "finance_agent": {
        "name": "Personal Finance & Budget Agent",
        "role": "Expenses, income ledger, CSV import, budget alerts, and Plane/cost analytics.",
        "preferred_tools": ["calculate", "convert_currency"],
        "directive": (
            "[SPECIALIST: FINANCE_AGENT] Summarize spending, categorize transactions cleanly, calculate budgets accurately, "
            "and never trigger external money transfers automatically."
        ),
    },
}


class AgentsHub:
    """Inspects, trains, and dispatches tasks across all connected SARA/JARVIS specialist agents."""

    def __init__(
        self,
        db: Any,
        memory_service: Any,
        boss_brain: Any,
        tool_executor: Any,
        agent: Any,
        wake_listener: Any = None,
    ) -> None:
        self.db = db
        self.memory_service = memory_service
        self.boss_brain = boss_brain
        self.tool_executor = tool_executor
        self.agent = agent
        self.wake_listener = wake_listener
        self._runtime_stats: dict[str, dict[str, Any]] = {
            aid: {
                "dispatch_count": 0,
                "last_run_at": None,
                "last_status": "trained_ready",
                "current_task": "Standing by",
                "progress_pct": 100,
                "last_instruction": "",
                "last_output": "",
                "last_tools": [],
            }
            for aid in AGENT_SPECIALIZATIONS
        }
        self._execution_history: list[dict[str, Any]] = []
        self._stopped_agents: set[str] = set()

    def get_agents_status(self) -> dict[str, Any]:
        from app.services.live_sync import live_sync

        boss_stats = self.boss_brain.get_profile().get("todo_stats", {}) if self.boss_brain else {}
        wake_st = self.wake_listener.status() if self.wake_listener else {"running": False}
        details = {
            "voice_agent": f"Wake: {wake_st.get('wake_word', 'Hey SARA / SARA')}",
            "boss_brain": f"{boss_stats.get('completed', 0)} done / {boss_stats.get('queued', 0)} queued",
            "memory_agent": "FTS5 + Vector + Auto-Consolidation",
            "windows_agent": "L1/L2/L3 Apps, Telemetry, Files, PowerShell",
            "code_agent": "Git, Workspace Scan, Verification",
            "web_agent": "Live Web Search & FX Currency",
            "phone_guild": "WebSocket + APK + Termux Sync",
            "finance_agent": "Income, Expenses, CSV & Budget Alerts",
        }
        statuses = {
            "voice_agent": "listening" if wake_st.get("running") else "ready",
            "boss_brain": "active",
            "memory_agent": "active",
            "windows_agent": "armed",
            "code_agent": "armed",
            "web_agent": "online",
            "phone_guild": "connected" if live_sync.phone_count() > 0 else "standby",
            "finance_agent": "ready",
        }
        agents_out = []
        for aid, spec in AGENT_SPECIALIZATIONS.items():
            stats = self._runtime_stats.get(aid, {})
            live_status = "stopped" if aid in self._stopped_agents else statuses.get(aid, "ready")
            agents_out.append(
                {
                    "id": aid,
                    "name": spec["name"],
                    "role": spec["role"],
                    "preferred_tools": spec["preferred_tools"],
                    "status": live_status,
                    "detail": details.get(aid, spec["role"]),
                    "dispatch_count": int(stats.get("dispatch_count", 0)),
                    "last_run_at": stats.get("last_run_at"),
                    "last_status": stats.get("last_status", "trained_ready"),
                    "current_task": stats.get("current_task", "Standing by"),
                    "progress_pct": int(stats.get("progress_pct", 100)),
                    "last_instruction": stats.get("last_instruction", ""),
                    "last_output": stats.get("last_output", ""),
                    "last_tools": stats.get("last_tools", []),
                }
            )
        return {
            "orchestrator": "SARA // MK-V PRO MULTI-AGENT HUB",
            "trained_agents": len(agents_out),
            "agents": agents_out,
            "history": self._execution_history[:20],
        }

    def stop_agent(self, agent_id: str | None = None) -> dict[str, Any]:
        if not agent_id or agent_id == "all":
            self._stopped_agents = set(AGENT_SPECIALIZATIONS.keys())
            for aid in AGENT_SPECIALIZATIONS:
                self._runtime_stats.setdefault(aid, {})["last_status"] = "stopped"
                self._runtime_stats[aid]["current_task"] = "Halted by Boss"
            self.db.log_activity("agents.stopped", "Halted all specialist agents immediately")
            return {"stopped": "all", "count": len(self._stopped_agents)}
        aid = agent_id.strip().lower()
        self._stopped_agents.add(aid)
        st = self._runtime_stats.setdefault(aid, {})
        st["last_status"] = "stopped"
        st["current_task"] = "Halted by Boss"
        self.db.log_activity("agents.stopped", f"Halted agent {aid}")
        return {"stopped": aid}

    def retry_agent(self, agent_id: str) -> dict[str, Any]:
        aid = agent_id.strip().lower()
        self._stopped_agents.discard(aid)
        last_instr = (self._runtime_stats.get(aid) or {}).get("last_instruction") or f"Run health check for {aid}"
        return self.dispatch(aid, last_instr)

    def _record_run(
        self,
        agent_id: str,
        status: str,
        instruction: str = "",
        output: str = "",
        tools: list[str] | None = None,
    ) -> None:
        now = datetime.now(timezone.utc).isoformat()
        entry = self._runtime_stats.setdefault(agent_id, {"dispatch_count": 0})
        entry["dispatch_count"] = int(entry.get("dispatch_count", 0)) + 1
        entry["last_run_at"] = now
        entry["last_status"] = status
        entry["current_task"] = (instruction or "Completed")[:80]
        entry["progress_pct"] = 100
        if instruction:
            entry["last_instruction"] = instruction[:300]
        entry["last_output"] = (output or "")[:240]
        entry["last_tools"] = tools or []
        self._execution_history.insert(
            0,
            {
                "agent": agent_id,
                "agent_name": AGENT_SPECIALIZATIONS.get(agent_id, {}).get("name", agent_id),
                "status": status,
                "instruction": (instruction or "")[:120],
                "output": (output or "")[:160],
                "tools": tools or [],
                "ts": now,
            },
        )
        del self._execution_history[30:]

    def dispatch(self, agent_id: str, instruction: str) -> dict[str, Any]:
        """Route an instruction to a trained specialist agent or the core JarvisAgent."""
        aid = agent_id.strip().lower()
        if aid not in AGENT_SPECIALIZATIONS:
            aid = "boss_brain"
        self._stopped_agents.discard(aid)
        spec = AGENT_SPECIALIZATIONS[aid]
        cmd = instruction.strip()
        self._runtime_stats.setdefault(aid, {})["current_task"] = cmd[:80]
        self._runtime_stats[aid]["progress_pct"] = 45

        if aid == "finance_agent":
            from app.services.finance import get_finance_summary
            summary = get_finance_summary(self.db)
            out_txt = f"Balance: {summary['net_balance']:.2f} (Income {summary['total_income']:.2f}, Expense {summary['total_expense']:.2f})."
            self._record_run(aid, "completed", cmd, out_txt, ["finance_summary"])
            return {"agent": aid, "agent_name": spec["name"], "status": "completed", "output": out_txt, "summary": summary}

        if aid == "boss_brain" and self.boss_brain is not None:
            todo = self.boss_brain.assign_todo(title=cmd[:120], instruction=cmd, category="agent_hub", priority="high")
            executed = self.boss_brain.execute_todo(int(todo["id"]))
            status = executed.get("status", "completed")
            self._record_run(aid, status, cmd, executed["result_summary"], ["boss_brain"])
            self.db.log_activity("agents.dispatch", f"{spec['name']} executed todo #{todo['id']} ({status})")
            return {
                "agent": aid,
                "agent_name": spec["name"],
                "status": status,
                "output": executed["result_summary"],
                "todo": executed,
            }

        if aid == "memory_agent" and self.memory_service is not None:
            mems = self.memory_service.search(cmd, limit=5)
            out_txt = f"Found {len(mems)} relevant memories." if mems else "No matching memories found yet."
            self._record_run(aid, "completed", cmd, out_txt, ["search_memory"])
            self.db.log_activity("agents.dispatch", f"{spec['name']} searched '{cmd[:60]}' ({len(mems)} hits)")
            return {
                "agent": aid,
                "agent_name": spec["name"],
                "status": "ok",
                "memories": mems,
                "output": out_txt,
            }

        directed_prompt = f"{spec['directive']}\n\nBoss Request: {cmd}"
        res = self.agent.handle_chat(user_message=directed_prompt, voice_fast_path=(aid == "voice_agent"))
        tool_names = [str(ev.get("tool") or "") for ev in (res.get("tool_events") or []) if ev.get("tool")]
        self._record_run(aid, "completed", cmd, res.get("reply", ""), tool_names)
        self.db.log_activity("agents.dispatch", f"{spec['name']} handled '{cmd[:60]}'")
        return {
            "agent": aid,
            "agent_name": spec["name"],
            "status": "ok",
            "output": res.get("reply", ""),
            "model_used": res.get("model_used", ""),
            "tool_events": res.get("tool_events", []),
        }

    def dispatch_pipeline(self, steps: list[dict[str, str]]) -> dict[str, Any]:
        """Run a sequential multi-agent DAG pipeline passing prior output context forward."""
        results: list[dict[str, Any]] = []
        prior_output = ""
        for idx, step in enumerate(steps[:8], start=1):
            aid = str(step.get("agent_id") or "boss_brain").strip()
            instr = str(step.get("instruction") or "").strip()
            if not instr:
                continue
            full_instr = f"{instr}\n\n[Previous Step Output]: {prior_output}" if prior_output else instr
            out = self.dispatch(aid, full_instr)
            out["step"] = idx
            results.append(out)
            prior_output = str(out.get("output") or "")[:400]
        return {"pipeline_steps": len(results), "results": results, "final_output": prior_output}
