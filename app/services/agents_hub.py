"""Phase 4: Multi-Agent Orchestrator Hub linking Voice, Boss Brain, Memory, Windows, Code, Web & Phone."""

from __future__ import annotations

from typing import Any


class AgentsHub:
    """Inspects and dispatches tasks across all connected SARA/JARVIS specialist agents."""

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

    def get_agents_status(self) -> dict[str, Any]:
        from app.services.live_sync import live_sync

        boss_stats = self.boss_brain.get_profile().get("todo_stats", {}) if self.boss_brain else {}
        wake_st = self.wake_listener.status() if self.wake_listener else {"running": False}
        return {
            "orchestrator": "SARA // ALEXA-CORE 8-PHASE",
            "agents": [
                {
                    "id": "voice_agent",
                    "name": "Voice & Wake Agent",
                    "status": "listening" if wake_st.get("running") else "ready",
                    "detail": f"Wake: {wake_st.get('wake_word', 'Hey JARVIS / SARA')}",
                },
                {
                    "id": "boss_brain",
                    "name": "Boss Brain & Scheduler",
                    "status": "active",
                    "detail": f"{boss_stats.get('completed', 0)} done / {boss_stats.get('queued', 0)} queued",
                },
                {
                    "id": "memory_agent",
                    "name": "Long-Term Memory Vault",
                    "status": "active",
                    "detail": "FTS5 + Vector + Auto-Consolidation",
                },
                {
                    "id": "windows_agent",
                    "name": "Windows Automation Agent",
                    "status": "armed",
                    "detail": "Apps, Volume, Media, Screenshot, Clipboard",
                },
                {
                    "id": "code_agent",
                    "name": "Workspace Code Agent",
                    "status": "armed",
                    "detail": "Git, File Scan, Tests",
                },
                {
                    "id": "web_agent",
                    "name": "Live Web & Currency Agent",
                    "status": "online",
                    "detail": "DDGS Search, URL/YouTube, Live FX",
                },
                {
                    "id": "phone_guild",
                    "name": "Android & Guild Link Agent",
                    "status": "connected" if live_sync.phone_count() > 0 else "standby",
                    "detail": "WebSocket + APK + Termux Sync",
                },
            ],
        }

    def dispatch(self, agent_id: str, instruction: str) -> dict[str, Any]:
        """Route an instruction to a specific specialist agent or the core JarvisAgent."""
        aid = agent_id.strip().lower()
        cmd = instruction.strip()
        if aid == "boss_brain" and self.boss_brain is not None:
            todo = self.boss_brain.assign_todo(title=cmd[:120], instruction=cmd, category="agent_hub", priority="high")
            executed = self.boss_brain.execute_todo(int(todo["id"]))
            return {"agent": aid, "status": executed["status"], "output": executed["result_summary"], "todo": executed}
        if aid == "memory_agent":
            mems = self.memory_service.search(cmd, limit=5)
            return {"agent": aid, "status": "ok", "memories": mems, "output": f"Found {len(mems)} relevant memories."}
        res = self.agent.handle_chat(user_message=cmd)
        return {"agent": aid, "status": "ok", "output": res.get("reply", ""), "tool_events": res.get("tool_events", [])}
