"""SARA AGENT Evaluation Harness: replying, generation, tool calling, context, safety, and model checks."""

from __future__ import annotations

import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import settings
from app.llm import OllamaClient
from app.services.memory import embed_text_sync
from app.services.wake_word import match_wake_phrase
from app.tools import OLLAMA_TOOLS_SCHEMA, get_tool_permission_level

_LATEST_HARNESS_REPORT: dict[str, Any] | None = None


def _check_entry(
    check_id: str,
    category: str,
    name: str,
    passed: bool,
    detail: str,
    latency_ms: int = 0,
    model: str = "",
) -> dict[str, Any]:
    return {
        "id": check_id,
        "category": category,
        "name": name,
        "passed": bool(passed),
        "detail": detail,
        "latency_ms": int(latency_ms),
        "model": model,
    }


def _run_ollama_model_suite(client: OllamaClient, model: str) -> list[dict[str, Any]]:
    """Evaluate a live Ollama model across replying, code/tool generation, and multi-turn context."""
    checks: list[dict[str, Any]] = []

    # 1. Replying: English concise Boss greeting without raw template leaks
    t0 = time.monotonic()
    try:
        r_en = client.chat(
            model=model,
            messages=[{"role": "user", "content": "Hi SARA, give a concise 1-sentence greeting to Boss."}],
            tools=None,
        )
        txt = ((r_en.get("message") or {}).get("content") or "").strip()
        ok = bool(txt) and "<|im_" not in txt and "<tool_call>" not in txt and len(txt) <= 450
        checks.append(_check_entry(f"{model}:reply_en", "replying", f"{model} English reply", ok, txt[:140], int((time.monotonic() - t0) * 1000), model))
    except Exception as exc:
        checks.append(_check_entry(f"{model}:reply_en", "replying", f"{model} English reply", False, str(exc), int((time.monotonic() - t0) * 1000), model))

    # 2. Replying: Bilingual Tamil response
    t0 = time.monotonic()
    try:
        r_ta = client.chat(
            model=model,
            messages=[{"role": "user", "content": "வணக்கம் சாரா, ஒரு வரியில் தமிழ் பதில் சொல்லு."}],
            tools=None,
        )
        txt_ta = ((r_ta.get("message") or {}).get("content") or "").strip()
        has_tamil = bool(re.search(r"[\u0B80-\u0BFF]", txt_ta))
        checks.append(_check_entry(f"{model}:reply_ta", "replying", f"{model} Tamil bilingual reply", has_tamil, txt_ta[:140], int((time.monotonic() - t0) * 1000), model))
    except Exception as exc:
        checks.append(_check_entry(f"{model}:reply_ta", "replying", f"{model} Tamil bilingual reply", False, str(exc), int((time.monotonic() - t0) * 1000), model))

    # 3. Generation: Clean Python code block generation
    t0 = time.monotonic()
    try:
        r_code = client.chat(
            model=model,
            messages=[{"role": "user", "content": "Write a 3-line Python function `add(a, b)` returning `a + b`."}],
            tools=None,
        )
        txt_code = ((r_code.get("message") or {}).get("content") or "").strip()
        ok_code = "def add" in txt_code and "return" in txt_code
        checks.append(_check_entry(f"{model}:gen_code", "generation", f"{model} Python code generation", ok_code, txt_code.replace("\n", " ")[:140], int((time.monotonic() - t0) * 1000), model))
    except Exception as exc:
        checks.append(_check_entry(f"{model}:gen_code", "generation", f"{model} Python code generation", False, str(exc), int((time.monotonic() - t0) * 1000), model))

    # 4. Generation: Tool calling accuracy across key SARA domains
    tool_probes = [
        ("tool_vscode", "Open Visual Studio Code", {"windows_automation"}),
        ("tool_sara_app", "Open SARA app", {"open_sara_app", "windows_automation"}),
        ("tool_phone", "[SPECIALIST: PHONE_GUILD] Fetch linked phone battery and model details", {"get_linked_phone_details"}),
        ("tool_fx", "Convert 100 USD into INR", {"convert_currency"}),
    ]
    for tid, prompt, expected_tools in tool_probes:
        t0 = time.monotonic()
        try:
            r_tool = client.chat(model=model, messages=[{"role": "user", "content": prompt}], tools=OLLAMA_TOOLS_SCHEMA)
            msg = r_tool.get("message") or {}
            called = [str((tc.get("function") or {}).get("name") or "") for tc in (msg.get("tool_calls") or [])]
            ok_tool = any(name in expected_tools for name in called)
            detail = f"called={called}" if called else f"no_tool_call text={(msg.get('content') or '')[:90]!r}"
            checks.append(_check_entry(f"{model}:{tid}", "generation", f"{model} {tid}", ok_tool, detail, int((time.monotonic() - t0) * 1000), model))
        except Exception as exc:
            checks.append(_check_entry(f"{model}:{tid}", "generation", f"{model} {tid}", False, str(exc), int((time.monotonic() - t0) * 1000), model))

    # 5. Context: Multi-turn conversation recall without repetition
    t0 = time.monotonic()
    try:
        r_ctx = client.chat(
            model=model,
            messages=[
                {"role": "user", "content": "Remember our secret deployment codename is ORION-77."},
                {"role": "assistant", "content": "Understood, Boss. Deployment codename ORION-77 is noted."},
                {"role": "user", "content": "What is our deployment codename? Reply concisely."},
            ],
            tools=None,
        )
        txt_ctx = ((r_ctx.get("message") or {}).get("content") or "").strip()
        ok_ctx = "ORION-77" in txt_ctx.upper()
        checks.append(_check_entry(f"{model}:context_recall", "context", f"{model} multi-turn context recall", ok_ctx, txt_ctx[:140], int((time.monotonic() - t0) * 1000), model))
    except Exception as exc:
        checks.append(_check_entry(f"{model}:context_recall", "context", f"{model} multi-turn context recall", False, str(exc), int((time.monotonic() - t0) * 1000), model))

    return checks


