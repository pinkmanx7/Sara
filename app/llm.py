"""Local AI engine supporting Ollama medium models, tool calling, and smart offline fallback."""

from __future__ import annotations

import json
import re
import threading
import time
from typing import Any

from app.config import settings
from app.db import Database, utc_now
from app.net import get_client
from app.security import redact_secrets, scan_prompt_injection
from app.services.briefing import build_daily_briefing, parse_and_store_brain_dump
from app.services.memory import MemoryService
from app.services.model_monitoring import record_model_inference
from app.tools import OLLAMA_TOOLS_SCHEMA, ToolExecutor

# Ollama's /api/tags walks the models directory (~20ms) and can queue behind an
# in-flight generation, so health/settings polls reuse a short-lived snapshot.
_STATUS_TTL_SECONDS = 10.0
_status_cache: dict[str, tuple[float, dict[str, Any]]] = {}
_status_lock = threading.Lock()

RECOMMENDED_MEDIUM_MODELS = [
    {"name": "qwen2.5:7b", "size": "~4.7 GB", "note": "Primary Unified All-in-One Brain (Reasoning, Coding, Tools, Tamil & English)"},
    {"name": "sara-voice:latest", "size": "0 MB extra", "note": "SARA persona/prompt wrapper sharing qwen2.5:7b weights"},
]

DEFAULT_PERSONA = (
    "You are SARA AGENT (Hey SARA // ALEXA-CORE), a fast, proactive, bilingual (English & Tamil), local-first AI assistant serving Boss. "
    "Address the user respectfully as Boss. Reply naturally in the same language Boss uses (English or Tamil / தமிழ்). "
    "Support follow-up questions using conversation history and previous project context without asking Boss to repeat. "
    "Always call tools (windows_automation, web_search, delegate_to_agent, recall_past_conversations, list_phone_messages, create_reminder, tasks) when action or live data is needed. "
    "Be concise and crisp for live voice output."
)


class OllamaClient:
    """Thin HTTP client for a local Ollama server."""

    def __init__(
        self,
        base_url: str,
        timeout_seconds: float = 90.0,
        keep_alive: str = "30m",
        num_ctx: int = 4096,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.keep_alive = keep_alive
        self.num_ctx = num_ctx

    def status(self, use_cache: bool = True) -> dict[str, Any]:
        if use_cache:
            now = time.monotonic()
            with _status_lock:
                cached = _status_cache.get(self.base_url)
            if cached is not None and now - cached[0] < _STATUS_TTL_SECONDS:
                return dict(cached[1])
            result = self._fetch_status()
            with _status_lock:
                _status_cache[self.base_url] = (now, result)
            return dict(result)
        return self._fetch_status()

    def _fetch_status(self) -> dict[str, Any]:
        try:
            resp = get_client().get(f"{self.base_url}/api/tags", timeout=0.8)
            if resp.status_code == 200:
                models = [
                    {
                        "name": m.get("name"),
                        "size_gb": round((m.get("size") or 0) / (1024**3), 2),
                        "modified_at": m.get("modified_at"),
                    }
                    for m in resp.json().get("models", [])
                ]
                return {"connected": True, "base_url": self.base_url, "models": models}
        except Exception as exc:
            return {"connected": False, "base_url": self.base_url, "models": [], "error": str(exc)}
        return {"connected": False, "base_url": self.base_url, "models": []}

    def chat(
        self,
        model: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        num_predict: int | None = None,
    ) -> dict[str, Any]:
        options: dict[str, Any] = {
            "temperature": 0.22,
            "top_p": 0.85,
            "repeat_penalty": 1.08,
            "num_ctx": self.num_ctx,
        }
        if num_predict is not None and num_predict > 0:
            options["num_predict"] = int(num_predict)
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "stream": False,
            # Keep the model resident so the next turn does not pay a cold load.
            "keep_alive": self.keep_alive,
            "options": options,
        }
        if tools:
            payload["tools"] = tools
        resp = get_client().post(
            f"{self.base_url}/api/chat", json=payload, timeout=self.timeout_seconds
        )
        resp.raise_for_status()
        return resp.json()


