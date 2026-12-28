"""Real LLM Model Monitoring: latency percentiles, tokens/sec throughput, errors, and VRAM residency."""

from __future__ import annotations

import statistics
from typing import Any

from app.config import settings
from app.db import utc_now
from app.net import get_client


def record_model_inference(
    db: Any,
    *,
    model: str,
    prompt_tokens: int = 0,
    eval_tokens: int = 0,
    eval_duration_ns: int = 0,
    latency_ms: float = 0.0,
    fallback_used: bool = False,
    ok: bool = True,
    error_msg: str = "",
) -> None:
    """Persist real per-inference model telemetry without raising on logging errors."""
    try:
        tok_s = 0.0
        if eval_tokens > 0 and eval_duration_ns > 0:
            tok_s = round(eval_tokens / (eval_duration_ns / 1_000_000_000.0), 2)
        elif eval_tokens > 0 and latency_ms > 0:
            tok_s = round(eval_tokens / (latency_ms / 1000.0), 2)

        with db.connect() as conn:
            conn.execute(
                """
                INSERT INTO model_telemetry (
                    model, prompt_tokens, eval_tokens, tokens_per_sec,
                    latency_ms, fallback_used, ok, error_msg, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(model or "unknown")[:120],
                    max(0, int(prompt_tokens)),
                    max(0, int(eval_tokens)),
                    float(tok_s),
                    round(max(0.0, float(latency_ms)), 2),
                    1 if fallback_used else 0,
                    1 if ok else 0,
                    str(error_msg or "")[:240],
                    utc_now(),
                ),
            )
    except Exception:
        pass


def fetch_ollama_resident_models(ollama_url: str | None = None) -> list[dict[str, Any]]:
    """Query Ollama /api/ps for currently loaded VRAM/RAM models."""
    base = (ollama_url or settings.ollama_base_url or "http://127.0.0.1:11434").rstrip("/")
    try:
        resp = get_client().get(f"{base}/api/ps", timeout=1.0)
        if resp.status_code == 200:
            out = []
            for m in (resp.json().get("models") or []):
                out.append(
                    {
                        "name": m.get("name") or m.get("model") or "",
                        "size_mb": round(float(m.get("size") or 0) / (1024**2), 1),
                        "size_vram_mb": round(float(m.get("size_vram") or 0) / (1024**2), 1),
                        "expires_at": m.get("expires_at") or "",
                    }
                )
            return out
    except Exception:
        pass
    return []


def _percentile(sorted_vals: list[float], pct: float) -> float:
    if not sorted_vals:
        return 0.0
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 1)
    idx = (len(sorted_vals) - 1) * (pct / 100.0)
    lo = int(idx)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = idx - lo
    return round(sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac, 1)


def get_model_monitoring_summary(db: Any, ollama_url: str | None = None, limit: int = 200) -> dict[str, Any]:
    """Compute aggregated p50/p95 latency, tok/s throughput, error rate, and drift alerts."""
    with db.connect() as conn:
        rows = conn.execute(
            "SELECT * FROM model_telemetry ORDER BY id DESC LIMIT ?",
            (max(10, int(limit)),),
        ).fetchall()

    total = len(rows)
    latencies = sorted(float(r["latency_ms"]) for r in rows if float(r["latency_ms"]) > 0)
    tok_speeds = [float(r["tokens_per_sec"]) for r in rows if float(r["tokens_per_sec"]) > 0]
    errors = sum(1 for r in rows if int(r["ok"]) == 0)
    fallbacks = sum(1 for r in rows if int(r["fallback_used"]) == 1)

    by_model_map: dict[str, dict[str, Any]] = {}
    for r in rows:
        m = str(r["model"])
        entry = by_model_map.setdefault(
            m,
            {"model": m, "calls": 0, "errors": 0, "latencies": [], "tok_speeds": [], "eval_tokens": 0},
        )
        entry["calls"] += 1
        if int(r["ok"]) == 0:
            entry["errors"] += 1
        if float(r["latency_ms"]) > 0:
            entry["latencies"].append(float(r["latency_ms"]))
        if float(r["tokens_per_sec"]) > 0:
            entry["tok_speeds"].append(float(r["tokens_per_sec"]))
        entry["eval_tokens"] += int(r["eval_tokens"])

    by_model: list[dict[str, Any]] = []
    for item in by_model_map.values():
        lats = sorted(item["latencies"])
        spds = item["tok_speeds"]
        by_model.append(
            {
                "model": item["model"],
                "calls": item["calls"],
                "errors": item["errors"],
                "avg_latency_ms": round(statistics.mean(lats), 1) if lats else 0.0,
                "p95_latency_ms": _percentile(lats, 95),
                "avg_tok_per_sec": round(statistics.mean(spds), 1) if spds else 0.0,
                "eval_tokens": item["eval_tokens"],
            }
        )
    by_model.sort(key=lambda x: x["calls"], reverse=True)

    err_rate = round((errors / total) * 100.0, 1) if total else 0.0
    fb_rate = round((fallbacks / total) * 100.0, 1) if total else 0.0
    p50 = _percentile(latencies, 50)
    p95 = _percentile(latencies, 95)
    avg_tps = round(statistics.mean(tok_speeds), 1) if tok_speeds else 0.0

    health_state = "HEALTHY"
    alerts: list[str] = []
    if total == 0:
        health_state = "IDLE_NO_SAMPLES"
    else:
        if err_rate >= 20.0:
            health_state = "DEGRADED"
            alerts.append(f"High model error rate: {err_rate}%")
        if p95 > 12000:
            health_state = "SLOW_TAIL"
            alerts.append(f"High p95 tail latency ({p95} ms) — lower num_ctx or evict background VRAM")
        if fb_rate >= 50.0:
            alerts.append(f"Fallback ratio {fb_rate}% — check local Ollama availability")

    smap = db.get_settings_map()
    resolved_url = ollama_url or smap.get("ollama_base_url") or settings.ollama_base_url
    resident = fetch_ollama_resident_models(resolved_url)

    return {
        "health_state": health_state,
        "total_calls": total,
        "error_count": errors,
        "error_rate_pct": err_rate,
        "fallback_rate_pct": fb_rate,
        "p50_latency_ms": p50,
        "p95_latency_ms": p95,
        "avg_tokens_per_sec": avg_tps,
        "resident_models": resident,
        "by_model": by_model,
        "alerts": alerts,
        "recent_events": [
            {
                "id": int(r["id"]),
                "model": r["model"],
                "tokens_per_sec": r["tokens_per_sec"],
                "latency_ms": r["latency_ms"],
                "ok": bool(r["ok"]),
                "fallback_used": bool(r["fallback_used"]),
                "created_at": r["created_at"],
            }
            for r in rows[:12]
        ],
    }
