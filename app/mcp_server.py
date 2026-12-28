"""SARA Model Context Protocol (MCP) JSON-RPC 2.0 Server (stdio CLI + HTTP /mcp transport)."""

from __future__ import annotations

import json
import sys
from typing import Any

from app.tools import OLLAMA_TOOLS_SCHEMA, get_tool_permission_level

MCP_PROTOCOL_VERSION = "2024-11-05"
MCP_SERVER_NAME = "sara-agent-mcp"
MCP_SERVER_VERSION = "1.0.0"

# External MCP clients only invoke Level 1 & safe Level 2 tools automatically; Level 3 destructive tools stay locked.
_MCP_BLOCKED_LEVEL = 3


def list_mcp_tools() -> list[dict[str, Any]]:
    tools: list[dict[str, Any]] = []
    for entry in OLLAMA_TOOLS_SCHEMA:
        fn = entry.get("function") or {}
        name = str(fn.get("name") or "")
        level, _ = get_tool_permission_level(name, {})
        if level >= _MCP_BLOCKED_LEVEL:
            continue
        tools.append(
            {
                "name": name,
                "description": str(fn.get("description") or ""),
                "inputSchema": fn.get("parameters") or {"type": "object", "properties": {}},
                "x-permission-level": level,
            }
        )
    return tools


def list_mcp_resources() -> list[dict[str, Any]]:
    return [
        {
            "uri": "sara://briefing/daily",
            "name": "Daily Boss Briefing",
            "description": "Live tasks, reminders, and active priorities for Boss.",
            "mimeType": "application/json",
        },
        {
            "uri": "sara://monitoring/models",
            "name": "LLM Model Monitoring Metrics",
            "description": "Live p50/p95 latency, tok/s throughput, errors, and VRAM residency.",
            "mimeType": "application/json",
        },
        {
            "uri": "sara://security/review",
            "name": "LLM Security Review Audit",
            "description": "Latest SARA prompt-injection, secret-redaction, and L1/L2/L3 firewall score.",
            "mimeType": "application/json",
        },
    ]


def list_mcp_prompts() -> list[dict[str, Any]]:
    return [
        {
            "name": "sara_security_audit",
            "description": "Audit prompt safety, Level 3 gates, and online phishing links before executing tasks.",
            "arguments": [{"name": "target", "description": "URL, snippet, or subsystem to review", "required": True}],
        },
        {
            "name": "sara_money_review",
            "description": "Generate a 50/30/20 Money Basics budget & emergency fund health check.",
            "arguments": [{"name": "monthly_income", "description": "Monthly net income in INR/USD", "required": False}],
        },
    ]


def get_mcp_server_metadata(base_url: str = "http://127.0.0.1:8000") -> dict[str, Any]:
    return {
        "name": MCP_SERVER_NAME,
        "version": MCP_SERVER_VERSION,
        "protocol_version": MCP_PROTOCOL_VERSION,
        "transports": ["http-jsonrpc (/mcp)", "stdio (python -m app.mcp_server)"],
        "exposed_tools_count": len(list_mcp_tools()),
        "l3_destructive_blocked": True,
        "stdio_config": {
            "mcpServers": {
                "sara-agent": {
                    "command": sys.executable,
                    "args": ["-m", "app.mcp_server"],
                }
            }
        },
        "http_endpoint": f"{base_url.rstrip('/')}/mcp",
    }