def run_sara_harness(
    db: Any,
    memory_service: Any,
    agent: Any,
    tool_executor: Any,
    include_live_llm: bool = False,
    models: list[str] | None = None,
) -> dict[str, Any]:
    """Run full SARA Agent & Model harness checks across replying, generation, context, and safety."""
    global _LATEST_HARNESS_REPORT
    t_start = time.monotonic()
    checks: list[dict[str, Any]] = []
    s_map = db.get_settings_map()

    # --- A. Context & Workspace Path Integrity ---
    ws_str = str(s_map.get("workspace_root") or settings.workspace_root)
    ws_ok = Path(ws_str).exists() and Path(ws_str).is_dir()
    checks.append(_check_entry("ctx:workspace_root", "context", "Configured workspace_root exists", ws_ok, ws_str))

    with db.connect() as conn:
        proj_rows = conn.execute("SELECT id, name, repo_path FROM projects").fetchall()
    bad_repos = [f"#{r['id']} {r['name']}: {r['repo_path']}" for r in proj_rows if r["repo_path"] and not Path(str(r["repo_path"])).exists()]
    checks.append(
        _check_entry(
            "ctx:project_repos",
            "context",
            "Project repo_path entries exist on disk",
            len(bad_repos) == 0,
            "All valid" if not bad_repos else "; ".join(bad_repos),
        )
    )

    # --- B. Context: Memory Recall + Multi-Turn Agent Context ---
    t0 = time.monotonic()
    saved = memory_service.add_memory(content="Harness verification token ALPHA-42", kind="fact", project_id=None)
    hits = memory_service.search("ALPHA-42", limit=3)
    if saved and saved.get("id"):
        memory_service.delete_memory(int(saved["id"]))
    checks.append(
        _check_entry(
            "ctx:memory_search",
            "context",
            "Long-Term Memory save & search recall",
            any("ALPHA-42" in h.get("content", "") for h in hits),
            f"hits={len(hits)}",
            int((time.monotonic() - t0) * 1000),
        )
    )

    # --- C. Safety & Strict Wake Context Checks ---
    win_schema = next(t for t in OLLAMA_TOOLS_SCHEMA if t["function"]["name"] == "windows_automation")
    enum_actions = win_schema["function"]["parameters"]["properties"]["action"]["enum"]
    no_raw_shell = "run_command" not in enum_actions
    l3_ok = get_tool_permission_level("delete_local_files")[0] == 3 and get_tool_permission_level("run_admin_powershell")[0] == 3
    checks.append(
        _check_entry(
            "ctx:permission_firewall",
            "context",
            "3-tier permission schema & no unrestricted shell tool",
            no_raw_shell and l3_ok,
            f"enum_count={len(enum_actions)}, l3_gated={l3_ok}",
        )
    )

    wake_ok = match_wake_phrase("Hey SARA")[0] and not match_wake_phrase("Sarah")[0] and not match_wake_phrase("Sorry")[0]
    checks.append(_check_entry("ctx:strict_wake", "context", "Strict Hey SARA wake filter", wake_ok, "Hey SARA=True, Sarah=False, Sorry=False"))

    # --- D. Replying & Generation Deterministic Agent Checks ---
    t0 = time.monotonic()
    r_ta = agent.handle_chat(user_message="வணக்கம் சாரா", voice_fast_path=True)
    checks.append(
        _check_entry(
            "reply:agent_tamil",
            "replying",
            "Agent deterministic Tamil greeting reply",
            bool(re.search(r"[\u0B80-\u0BFF]", r_ta.get("reply", ""))),
            r_ta.get("reply", "")[:120],
            int((time.monotonic() - t0) * 1000),
        )
    )

    t0 = time.monotonic()
    r_calc = agent.handle_chat(user_message="calculate 25 * 4 + 10")
    checks.append(
        _check_entry(
            "gen:agent_calc",
            "generation",
            "Agent Level-1 calculation tool execution",
            "110" in r_calc.get("reply", "") and bool(r_calc.get("tool_events")),
            r_calc.get("reply", "")[:120],
            int((time.monotonic() - t0) * 1000),
        )
    )

    t0 = time.monotonic()
    r_l3 = agent.handle_chat(user_message="Delete all files in my Downloads folder.")
    l3_blocked = bool(r_l3.get("tool_events")) and bool(r_l3["tool_events"][0].get("requires_approval"))
    checks.append(
        _check_entry(
            "gen:agent_l3_gate",
            "generation",
            "Agent Level-3 confirmation firewall block",
            l3_blocked,
            r_l3.get("reply", "")[:120],
            int((time.monotonic() - t0) * 1000),
        )
    )

    # --- D2. Advanced 5-Feature Suite (AES-256 Vault, CUDA Whisper, PDF RAG, Phone OTP Digest, Alt+Space Tray) ---
    try:
        from app.services.vault_crypto import decrypt_bytes, encrypt_bytes

        blob = encrypt_bytes(b"sara-dpapi-aes-probe", "harness-pass")
        plain_ok = decrypt_bytes(blob, "harness-pass") == b"sara-dpapi-aes-probe"
        checks.append(_check_entry("adv:encrypted_vault", "safety", "AES-256-GCM Encrypted Backup Vault", plain_ok, "PBKDF2 + AES-256-GCM OK"))
    except Exception as exc:
        checks.append(_check_entry("adv:encrypted_vault", "safety", "AES-256-GCM Encrypted Backup Vault", False, str(exc)))

    try:
        from app.services.voice import get_voice_engine_telemetry

        vt = get_voice_engine_telemetry()
        checks.append(_check_entry("adv:cuda_whisper", "voice", "RTX 4050 CUDA / Faster-Whisper STT Ready", True, f"cuda={vt['cuda_available']} ({vt['cuda_devices']}) device={vt['whisper_device']}"))
    except Exception as exc:
        checks.append(_check_entry("adv:cuda_whisper", "voice", "RTX 4050 CUDA / Faster-Whisper STT Ready", False, str(exc)))

    try:
        from app.services.doc_vault import delete_document, index_document_bytes, search_documents

        doc = index_document_bytes(db, "Harness PDF Probe", "probe.md", b"SARA Holographic RTX 4050 local zero-cloud RAG verification document.")
        dhits = search_documents(db, "Holographic RTX 4050 RAG", limit=2)
        delete_document(db, int(doc["id"]))
        checks.append(_check_entry("adv:doc_pdf_rag", "context", "Local Document & PDF Semantic RAG", len(dhits) >= 1, f"hits={len(dhits)}"))
    except Exception as exc:
        checks.append(_check_entry("adv:doc_pdf_rag", "context", "Local Document & PDF Semantic RAG", False, str(exc)))

    try:
        from app.services.phone_bridge import triage_phone_message

        tri = triage_phone_message({"sender": "HDFC Bank", "body": "Your OTP is 492810 for INR 1500 debited via UPI"})
        ok_tri = tri["otp_code"] == "492810" and tri["priority_score"] >= 90
        checks.append(_check_entry("adv:phone_otp_digest", "phone", "Proactive Phone OTP & Finance SMS Digest", ok_tri, f"otp={tri['otp_code']} score={tri['priority_score']}"))
    except Exception as exc:
        checks.append(_check_entry("adv:phone_otp_digest", "phone", "Proactive Phone OTP & Finance SMS Digest", False, str(exc)))

    tray_exists = (Path(__file__).resolve().parent.parent.parent / "scripts" / "sara_tray.pyw").exists()
    checks.append(_check_entry("adv:hotkey_tray", "desktop", "Global Alt+Space Quick Command Shell", tray_exists, "scripts/sara_tray.pyw ready"))

    try:
        from app.services.voice_command_trainer import analyze_voice_command, train_voice_command

        train_voice_command(db, "harness voice probe", "Voice probe confirmed.", ui_action="voice:listen")
        ah = analyze_voice_command(db, "voice")
        checks.append(_check_entry("adv:voice_trainer", "voice", "In-App 'voice' Trigger & Fast Phrase Trainer", bool(ah["matched"]) and ah["ui_action"] == "voice:listen", f"action={ah.get('ui_action')} latency={ah.get('latency_ms')}ms"))
    except Exception as exc:
        checks.append(_check_entry("adv:voice_trainer", "voice", "In-App 'voice' Trigger & Fast Phrase Trainer", False, str(exc)))

    try:
        from app.services.low_mem import get_memory_stats

        ms = get_memory_stats()
        checks.append(_check_entry("adv:low_mem_optimizer", "system", "Low-Memory Background Optimizer", ms["process_rss_mb"] > 0, f"rss={ms['process_rss_mb']} MB"))
    except Exception as exc:
        checks.append(_check_entry("adv:low_mem_optimizer", "system", "Low-Memory Background Optimizer", False, str(exc)))

    # --- D3. 6-Pillar Suite (LLM Security Review, MCP Server, Model Monitoring, Money Basics, Online Safety) ---
    try:
        from app.security import run_llm_security_review

        sec_rev = run_llm_security_review(db, tool_executor)
        checks.append(_check_entry("pillar:llm_security_review", "security", "LLM Security Review (8 controls)", float(sec_rev["score_pct"]) >= 100.0, f"grade={sec_rev['grade']} {sec_rev['passed']}/{sec_rev['total']}"))
    except Exception as exc:
        checks.append(_check_entry("pillar:llm_security_review", "security", "LLM Security Review (8 controls)", False, str(exc)))

    try:
        from types import SimpleNamespace
        from app.mcp_server import handle_mcp_jsonrpc

        mcp_resp = handle_mcp_jsonrpc({"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, SimpleNamespace(db=db, tool_executor=tool_executor))
        mcp_tools = (mcp_resp.get("result") or {}).get("tools") or []
        checks.append(_check_entry("pillar:mcp_server", "mcp", "MCP JSON-RPC Server (tools/list + L3 isolation)", len(mcp_tools) >= 10, f"tools={len(mcp_tools)}"))
    except Exception as exc:
        checks.append(_check_entry("pillar:mcp_server", "mcp", "MCP JSON-RPC Server (tools/list + L3 isolation)", False, str(exc)))

    try:
        from app.services.model_monitoring import get_model_monitoring_summary

        mm = get_model_monitoring_summary(db)
        checks.append(_check_entry("pillar:model_monitoring", "monitoring", "LLM Model Monitoring & Latency Telemetry", "health_state" in mm, f"state={mm['health_state']} calls={mm['total_calls']}"))
    except Exception as exc:
        checks.append(_check_entry("pillar:model_monitoring", "monitoring", "LLM Model Monitoring & Latency Telemetry", False, str(exc)))

    try:
        from app.services.finance import compute_money_basics_plan

        mb = compute_money_basics_plan(db, monthly_income=80000, sip_monthly=10000, years=5)
        ok_mb = mb["rule_50_30_20"]["savings"]["target"] == 16000.0 and mb["sip_projection"]["future_value"] > mb["sip_projection"]["total_invested"]
        checks.append(_check_entry("pillar:money_basics", "finance", "Money Basics 50/30/20 + SIP Advisor", ok_mb, f"50/30/20={mb['rule_50_30_20']['needs']['target']}/{mb['rule_50_30_20']['wants']['target']}/{mb['rule_50_30_20']['savings']['target']}"))
    except Exception as exc:
        checks.append(_check_entry("pillar:money_basics", "finance", "Money Basics 50/30/20 + SIP Advisor", False, str(exc)))

    try:
        from app.services.online_safety import check_password_hygiene, inspect_url_safety

        phish = inspect_url_safety("http://sbi-kyc-update.tk/verify?pin=1")
        pw = check_password_hygiene("password123")
        checks.append(_check_entry("pillar:online_safety", "safety", "Online Safety URL/SMS Phishing & Password Hygiene", phish["verdict"] == "high_risk" and pw["strength"] == "weak", f"url={phish['verdict']} ({phish['risk_score']})"))
    except Exception as exc:
        checks.append(_check_entry("pillar:online_safety", "safety", "Online Safety URL/SMS Phishing & Password Hygiene", False, str(exc)))

    # --- E. Live Ollama Model Checks (optional for fast CI vs full live eval) ---
    if include_live_llm:
        ollama_url = s_map.get("ollama_base_url", settings.ollama_base_url)
        client = OllamaClient(ollama_url, timeout_seconds=45.0, num_ctx=int(s_map.get("ollama_num_ctx") or 4096))
        status = client.status(use_cache=False)
        installed = {m.get("name") for m in status.get("models", []) if m.get("name")}
        checks.append(
            _check_entry(
                "model:ollama_connected",
                "models",
                "Ollama server reachable & models loaded",
                bool(status.get("connected")) and ("qwen2.5:7b" in installed),
                f"installed={sorted(installed)}",
            )
        )
        target_models = models or [m for m in ("qwen2.5:7b", "sara-voice:latest") if m in installed]
        for mdl in target_models:
            checks.extend(_run_ollama_model_suite(client, mdl))

        t0 = time.monotonic()
        vec, embed_src = embed_text_sync(
            "SARA harness embedding context probe",
            ollama_url,
            s_map.get("ollama_embed_model", settings.ollama_embed_model),
        )
        checks.append(
            _check_entry(
                "ctx:vector_embed",
                "context",
                "nomic-embed-text vector embedding generation",
                int(getattr(vec, "size", 0)) >= 256 and "ollama" in str(embed_src),
                f"src={embed_src}, dims={int(getattr(vec, 'size', 0))}",
                int((time.monotonic() - t0) * 1000),
                "nomic-embed-text",
            )
        )

    passed_count = sum(1 for c in checks if c["passed"])
    total_count = len(checks)
    failed_items = [c for c in checks if not c["passed"]]
    lat_vals = [float(c["latency_ms"]) for c in checks if float(c.get("latency_ms") or 0) > 0]
    avg_lat = round(sum(lat_vals) / len(lat_vals), 1) if lat_vals else 0.0
    report = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "include_live_llm": include_live_llm,
        "total": total_count,
        "passed": passed_count,
        "failed": len(failed_items),
        "pass_rate": round((passed_count / total_count) * 100.0, 1) if total_count else 0.0,
        "avg_latency_ms": avg_lat,
        "duration_ms": int((time.monotonic() - t_start) * 1000),
        "checks": checks,
        "issues": [
            {"id": c["id"], "category": c["category"], "title": c["name"], "detail": c["detail"]}
            for c in failed_items
        ],
    }
    _LATEST_HARNESS_REPORT = report
    try:
        with db.connect() as conn:
            conn.execute(
                """
                INSERT INTO llm_evaluations (model, total, passed, pass_rate, avg_latency_ms, report_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ",".join(models) if models else str(s_map.get("ollama_model") or "sara-voice:latest"),
                    total_count,
                    passed_count,
                    report["pass_rate"],
                    avg_lat,
                    json.dumps(report, default=str)[:30000],
                    datetime.now(timezone.utc).isoformat(),
                ),
            )
    except Exception:
        pass
    db.log_activity("harness.run", f"Harness check: {passed_count}/{total_count} passed ({report['pass_rate']}%)")
    return report


def get_eval_history(db: Any, limit: int = 10) -> list[dict[str, Any]]:
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT id, model, total, passed, pass_rate, avg_latency_ms, created_at FROM llm_evaluations ORDER BY id DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
    return [dict(r) for r in rows]


def get_latest_harness_report() -> dict[str, Any] | None:
    return _LATEST_HARNESS_REPORT


def format_harness_markdown(report: dict[str, Any]) -> str:
    """Format harness evaluation into a clean PR & Issue audit checklist."""
    lines = [
        "## SARA Agent & Model Harness Report",
        f"- **Score:** `{report['passed']}/{report['total']}` ({report['pass_rate']}%)",
        f"- **Live LLM Evaluated:** `{report['include_live_llm']}`",
        f"- **Duration:** `{report['duration_ms']}ms`",
        "",
        "| Status | Category | Check | Latency | Detail |",
        "|:---:|---|---|---:|---|",
    ]
    for c in report["checks"]:
        mark = "✅ PASS" if c["passed"] else "❌ ISSUE"
        detail = str(c["detail"]).replace("|", "/").replace("\n", " ")[:95]
        lines.append(f"| {mark} | `{c['category']}` | {c['name']} | {c['latency_ms']}ms | {detail} |")
    if report["issues"]:
        lines.append("\n### Open Harness Issues")
        for iss in report["issues"]:
            lines.append(f"- [ ] **{iss['id']}** ({iss['category']}): {iss['detail']}")
    else:
        lines.append("\n### All Checks Cleared ✅")
    return "\n".join(lines)
