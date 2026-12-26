"""Low-Memory Background Optimizer for 24/7 Windows Startup-to-Shutdown Operation."""

from __future__ import annotations

import ctypes
import gc
import sys
from typing import Any

import psutil


def get_memory_stats() -> dict[str, Any]:
    proc = psutil.Process()
    rss_mb = round(proc.memory_info().rss / (1024**2), 1)
    vm = psutil.virtual_memory()
    return {
        "process_rss_mb": rss_mb,
        "system_ram_used_gb": round(vm.used / (1024**3), 2),
        "system_ram_total_gb": round(vm.total / (1024**3), 2),
        "system_ram_percent": round(float(vm.percent), 1),
    }


def trim_process_memory() -> dict[str, Any]:
    """Collect Python garbage and trim idle Win32 working set pages safely."""
    before = get_memory_stats()["process_rss_mb"]
    gc.collect()
    if sys.platform == "win32":
        try:
            k32 = ctypes.windll.kernel32
            psapi = ctypes.windll.psapi
            handle = k32.GetCurrentProcess()
            psapi.EmptyWorkingSet(handle)
        except Exception:
            pass
    after = get_memory_stats()["process_rss_mb"]
    return {
        "ok": True,
        "before_rss_mb": before,
        "after_rss_mb": after,
        "reclaimed_mb": round(max(0.0, before - after), 1),
    }


def apply_low_memory_profile(db: Any, enabled: bool = True) -> dict[str, Any]:
    """Tune settings for crisp low-RAM boot-to-shutdown execution without sacrificing fast replies."""
    db.set_setting("low_memory_mode", "true" if enabled else "false")
    if enabled:
        # Keep Ollama resident only briefly when active (5m) so 4.7GB isn't pinned while idle
        db.set_setting("ollama_keep_alive", "5m")
        db.set_setting("ollama_num_ctx", "4096")
    trim_res = trim_process_memory()
    return {
        "low_memory_mode": enabled,
        "ollama_keep_alive": db.get_settings_map().get("ollama_keep_alive", "5m"),
        **trim_res,
    }