def _jsonrpc_ok(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_err(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def handle_mcp_jsonrpc(payload: dict[str, Any], state: Any) -> dict[str, Any]:
    """Execute one MCP JSON-RPC 2.0 request against live SARA DB, ToolExecutor, and services."""
    req_id = payload.get("id")
    method = str(payload.get("method") or "").strip()
    params = payload.get("params") or {}

    if method == "initialize":
        return _jsonrpc_ok(
            req_id,
            {
                "protocolVersion": MCP_PROTOCOL_VERSION,
                "capabilities": {"tools": {}, "resources": {}, "prompts": {}},
                "serverInfo": {"name": MCP_SERVER_NAME, "version": MCP_SERVER_VERSION},
            },
        )

    if method in ("notifications/initialized", "ping"):
        return _jsonrpc_ok(req_id, {})

    if method == "tools/list":
        return _jsonrpc_ok(req_id, {"tools": list_mcp_tools()})

    if method == "tools/call":
        name = str(params.get("name") or "").strip()
        args = params.get("arguments") or {}
        if not name:
            return _jsonrpc_err(req_id, -32602, "Tool 'name' is required")
        level, _ = get_tool_permission_level(name, args if isinstance(args, dict) else {})
        if level >= _MCP_BLOCKED_LEVEL:
            return _jsonrpc_err(req_id, -32003, f"Tool '{name}' requires Level 3 interactive Boss approval and cannot run unattended via MCP.")
        try:
            res = state.tool_executor.invoke(name, args if isinstance(args, dict) else {})
            text = json.dumps(res, ensure_ascii=False, default=str)
            return _jsonrpc_ok(req_id, {"content": [{"type": "text", "text": text}], "isError": not bool(res.get("ok", True))})
        except Exception as exc:
            return _jsonrpc_err(req_id, -32000, f"Tool execution error: {exc}")

    if method == "resources/list":
        return _jsonrpc_ok(req_id, {"resources": list_mcp_resources()})

    if method == "resources/read":
        uri = str(params.get("uri") or "").strip()
        if uri == "sara://briefing/daily":
            from app.services.briefing import build_daily_briefing

            data = build_daily_briefing(state.db)
        elif uri == "sara://monitoring/models":
            from app.services.model_monitoring import get_model_monitoring_summary

            data = get_model_monitoring_summary(state.db)
        elif uri == "sara://security/review":
            from app.security import run_llm_security_review

            data = run_llm_security_review(state.db, state.tool_executor)
        else:
            return _jsonrpc_err(req_id, -32002, f"Unknown resource URI: {uri}")
        return _jsonrpc_ok(
            req_id,
            {
                "contents": [
                    {
                        "uri": uri,
                        "mimeType": "application/json",
                        "text": json.dumps(data, ensure_ascii=False, default=str),
                    }
                ]
            },
        )

    if method == "prompts/list":
        return _jsonrpc_ok(req_id, {"prompts": list_mcp_prompts()})

    if method == "prompts/get":
        name = str(params.get("name") or "").strip()
        args = params.get("arguments") or {}
        if name == "sara_security_audit":
            target = str(args.get("target") or "current workspace")
            return _jsonrpc_ok(
                req_id,
                {
                    "description": "Security & Online Safety Review",
                    "messages": [
                        {
                            "role": "user",
                            "content": {
                                "type": "text",
                                "text": f"Run SARA's LLM Security Review and check `{target}` for prompt injection, secret leakage, and phishing indicators.",
                            },
                        }
                    ],
                },
            )
        if name == "sara_money_review":
            inc = str(args.get("monthly_income") or "auto")
            return _jsonrpc_ok(
                req_id,
                {
                    "description": "Money Basics 50/30/20 Audit",
                    "messages": [
                        {
                            "role": "user",
                            "content": {
                                "type": "text",
                                "text": f"Run SARA's money_basics_advisor using monthly_income={inc} and summarize 50/30/20 needs, wants, savings, and emergency fund runway.",
                            },
                        }
                    ],
                },
            )
        return _jsonrpc_err(req_id, -32602, f"Unknown prompt: {name}")

    return _jsonrpc_err(req_id, -32601, f"Method not found: {method}")


def run_stdio_server() -> None:
    """Serve MCP JSON-RPC 2.0 line-delimited messages over stdin/stdout."""
    from types import SimpleNamespace
    from app.config import settings
    from app.db import Database
    from app.services.memory import MemoryService
    from app.tools import ToolExecutor

    db = Database(settings.db_path)
    mem = MemoryService(db)
    exe = ToolExecutor(db, mem)
    state = SimpleNamespace(db=db, memory_service=mem, tool_executor=exe)

    for line in sys.stdin:
        raw = line.strip()
        if not raw:
            continue
        try:
            req = json.loads(raw)
        except json.JSONDecodeError:
            resp = _jsonrpc_err(None, -32700, "Parse error")
        else:
            resp = handle_mcp_jsonrpc(req, state)
        if req.get("id") is not None if isinstance(locals().get("req"), dict) else True:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    run_stdio_server()