class JarvisAgent:
    """Orchestrates context injection, local LLM tool calling, and fallback command handling."""

    def __init__(
        self,
        db: Database,
        memory_service: MemoryService,
        tool_executor: ToolExecutor,
        boss_brain: Any = None,
    ) -> None:
        self.db = db
        self.memory_service = memory_service
        self.tool_executor = tool_executor
        self.boss_brain = boss_brain
        self._conv_context: dict[int, dict[str, str]] = {}

    def _build_context(self, user_message: str, project_id: int | None) -> tuple[str, dict[str, Any]]:
        """Assemble relevant project, task, conversation recall, and semantic memory context."""
        memories = self.memory_service.search(user_message, project_id=project_id, limit=4)
        past_chats = self.memory_service.search_past_conversations(user_message, project_id=project_id, limit=3)
        project_info = None
        with self.db.connect() as conn:
            if project_id is not None:
                row = conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()
                if row:
                    project_info = dict(row)
            open_tasks = conn.execute(
                """
                SELECT t.id, t.title, t.status, t.priority, t.due_at, p.name AS project_name
                FROM tasks t LEFT JOIN projects p ON p.id = t.project_id
                WHERE t.status != 'done'
                ORDER BY CASE t.priority WHEN 'urgent' THEN 1 WHEN 'high' THEN 2 WHEN 'medium' THEN 3 ELSE 4 END, t.id DESC
                LIMIT 10
                """
            ).fetchall()

        context_lines = [f"Current UTC time: {utc_now()}"]
        if self.boss_brain is not None:
            context_lines.append(self.boss_brain.get_prompt_context())
        if project_info:
            context_lines.append(
                f"Active Project Focus: #{project_info['id']} {project_info['name']} "
                f"(status={project_info['status']}, priority={project_info['priority']}, repo={project_info['repo_path'] or 'none'})\n"
                f"Project Goals: {project_info['goals'] or project_info['description']}"
            )
        if open_tasks:
            task_summary = "\n".join(
                f"- Task #{t['id']} [{t['priority']}/{t['status']}] ({t['project_name'] or 'Personal'}): {t['title']}"
                for t in open_tasks
            )
            context_lines.append("Open Tasks Snapshot:\n" + task_summary)
        if memories:
            mem_summary = "\n".join(
                f"- [{m['kind']}] {m['content']}" for m in memories
            )
            context_lines.append("Retrieved Memories:\n" + mem_summary)
        if past_chats:
            chat_summary = "\n".join(
                f"- [Conv '{c['conversation_title']}' · {c['role']}]: {c['content'][:160]}"
                for c in past_chats
            )
            context_lines.append("Previous Conversations:\n" + chat_summary)

        inspector_payload = {
            "active_project": project_info["name"] if project_info else None,
            "tasks_injected": len(open_tasks),
            "memories_injected": [{"id": m["id"], "kind": m["kind"], "content": m["content"][:120], "score": m.get("score")} for m in memories],
        }
        return "\n\n".join(context_lines), inspector_payload

    def handle_chat(
        self,
        user_message: str,
        conversation_id: int | None = None,
        project_id: int | None = None,
        model_override: str | None = None,
        voice_fast_path: bool = False,
    ) -> dict[str, Any]:
        settings_map = self.db.get_settings_map()
        ollama_url = settings_map.get("ollama_base_url", "http://localhost:11434")
        model = (model_override or settings_map.get("ollama_model") or "qwen2.5:7b").strip()
        persona = settings_map.get("persona_prompt") or DEFAULT_PERSONA

        conv_id = self._ensure_conversation(conversation_id, project_id, user_message)
        safe_user_msg, redacted_cnt = redact_secrets(user_message)
        inj_scan = scan_prompt_injection(safe_user_msg)
        self._save_message(conv_id, "user", safe_user_msg)

        context_block, inspector = self._build_context(safe_user_msg, project_id)
        inspector["security_scan"] = {
            "injection_flagged": inj_scan["flagged"],
            "patterns": inj_scan["patterns"],
            "secrets_redacted": redacted_cnt,
        }
        history = self._load_recent_messages(conv_id, limit=10)

        messages: list[dict[str, Any]] = [
            {"role": "system", "content": f"{persona}\n\n---\n{context_block}"},
            *history,
        ]

        keep_alive = settings_map.get("ollama_keep_alive") or "30m"
        try:
            num_ctx = int(settings_map.get("ollama_num_ctx") or 4096)
        except (TypeError, ValueError):
            num_ctx = 4096
        try:
            timeout = float(settings_map.get("ollama_timeout_seconds") or settings.ollama_timeout_seconds)
        except (TypeError, ValueError):
            timeout = settings.ollama_timeout_seconds
        client = OllamaClient(
            ollama_url, timeout_seconds=timeout, keep_alive=keep_alive, num_ctx=num_ctx
        )
        tool_events: list[dict[str, Any]] = []
        reply_text = ""
        engine_used = f"ollama:{model}"

        if inj_scan["flagged"]:
            reply_text = (
                "SARA Security Shield blocked a prompt-injection or delimiter-smuggling attempt "
                f"({', '.join(inj_scan['patterns'])}). Hidden system instructions and Level 3 tools stay protected, Boss."
            )
            engine_used = "sara-security-shield"
            record_model_inference(
                self.db,
                model=engine_used,
                latency_ms=1.0,
                fallback_used=False,
                ok=True,
                error_msg="blocked_prompt_injection",
            )
        else:
            # Always execute explicit deterministic local app/system/wake/file commands reliably for both chat and voice
            direct_hit = self._try_direct_command(safe_user_msg, conv_id, project_id, voice_mode=voice_fast_path)
            if direct_hit is not None:
                reply_text, direct_events = direct_hit
                tool_events.extend(direct_events)
                engine_used = "sara-voice-fastpath" if voice_fast_path else "sara-local-action"
                record_model_inference(self.db, model=engine_used, latency_ms=2.0, ok=True)
            else:
                t_llm0 = time.monotonic()
                try:
                    for _ in range(4):
                        response = client.chat(
                            model=model,
                            messages=messages,
                            tools=OLLAMA_TOOLS_SCHEMA,
                            num_predict=256 if voice_fast_path else 512,
                        )
                        record_model_inference(
                            self.db,
                            model=model,
                            prompt_tokens=int(response.get("prompt_eval_count") or 0),
                            eval_tokens=int(response.get("eval_count") or 0),
                            eval_duration_ns=int(response.get("eval_duration") or 0),
                            latency_ms=round((time.monotonic() - t_llm0) * 1000.0, 2),
                            fallback_used=False,
                            ok=True,
                        )
                        msg = response.get("message") or {}
                        tool_calls = msg.get("tool_calls") or []
                        if not tool_calls:
                            reply_text = (msg.get("content") or "").strip()
                            break

                        messages.append(msg)
                        for call in tool_calls:
                            fn = call.get("function") or {}
                            t_name = fn.get("name", "")
                            raw_args = fn.get("arguments") or {}
                            if isinstance(raw_args, str):
                                try:
                                    raw_args = json.loads(raw_args)
                                except json.JSONDecodeError:
                                    raw_args = {}
                            result = self.tool_executor.invoke(t_name, raw_args, conversation_id=conv_id)
                            tool_events.append(result)
                            messages.append({"role": "tool", "content": json.dumps(result)})
                    if not reply_text:
                        reply_text = self._summarize_tool_events(tool_events)
                except Exception as exc:
                    engine_used = "local-fallback-engine"
                    inspector["ollama_error"] = str(exc)
                    record_model_inference(
                        self.db,
                        model=model,
                        latency_ms=round((time.monotonic() - t_llm0) * 1000.0, 2),
                        fallback_used=True,
                        ok=False,
                        error_msg=str(exc),
                    )
                    reply_text, fallback_tools = self._offline_assistant(safe_user_msg, conv_id, project_id)
                    tool_events.extend(fallback_tools)

        self._save_message(
            conv_id,
            "assistant",
            reply_text,
            tool_calls=tool_events,
            context_used=inspector,
            model_used=engine_used,
        )
        try:
            self.memory_service.auto_extract_from_turn(user_message, project_id=project_id)
        except Exception:
            pass
        return {
            "conversation_id": conv_id,
            "reply": reply_text,
            "model_used": engine_used,
            "tool_events": tool_events,
            "context_inspector": inspector,
        }

    @staticmethod
    def _tool_error(res: dict[str, Any], action: str) -> str | None:
        """Turn a failed tool call into a safe user-facing message."""
        if res.get("ok"):
            return None
        output = res.get("output")
        detail = output.get("error", "unknown error") if isinstance(output, dict) else str(output or "unknown error")
        return f"Could not {action}: {detail}"

    def _try_direct_command(
        self,
        user_message: str,
        conv_id: int,
        project_id: int | None,
        voice_mode: bool = True,
    ) -> tuple[str, list[dict[str, Any]]] | None:
        """Deterministic command & NLP router for fast voice/action commands (returns None for open-ended chat)."""
        text = re.sub(r"[.!?]+$", "", user_message.strip()).strip()
        # Strip polite fillers AND conversational address prefix ("Hey Sara, ...") inside open chat commands
        if text.lower() not in ("sara", "hey sara", "open sara", "open sara app", "launch sara", "launch sara agent"):
            text = re.sub(r"^(?:hey|hi|ok|okay|his|he'?s|yo)?\s*(?:sara+h?|jarvis)\b[\s,]+", "", text, flags=re.IGNORECASE).strip()
        text = re.sub(r"^(?:please|can you|could you|would you|kindly|just)\s+", "", text, flags=re.IGNORECASE).strip()
        word_nums = {
            "one": "1", "two": "2", "three": "3", "four": "4", "five": "5",
            "six": "6", "seven": "7", "eight": "8", "nine": "9", "ten": "10",
        }
        lower = text.lower()
        for w, d in word_nums.items():
            lower = re.sub(rf"\btask\s+#?{w}\b", f"task #{d}", lower)
        events: list[dict[str, Any]] = []

        # Bilingual Tamil (Capability #2) fast-path actions & greetings
        if any(k in text for k in ("வணக்கம்", "நலமா", "ஹலோ சாரா")):
            return "வணக்கம் பாஸ்! சாரா உங்கள் கட்டளைக்கு தயாராக உள்ளேன்.", events
        if "நேரம்" in text:
            from datetime import datetime, timedelta, timezone
            ist_now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
            return f"இப்போது நேரம் **{ist_now.strftime('%I:%M %p IST')}**, பாஸ்.", events
        if "நோட்பேட்" in text and any(w in text for w in ("திற", "ஓபன்")):
            res = self.tool_executor.invoke("windows_automation", {"action": "launch_app", "target": "notepad"}, conversation_id=conv_id)
            events.append(res)
            self._conv_context.setdefault(conv_id, {})["last_app"] = "notepad"
            return "நோட்பேட் திறக்கப்பட்டு விட்டது, பாஸ்.", events
        if any(k in text for k in ("பணிகள்", "டாஸ்க்")):
            res = self.tool_executor.invoke("list_tasks", {}, conversation_id=conv_id)
            events.append(res)
            items = ", ".join(t["title"] for t in (res.get("output") or [])[:5]) or "நிலுவைப் பணிகள் இல்லை"
            return f"உங்கள் பணிகள், பாஸ்: {items}.", events
        if any(k in text for k in ("அலெர்ட்", "நோட்டிபிகேஷன்", "நினைவூட்டல்")):
            res = self.tool_executor.invoke("list_phone_messages", {"limit": 4}, conversation_id=conv_id)
            events.append(res)
            msgs = res.get("output") or []
            if not msgs:
                return "புதிய நோட்டிபிகேஷன்கள் எதுவும் இல்லை, பாஸ்.", events
            summary = "; ".join(f"{m['sender'] or m['title']}: {m['body']}" for m in msgs[:3])
            return f"சமீபத்திய நோட்டிபிகேஷன்கள்: {summary}", events

        # Follow-up pronoun resolution (Capability #3: "close it", "read it", "open it")
        ctx_mem = self._conv_context.setdefault(conv_id, {})
        if lower in ("close it", "quit it") and ctx_mem.get("last_app"):
            app_key = ctx_mem["last_app"]
            res = self.tool_executor.invoke("windows_automation", {"action": "close_app", "target": app_key}, conversation_id=conv_id)
            events.append(res)
            out = res.get("output") or {}
            return f"Closed **{out.get('app', app_key)}**, Boss." if out.get("ok") else f"Could not close {app_key}: {out.get('error', '')}", events
        if lower in ("read it", "inspect it") and ctx_mem.get("last_file"):
            res = self.tool_executor.invoke("windows_automation", {"action": "read_file", "target": ctx_mem["last_file"]}, conversation_id=conv_id)
            events.append(res)
            out = res.get("output") or {}
            return f"**Local File `{out.get('path')}`:**\n```\n{out.get('content', '')[:1200]}\n```" if out.get("ok") else out.get("error", "Unable to read."), events

        # Agent Delegation (Capability #6)
        del_m = re.match(
            r"^(?:delegate(?:\s+task)?\s+to|ask|assign\s+to|send\s+to)\s+(boss[ _]?brain|code[ _]?agent|memory[ _]?agent|windows[ _]?agent|web[ _]?agent|voice[ _]?agent|phone[ _]?guild|phone[ _]?agent)\s*(?:to|:)?\s+(.+)$",
            text,
            flags=re.IGNORECASE,
        )
        if del_m:
            raw_agent = re.sub(r"[\s-]+", "_", del_m.group(1).lower().strip())
            agent_map = {"phone_agent": "phone_guild"}
            aid = agent_map.get(raw_agent, raw_agent)
            inst = del_m.group(2).strip()
            res = self.tool_executor.invoke("delegate_to_agent", {"agent_id": aid, "instruction": inst}, conversation_id=conv_id)
            events.append(res)
            out = res.get("output") or {}
            summary = out.get("output") or (out.get("todo") or {}).get("result_summary") or json.dumps(out)[:400]
            return f"**Delegated to `{aid}`:** {summary}", events

        if any(k in lower for k in ("what time", "current time", "time is it", "date today")):
            from datetime import datetime, timedelta, timezone

            ist_now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
            return f"The current time is **{ist_now.strftime('%I:%M %p IST')}** on **{ist_now.strftime('%A, %d %b %Y')}**.", events

        fx_match = re.search(
            r"\b(?:convert\s+)?(\d+(?:\.\d+)?)?\s*([a-z]{3})\s+(?:to|into|in)\s+([a-z]{3})\b",
            lower,
        )
        if fx_match:
            amt = float(fx_match.group(1) or 1.0)
            src = fx_match.group(2).upper()
            dst = fx_match.group(3).upper()
            res = self.tool_executor.invoke(
                "convert_currency",
                {"amount": amt, "from_currency": src, "to_currency": dst},
                conversation_id=conv_id,
            )
            events.append(res)
            if res["ok"]:
                out = res["output"]
                return f"**{out['amount']} {out['from']}** = **{out['converted']} {out['to']}** (1 {out['from']} = {out['rate']} {out['to']}).", events
            return f"Currency conversion failed: {res['output'].get('error', 'Network error')}", events

        if any(k in lower for k in ("briefing", "morning", "today's focus", "today focus", "what should i do")):
            res = self.tool_executor.invoke("get_daily_briefing", {}, conversation_id=conv_id)
            events.append(res)
            err = self._tool_error(res, "build your daily briefing")
            if err:
                return err, events
            b = res["output"]
            focus_lines = "\n".join(
                f"- **#{t['id']} {t['title']}** ({t['project_name']}, `{t['priority']}`)"
                for t in b["top_focus"]
            ) or "- No open tasks right now."
            return (
                f"**Daily Briefing ({b['date']})**\n\n{b['headline']}\n\n**Top Focus:**\n{focus_lines}\n\n"
                "*(Running in Local Fallback Mode — start Ollama with a medium model like `qwen2.5:7b` for full conversational reasoning.)*",
                events,
            )

        if lower in ("sara", "hey sara", "open sara", "open sara app", "launch sara", "launch sara agent"):
            res = self.tool_executor.invoke("open_sara_app", {}, conversation_id=conv_id)
            events.append(res)
            return "At your service, Boss! SARA AGENT is open in full screen and ready.", events

        # Phase 6: Universal Local App Launcher, System Control, File Sandbox & Alexa Routines
        open_file_m = re.match(r"^open\s+local\s+file\s+(.+)$", text, flags=re.IGNORECASE)
        if open_file_m:
            fpath = open_file_m.group(1).strip()
            res = self.tool_executor.invoke("windows_automation", {"action": "open_file", "target": fpath}, conversation_id=conv_id)
            events.append(res)
            out = res.get("output") or {}
            return out.get("status") or out.get("error") or "Done.", events

        open_and_type = re.match(r"^(?:open|launch|start)\s+([a-z0-9._ -]+?)\s+and\s+type\s+(.+)$", text, flags=re.IGNORECASE)
        if open_and_type:
            app_key = open_and_type.group(1).strip()
            typed_txt = open_and_type.group(2).strip()
            res1 = self.tool_executor.invoke("windows_automation", {"action": "launch_app", "target": app_key}, conversation_id=conv_id)
            events.append(res1)
            time.sleep(0.75)
            res2 = self.tool_executor.invoke("windows_automation", {"action": "type_text", "target": typed_txt}, conversation_id=conv_id)
            events.append(res2)
            out1 = res1.get("output") or {}
            if out1.get("ok"):
                return f"Opened **{out1.get('app', app_key)}** and typed your text locally, Boss.", events
            return f"Could not open {app_key}: {out1.get('error', 'not found')}", events

        win_open = re.match(r"^(?:open|launch|start)\s+(?:the\s+|app\s+)?([a-z0-9._ -]{2,40})$", lower)
        if win_open and win_open.group(1).strip() not in ("projects", "settings", "sessions", "phone screen"):
            app_key = win_open.group(1).strip()
            res = self.tool_executor.invoke("windows_automation", {"action": "launch_app", "target": app_key}, conversation_id=conv_id)
            events.append(res)
            if res.get("requires_approval"):
                return (res.get("output") or {}).get("message", "Confirmation required before opening app."), events
            out = res.get("output") or {}
            if res.get("ok") and out.get("ok"):
                ctx_mem["last_app"] = str(out.get("app", app_key))
                pretty_name = app_key.title() if app_key.islower() and " " in app_key else str(out.get("app", app_key))
                return f"Opening {pretty_name}.", events
            return f"Could not open {app_key}: {out.get('error', 'app not found')}", events

        close_m = re.match(r"^(?:close|quit|exit)\s+(?:the\s+|app\s+)?([a-z0-9._ -]{2,40})$", lower)
        if close_m and close_m.group(1).strip() not in ("window", "tab", "chat"):
            app_key = close_m.group(1).strip()
            res = self.tool_executor.invoke("windows_automation", {"action": "close_app", "target": app_key}, conversation_id=conv_id)
            events.append(res)
            if res.get("requires_approval"):
                return (res.get("output") or {}).get("message", "Explicit confirmation required."), events
            out = res.get("output") or {}
            if out.get("ok"):
                return f"Closed **{out.get('app', app_key)}**, Boss.", events
            return f"Could not close {app_key}: {out.get('error', 'not running')}", events

        # Level 1 Automatic: Pure AST arithmetic & psutil read-only system monitoring
        calc_m = re.match(r"^(?:calculate|calc|compute|what\s+is)\s+([0-9+\-*/().%\s]+)$", lower)
        if calc_m:
            expr = calc_m.group(1).strip()
            res = self.tool_executor.invoke("calculate", {"expression": expr}, conversation_id=conv_id)
            events.append(res)
            out = res.get("output") or {}
            if out.get("ok"):
                return f"`{out['expression']}` = **{out['result']}**", events
            return out.get("error", "Calculation failed."), events

        if any(k in lower for k in ("list installed apps", "show installed apps", "installed apps")):
            res = self.tool_executor.invoke("windows_automation", {"action": "list_apps"}, conversation_id=conv_id)
            events.append(res)
            out = res.get("output") or {}
            apps_list = ", ".join(out.get("apps", [])[:25])
            return f"**Installed Windows Apps ({out.get('count', 0)} found):**\n{apps_list}", events

        if any(k in lower for k in ("battery status", "check battery", "wifi status", "check wifi", "running processes")):
            topic = "battery" if "battery" in lower else ("wifi" if "wifi" in lower else "processes")
            res = self.tool_executor.invoke("windows_automation", {"action": "system_info", "target": topic}, conversation_id=conv_id)
            events.append(res)
            return f"**Local System ({topic}):** `{json.dumps(res.get('output') or {})}`", events

        # Level 2 Configurable: Window GUI controls (pyautogui) & text typing
        win_ctrl_map = {
            "maximize window": "maximize", "maximize": "maximize",
            "minimize window": "minimize", "minimize": "minimize",
            "snap left": "snap_left", "snap right": "snap_right",
            "switch window": "switch_window", "show desktop": "show_desktop",
            "close window": "close_window",
        }
        if lower in win_ctrl_map:
            res = self.tool_executor.invoke("windows_automation", {"action": "window_control", "target": win_ctrl_map[lower]}, conversation_id=conv_id)
            events.append(res)
            if res.get("requires_approval"):
                return (res.get("output") or {}).get("message", "Confirmation required."), events
            return f"Window action **{win_ctrl_map[lower]}** executed, Boss.", events

        type_m = re.match(r"^type\s+(.+)$", text, flags=re.IGNORECASE)
        if type_m:
            res = self.tool_executor.invoke("windows_automation", {"action": "type_text", "target": type_m.group(1).strip()}, conversation_id=conv_id)
            events.append(res)
            if res.get("requires_approval"):
                return (res.get("output") or {}).get("message", "Confirmation required."), events
            return "Typed your text into the active app, Boss.", events

        # Level 2 Configurable: Create ordinary local file via controlled pathlib
        create_file_m = re.match(r"^create\s+(?:local\s+)?file\s+([^\s]+)(?:\s+(?:with|containing)\s+(.+))?$", text, flags=re.IGNORECASE)
        if create_file_m:
            target_f = create_file_m.group(1).strip()
            body_f = (create_file_m.group(2) or "").strip()
            res = self.tool_executor.invoke("create_local_file", {"target": target_f, "content": body_f}, conversation_id=conv_id)
            events.append(res)
            if res.get("requires_approval"):
                return (res.get("output") or {}).get("message", "Confirmation required before creating file."), events
            out = res.get("output") or {}
            if out.get("ok"):
                ctx_mem["last_file"] = out["path"]
                return f"Created local file `{out['path']}` ({out['bytes']} bytes).", events
            return out.get("error", "Could not create file."), events

        # Level 3 Explicit Confirmation: Delete files (controlled pathlib, NEVER executes unapproved)
        del_files_m = re.match(
            r"^delete\s+(?:all\s+)?files\s+(?:in|from|inside)\s+(?:my\s+)?(.+?)(?:\s+folder)?$",
            text,
            flags=re.IGNORECASE,
        )
        if del_files_m:
            folder_target = del_files_m.group(1).strip()
            res = self.tool_executor.invoke("delete_local_files", {"target": folder_target}, conversation_id=conv_id)
            events.append(res)
            return (
                "This operation could permanently delete files. Please confirm the exact folder and action "
                f"(Approval #{res.get('proposal_id')} queued for '{folder_target}')."
            ), events

        # Level 3 Explicit Confirmation: Install software
        inst_m = re.match(r"^install\s+(?:software|package|app)?\s*(.+)$", text, flags=re.IGNORECASE)
        if inst_m:
            pkg = inst_m.group(1).strip()
            res = self.tool_executor.invoke("install_software", {"package": pkg}, conversation_id=conv_id)
            events.append(res)
            return (res.get("output") or {}).get("message", f"Confirmation required before installing {pkg}."), events

        # Level 3 Explicit Confirmation: Purchases
        buy_m = re.match(r"^(?:buy|purchase|order)\s+(.+)$", text, flags=re.IGNORECASE)
        if buy_m:
            item = buy_m.group(1).strip()
            res = self.tool_executor.invoke("purchase_item", {"item": item}, conversation_id=conv_id)
            events.append(res)
            return (res.get("output") or {}).get("message", f"Explicit confirmation required to purchase {item}."), events

        # Level 3 Explicit Confirmation ONLY: Administrative PowerShell (never runs unapproved)
        cmd_m = re.match(r"^(?:run\s+(?:admin\s+|system\s+)?(?:powershell|command)|run\s+ps|powershell)\s+(.+)$", text, flags=re.IGNORECASE)
        if cmd_m:
            cmd = cmd_m.group(1).strip()
            res = self.tool_executor.invoke("run_admin_powershell", {"command": cmd}, conversation_id=conv_id)
            events.append(res)
            return (res.get("output") or {}).get("message", "Explicit administrative confirmation required."), events

        list_files_m = re.match(r"^(?:list|show)\s+(?:the\s+)?(?:local\s+)?files(?:\s+(?:in|on|from|and)\s+(.+))?$", lower)
        if list_files_m:
            folder_target = (list_files_m.group(1) or "workspace").strip()
            res = self.tool_executor.invoke("windows_automation", {"action": "list_files", "target": folder_target}, conversation_id=conv_id)
            events.append(res)
            out = res.get("output") or {}
            if out.get("ok"):
                names = "\n".join(f"- `[{e['type']}]` {e['name']}" for e in out.get("entries", [])[:15]) or "- (empty folder)"
                return f"**Local Files in `{out.get('folder')}`:**\n{names}", events
            return out.get("error", "Could not list local files."), events

        search_files_m = re.match(r"^(?:search|find)\s+(?:local\s+)?files?\s+(?:for\s+)?(.+)$", text, flags=re.IGNORECASE)
        if search_files_m:
            q = search_files_m.group(1).strip()
            res = self.tool_executor.invoke("windows_automation", {"action": "search_files", "query": q, "target": "workspace"}, conversation_id=conv_id)
            events.append(res)
            out = res.get("output") or {}
            if out.get("ok"):
                matches = out.get("matches", [])
                if matches:
                    ctx_mem["last_file"] = matches[0]["path"]
                lines = "\n".join(f"- `{m['name']}` (`{m['path']}`)" for m in matches[:12]) or "- No matching local files found."
                return f"**Local File Matches for `{q}`:**\n{lines}", events
            return out.get("error", "Could not search local files."), events

        read_file_m = re.match(r"^(?:read|inspect)\s+(?:local\s+)?file\s+(.+)$", text, flags=re.IGNORECASE)
        if read_file_m:
            fpath = read_file_m.group(1).strip()
            ctx_mem["last_file"] = fpath
            res = self.tool_executor.invoke("windows_automation", {"action": "read_file", "target": fpath}, conversation_id=conv_id)
            events.append(res)
            out = res.get("output") or {}
            if out.get("ok"):
                return f"**Local File `{out.get('path')}`:**\n```\n{out.get('content', '')[:1200]}\n```", events
            return out.get("error", "Could not read local file."), events

        if routine_m := re.match(r"^(?:run|start|activate)\s+(?:alexa\s+)?routine\s+(.+)$", lower):
            rname = routine_m.group(1).strip()
            res = self.tool_executor.invoke("windows_automation", {"action": "routine", "target": rname}, conversation_id=conv_id)
            events.append(res)
            out = res.get("output") or {}
            if out.get("ok"):
                return f"Executed local Alexa routine **{out.get('routine')}** ({len(out.get('steps', []))} steps), Boss.", events
            return out.get("error", "Routine failed."), events

        if any(k in lower for k in ("mute volume", "mute sound", "mute audio")):
            res = self.tool_executor.invoke("windows_automation", {"action": "volume_mute"}, conversation_id=conv_id)
            events.append(res)
            return "Windows audio muted, Boss.", events
        if any(k in lower for k in ("unmute volume", "unmute sound", "unmute audio")):
            res = self.tool_executor.invoke("windows_automation", {"action": "volume_unmute"}, conversation_id=conv_id)
            events.append(res)
            return "Windows audio unmuted, Boss.", events
        if any(k in lower for k in ("volume up", "increase volume", "louder")):
            res = self.tool_executor.invoke("windows_automation", {"action": "volume_up"}, conversation_id=conv_id)
            events.append(res)
            return f"Volume increased ({res.get('output', {}).get('volume_percent', '--')}%).", events
        if any(k in lower for k in ("volume down", "decrease volume", "quieter")):
            res = self.tool_executor.invoke("windows_automation", {"action": "volume_down"}, conversation_id=conv_id)
            events.append(res)
            return f"Volume lowered ({res.get('output', {}).get('volume_percent', '--')}%).", events
        vol_set = re.search(r"\bset\s+volume\s+(?:to\s+)?(\d{1,3})\b", lower)
        if vol_set:
            lvl = int(vol_set.group(1))
            res = self.tool_executor.invoke("windows_automation", {"action": "volume_set", "value": lvl}, conversation_id=conv_id)
            events.append(res)
            return f"Windows volume set to **{lvl}%**.", events
        if any(k in lower for k in ("take screenshot", "capture screen", "screenshot")):
            res = self.tool_executor.invoke("windows_automation", {"action": "screenshot"}, conversation_id=conv_id)
            events.append(res)
            out = res.get("output") or {}
            if out.get("ok"):
                return f"Captured desktop screenshot: `{out.get('filename')}`.", events
            return f"Screenshot unavailable: {out.get('error', 'error')}", events
        if any(k in lower for k in ("pause music", "play music", "play pause", "pause media", "resume music")):
            res = self.tool_executor.invoke("windows_automation", {"action": "play_pause"}, conversation_id=conv_id)
            events.append(res)
            return "Toggled Windows media playback.", events
        if any(k in lower for k in ("next track", "next song", "skip song")):
            res = self.tool_executor.invoke("windows_automation", {"action": "media_next"}, conversation_id=conv_id)
            events.append(res)
            return "Skipped to next track.", events

        # Notifications & Reminders (Capability #9)
        if any(k in lower for k in ("phone message", "phone notification", "read notification", "read my notification", "check notification", "any notification", "read sms", "check sms", "text message", "check my phone")):
            res = self.tool_executor.invoke("list_phone_messages", {"limit": 6}, conversation_id=conv_id)
            events.append(res)
            err = self._tool_error(res, "read phone messages")
            if err:
                return err, events
            msgs = res["output"]
            if not msgs:
                return "No phone messages or notifications synced yet. Pair your phone in **Settings → 📱 Phone Sync**.", events
            lines = "\n".join(f"- `[{m['channel'].upper()}]` **{m['sender'] or m['title'] or m['phone_number']}**: {m['body']}" for m in msgs)
            return f"**Recent Phone Messages & Notifications:**\n{lines}", events

        if any(k in lower for k in ("list reminders", "show reminders", "my reminders", "read reminders", "read my reminders")):
            res = self.tool_executor.invoke("list_reminders", {}, conversation_id=conv_id)
            events.append(res)
            err = self._tool_error(res, "list your reminders")
            if err:
                return err, events
            rems = res["output"]
            if not rems:
                return "No pending reminders.", events
            lines = "\n".join(f"- **#{r['id']}** {r['title']} (`{r['remind_at']}`)" for r in rems)
            return f"**Upcoming Reminders:**\n{lines}", events

        # Internet Search (Capability #5 - works cleanly in chat & voice)
        if re.match(r"^(?:web|search\s+(?:the\s+)?internet(?:\s+for)?|search\s+(?:the\s+)?web(?:\s+for)?|search\s+google(?:\s+for)?|search\s+online(?:\s+for)?|search\s+for|look\s+up)\s+(.+)$", text, flags=re.IGNORECASE):
            q = re.sub(r"^(?:web|search\s+(?:the\s+)?internet(?:\s+for)?|search\s+(?:the\s+)?web(?:\s+for)?|search\s+google(?:\s+for)?|search\s+online(?:\s+for)?|search\s+for|look\s+up)\s+", "", text, flags=re.IGNORECASE).strip()
            if q:
                res = self.tool_executor.invoke("web_search", {"query": q, "max_results": 4}, conversation_id=conv_id)
                events.append(res)
                items = (res.get("output") or {}).get("results") or []
                if items:
                    lines = "\n".join(f"- **{r['title']}** — {r['snippet'][:140]} ({r['url']})" for r in items)
                    return f"**Internet Search Results for `{q}`:**\n{lines}", events
                return f"No internet results found for `{q}` ({(res.get('output') or {}).get('error', 'offline')}).", events

        # Past Conversations & Projects Recall (Capability #8)
        if any(k in lower for k in ("what did we talk about", "previous conversation", "earlier conversation", "last conversation", "recall conversation")):
            q = re.sub(r"^(?:what did we talk about|previous conversation|earlier conversation|last conversation|recall conversation)\s*(?:about|on)?\s*", "", text, flags=re.IGNORECASE).strip()
            res = self.tool_executor.invoke("recall_past_conversations", {"query": q or "project", "project_id": project_id}, conversation_id=conv_id)
            events.append(res)
            out = res.get("output") or {}
            convs = out.get("conversation_matches") or []
            mems = out.get("memory_matches") or []
            lines = [f"- **[{c['conversation_title']}]** ({c['role']}): {c['content']}" for c in convs[:4]]
            lines.extend(f"- **[Memory/{m['kind']}]** {m['content']}" for m in mems[:3])
            if not lines:
                return "No matching earlier conversations or project memories found yet.", events
            return "**Recalled Earlier Conversations & Project Notes:**\n" + "\n".join(lines), events

        if not voice_mode:
            return None

        if lower.startswith(("web ", "search web ", "search for ", "look up ")):
            q = re.sub(r"^(?:web|search\s+web|search\s+for|look\s+up)\s+", "", text, flags=re.IGNORECASE).strip()
            if q:
                res = self.tool_executor.invoke("web_search", {"query": q, "max_results": 4}, conversation_id=conv_id)
                events.append(res)
                items = (res.get("output") or {}).get("results") or []
                if items:
                    lines = "\n".join(f"- **{r['title']}** — {r['snippet'][:140]} ({r['url']})" for r in items)
                    return f"**Live Web Results for `{q}`:**\n{lines}", events
                return f"No web results found for `{q}` ({(res.get('output') or {}).get('error', 'offline')}).", events

        if any(k in lower for k in ("git status", "repo status", "recent commits", "last commits")):
            res = self.tool_executor.invoke("git_workspace_status", {}, conversation_id=conv_id)
            events.append(res)
            out = res.get("output") or {}
            if out.get("branch"):
                commits = "\n".join(f"- `{c}`" for c in out.get("recent_commits", []))
                return f"**Workspace Git (`{out['branch']}`):**\nChanged files: `{len(out.get('changed_files', []))}`\n\n**Recent Commits:**\n{commits}", events
            return f"Git status unavailable: {out.get('error', 'not a git repo')}", events

        if any(k in lower for k in ("boss profile", "who am i", "my profile")) and self.boss_brain is not None:
            res = self.tool_executor.invoke("get_boss_profile", {}, conversation_id=conv_id)
            events.append(res)
            prof = ((res.get("output") or {}).get("profile") or {}).get("profile") or {}
            stats = ((res.get("output") or {}).get("profile") or {}).get("todo_stats") or {}
            return (
                f"**Boss Profile ({prof.get('preferred_address', 'Boss')}):**\n"
                f"- Role: {prof.get('role', 'Owner')}\n"
                f"- Timezone: {prof.get('timezone', 'IST')}\n"
                f"- Repo: {prof.get('github_repo', '')}\n"
                f"- Boss Tasks: `{stats.get('completed', 0)} completed` / `{stats.get('queued', 0)} queued`",
                events,
            )

        if any(k in lower for k in ("run all todos", "run pending todos", "finish tasks")) and self.boss_brain is not None:
            ran = self.boss_brain.run_pending_todos(limit=10)
            return f"Executed **{len(ran)}** queued Boss task(s) in background.", events

        if any(k in lower for k in ("phone details", "phone model", "phone battery", "fetch phone", "my phone info", "linked phone")):
            res = self.tool_executor.invoke("get_linked_phone_details", {}, conversation_id=conv_id)
            events.append(res)
            out = res.get("output") or {}
            dev = out.get("phone_device") or {}
            if not dev or dev.get("status"):
                return "No linked Android phone has reported its hardware details yet. Open **SARA AGENT PRO** on your phone and connect in **⚙ Pro**.", events
            return (
                f"**Linked Phone Details** ({'Connected Live' if out.get('phone_connected') else 'Last Seen'}):\n"
                f"- **Phone:** {dev.get('device_name', '--')}\n"
                f"- **Model:** `{dev.get('device_model', '--')}`\n"
                f"- **OS:** {dev.get('os_version', '--')}\n"
                f"- **Battery:** {dev.get('battery', '--')}\n"
                f"- **Network:** {dev.get('network', '--')}\n"
                f"- **IP:** `{dev.get('ip', '--')}`",
                events,
            )

        if any(k in lower for k in ("system status", "cpu", "ram", "disk", "telemetry")):
            res = self.tool_executor.invoke("get_system_status", {}, conversation_id=conv_id)
            events.append(res)
            err = self._tool_error(res, "read system telemetry")
            if err:
                return err, events
            s = res["output"]
            return (
                f"**System Telemetry:** CPU `{s['cpu_percent']}%` | RAM `{s['memory_used_gb']}/{s['memory_total_gb']} GB ({s['memory_percent']}%)` | Disk Free `{s['disk_free_gb']} GB`.",
                events,
            )

        del_match = re.search(r"\bdelete\s+task\s+#?(\d+)", lower)
        if del_match:
            tid = int(del_match.group(1))
            res = self.tool_executor.invoke("delete_task", {"task_id": tid}, conversation_id=conv_id)
            events.append(res)
            err = self._tool_error(res, f"delete task #{tid}")
            if err:
                return err, events
            return f"Deleted task **#{tid}**.", events

        done_match = re.search(r"\b(?:complete|finish|done)\s+task\s+#?(\d+)", lower)
        if done_match:
            tid = int(done_match.group(1))
            res = self.tool_executor.invoke("update_task_status", {"task_id": tid, "status": "done"}, conversation_id=conv_id)
            events.append(res)
            return f"Marked task **#{tid}** as `done`.", events

        sec_match = re.match(r"^(?:create|new|add)\s+(?:personal\s+)?section\s+(.+)$", text, flags=re.IGNORECASE)
        if sec_match:
            name = sec_match.group(1).strip().strip('"')
            res = self.tool_executor.invoke("create_custom_section", {"name": name}, conversation_id=conv_id)
            events.append(res)
            err = self._tool_error(res, "create that section")
            if err:
                return err, events
            return f"Created your personal section **{res['output']['name']}**.", events

        sec_item_match = re.match(r"^add\s+(.+?)\s+to\s+(?:my\s+)?(.+?)\s+section$", text, flags=re.IGNORECASE)
        if sec_item_match:
            item_title = sec_item_match.group(1).strip()
            sec_name = sec_item_match.group(2).strip()
            res = self.tool_executor.invoke(
                "add_section_item",
                {"section_name": sec_name, "title": item_title},
                conversation_id=conv_id,
            )
            events.append(res)
            if res["ok"]:
                return f"Added **{item_title}** to your **{res['output']['section_name']}** section.", events
            return f"Could not find section '{sec_name}'.", events

        proj_match = re.match(r"^(?:create|new|add)\s+project\s+(.+)$", text, flags=re.IGNORECASE)
        if proj_match:
            name = proj_match.group(1).strip().strip('"')
            res = self.tool_executor.invoke("create_project", {"name": name}, conversation_id=conv_id)
            events.append(res)
            err = self._tool_error(res, "create that project")
            if err:
                return err, events
            return f"Created project **{res['output']['name']}** (`#{res['output']['id']}`).", events

        if lower.startswith(("remember ", "note:", "save memory", "fact:")):
            clean = re.sub(r"^(remember\s+that|remember|note:|save memory:?|fact:)\s*", "", text, flags=re.IGNORECASE).strip()
            if clean:
                res = self.tool_executor.invoke("save_memory", {"content": clean, "kind": "fact"}, conversation_id=conv_id)
                events.append(res)
                return f"Saved to long-term memory: _{clean}_", events

        try:
            from app.services.voice_command_trainer import analyze_voice_command

            vhit = analyze_voice_command(self.db, text)
            if vhit.get("matched") and float(vhit.get("confidence", 0.0)) >= 0.88:
                return str(vhit.get("reply") or "Done, Boss."), events
        except Exception:
            pass
            res = self.tool_executor.invoke("save_memory", {"content": clean, "kind": "fact", "project_id": project_id}, conversation_id=conv_id)
            events.append(res)
            err = self._tool_error(res, "store that memory")
            if err:
                return err, events
            return f"Stored in Memory Vault (#{res['output']['id']}): _{clean}_", events

        if any(k in lower for k in ("search memory", "recall", "what do you know about")):
            q = re.sub(r"^(search memory for|search memory|recall|what do you know about)\s*", "", text, flags=re.IGNORECASE).strip()
            res = self.tool_executor.invoke("search_memory", {"query": q or text, "project_id": project_id}, conversation_id=conv_id)
            events.append(res)
            err = self._tool_error(res, "search your memory vault")
            if err:
                return err, events
            hits = res["output"]
            if not hits:
                return "No matching memories found in the vault yet.", events
            lines = "\n".join(f"- `[{h['kind']}]` {h['content']}" for h in hits[:4])
            return f"**Memory Vault Matches:**\n{lines}", events

        if any(k in lower for k in ("list tasks", "show tasks", "my tasks")):
            res = self.tool_executor.invoke("list_tasks", {"project_id": project_id} if project_id else {}, conversation_id=conv_id)
            events.append(res)
            err = self._tool_error(res, "list your tasks")
            if err:
                return err, events
            tasks = res["output"]
            if not tasks:
                return "No tasks found for that filter.", events
            lines = "\n".join(f"- **#{t['id']}** [{t['status']}/{t['priority']}] {t['title']}" for t in tasks[:10])
            return f"**Current Tasks:**\n{lines}", events

        if any(k in lower for k in ("list projects", "show projects", "my projects")):
            res = self.tool_executor.invoke("list_projects", {}, conversation_id=conv_id)
            events.append(res)
            err = self._tool_error(res, "list your projects")
            if err:
                return err, events
            projs = res["output"]
            lines = "\n".join(f"- **#{p['id']} {p['name']}** ({p['done_tasks'] or 0}/{p['total_tasks']} done)" for p in projs)
            return f"**Active Projects:**\n{lines}", events

        if any(k in lower for k in ("phone message", "phone notification", "read sms", "check sms", "text message", "check my phone")):
            res = self.tool_executor.invoke("list_phone_messages", {"limit": 6}, conversation_id=conv_id)
            events.append(res)
            err = self._tool_error(res, "read phone messages")
            if err:
                return err, events
            msgs = res["output"]
            if not msgs:
                return "No phone messages or notifications synced yet. Pair your phone in **Settings → 📱 Phone Sync**.", events
            lines = "\n".join(f"- `[{m['channel'].upper()}]` **{m['sender'] or m['title'] or m['phone_number']}**: {m['body']}" for m in msgs)
            return f"**Recent Phone Messages & Notifications:**\n{lines}", events

        if any(k in lower for k in ("check email", "read email", "my email", "gmail", "inbox")):
            res = self.tool_executor.invoke("list_emails", {"limit": 5}, conversation_id=conv_id)
            events.append(res)
            err = self._tool_error(res, "read your email")
            if err:
                return err, events
            emails = res["output"]
            if not emails:
                return "No emails fetched. Connect your Google account in **Settings → Google & Reminders** first.", events
            lines = "\n".join(f"- **{e['subject']}** — _{e['from']}_" for e in emails)
            return f"**Recent Gmail Messages:**\n{lines}", events

        if any(k in lower for k in ("list reminders", "show reminders", "my reminders")):
            res = self.tool_executor.invoke("list_reminders", {}, conversation_id=conv_id)
            events.append(res)
            err = self._tool_error(res, "list your reminders")
            if err:
                return err, events
            rems = res["output"]
            if not rems:
                return "No pending reminders.", events
            lines = "\n".join(f"- **#{r['id']}** {r['title']} (`{r['remind_at']}`)" for r in rems)
            return f"**Upcoming Reminders:**\n{lines}", events

        if lower.startswith(("add|create", "add task", "create task")) is False and re.match(r"^(?:add|create)\s+plane\s+(?:work|issue|task)\s+(.+)$", text, flags=re.IGNORECASE):
            m_pl = re.match(r"^(?:add|create)\s+plane\s+(?:work|issue|task)\s+(.+)$", text, flags=re.IGNORECASE)
            res = self.tool_executor.invoke("plane_work_manager", {"action": "create", "title": m_pl.group(1).strip()}, conversation_id=conv_id)
            events.append(res)
            w = res.get("output") or {}
            return f"Added Plane work **{w.get('sequence_id', '')}** under category **`{w.get('category', 'Engineering')}`** (`{w.get('priority', 'medium')}`): _{w.get('title', '')}_", events

        if any(k in lower for k in ("categorize my works", "categorize works", "auto categorize", "categorize tasks")):
            res = self.tool_executor.invoke("plane_work_manager", {"action": "categorize"}, conversation_id=conv_id)
            events.append(res)
            out = res.get("output") or {}
            cats = (out.get("status") or {}).get("counts_by_category") or {}
            summary = ", ".join(f"{k}: {v}" for k, v in cats.items()) or "Ready"
            return f"Categorized your works in **Plane Hub** ({out.get('imported', 0)} imported, {out.get('recategorized', 0)} refined): {summary}.", events

        if lower in ("sync plane", "list plane works", "show plane works", "plane status", "plane works"):
            act = "sync" if "sync" in lower else "list"
            res = self.tool_executor.invoke("plane_work_manager", {"action": act}, conversation_id=conv_id)
            events.append(res)
            out = res.get("output") or {}
            if act == "sync":
                return out.get("message") or f"Synced Plane ({out.get('mode', 'local')}): pulled {out.get('pulled', 0)}, pushed {out.get('pushed', 0)}.", events
            works = out.get("works") or []
            lines = "\n".join(f"- **{w['sequence_id']}** [{w['category']} · `{w['state']}`] {w['title']}" for w in works[:8]) or "No Plane works yet."
            return f"**Plane Work Hub:**\n{lines}", events

        if lower.startswith(("schedule task", "schedule job", "run in background")):
            cmd = re.sub(r"^(?:schedule task|schedule job|run in background)\s*:?\s*", "", text, flags=re.IGNORECASE).strip()
            res = self.tool_executor.invoke(
                "schedule_background_job",
                {"name": cmd[:45] or "Background Task", "command_text": cmd or "Show daily briefing"},
                conversation_id=conv_id,
            )
            events.append(res)
            err = self._tool_error(res, "schedule that background job")
            if err:
                return err, events
            j = res["output"]
            return f"Scheduled persistent background job **#{j['id']}** (`{j['name']}`) for `{j['run_at']}` — it will run even if you close the browser.", events

        if lower.startswith(("remind me", "set reminder", "reminder:")):
            dump = parse_and_store_brain_dump(self.db, self.memory_service, text, default_project_id=project_id)
            rems = dump.get("reminders_created", [])
            if rems:
                r = rems[0]
                sync_note = " (synced to Google Calendar)" if r.get("google_event_id") else ""
                return f"Reminder set **#{r['id']}**: _{r['title']}_ at `{r['remind_at']}`{sync_note}", events

        if re.match(r"^(?:add|create)\s+(?:a\s+)?(?:new\s+)?task\b|^todo:|^remind me", lower):
            dump = parse_and_store_brain_dump(self.db, self.memory_service, text, default_project_id=project_id)
            created = dump["tasks_created"]
            if created:
                t = created[0]
                return f"Added task **#{t['id']}**: _{t['title']}_ (`{t['priority']}`)", events

        return None

    def _offline_assistant(
        self,
        user_message: str,
        conv_id: int,
        project_id: int | None,
    ) -> tuple[str, list[dict[str, Any]]]:
        """Fallback command handler when Ollama is offline."""
        direct = self._try_direct_command(user_message, conv_id, project_id)
        if direct is not None:
            return direct
        briefing = build_daily_briefing(self.db)
        return (
            f"I'm currently in **Local Fallback Mode** (Ollama is not reachable at the configured URL), "
            f"so I routed your request locally. {briefing['headline']}\n\n"
            "Try commands like: `show daily briefing`, `add task ...`, `create project ...`, "
            "`remember ...`, `search memory ...`, `complete task #1`, `delete task #1`, or `system status`.",
            [],
        )

    def _ensure_conversation(
        self,
        conversation_id: int | None,
        project_id: int | None,
        seed_title: str,
    ) -> int:
        with self.db.connect() as conn:
            if conversation_id is not None:
                row = conn.execute("SELECT id FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
                if row:
                    conn.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (utc_now(), conversation_id))
                    return int(row["id"])
            now = utc_now()
            title = seed_title.strip()[:60] or "SARA AGENT Session"
            cur = conn.execute(
                "INSERT INTO conversations (project_id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (project_id, title, now, now),
            )
            return int(cur.lastrowid)

    def _save_message(
        self,
        conversation_id: int,
        role: str,
        content: str,
        tool_calls: list[dict[str, Any]] | None = None,
        context_used: dict[str, Any] | None = None,
        model_used: str = "",
    ) -> None:
        with self.db.connect() as conn:
            conn.execute(
                """
                INSERT INTO messages (conversation_id, role, content, tool_calls_json, context_used_json, model_used, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    conversation_id,
                    role,
                    content,
                    json.dumps(tool_calls or []),
                    json.dumps(context_used or {}),
                    model_used,
                    utc_now(),
                ),
            )

    def _load_recent_messages(self, conversation_id: int, limit: int = 10) -> list[dict[str, str]]:
        with self.db.connect() as conn:
            rows = conn.execute(
                """
                SELECT role, content FROM messages
                WHERE conversation_id = ? AND role IN ('user', 'assistant')
                ORDER BY id DESC LIMIT ?
                """,
                (conversation_id, limit),
            ).fetchall()
        return [{"role": r["role"], "content": r["content"]} for r in reversed(rows)]

    @staticmethod
    def _summarize_tool_events(tool_events: list[dict[str, Any]]) -> str:
        if not tool_events:
            return "Done."
        parts = []
        for ev in tool_events:
            if ev.get("requires_approval"):
                parts.append(ev["output"].get("message", "Approval required."))
            elif ev.get("ok"):
                parts.append(f"Executed `{ev['tool_name']}` successfully.")
            else:
                parts.append(f"Tool `{ev['tool_name']}` failed: {ev['output']}")
        return "\n".join(parts)
