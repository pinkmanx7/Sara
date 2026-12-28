"""Low-Memory Background Optimizer for 24/7 Windows Startup-to-Shutdown Operation."""

from __future__ import annotations

import ctypes
import gc
import sys
from typing import Any

import psutil


def get_memory_stats() -> dict[str, Any]:
    proc = psutil.Process()
    mi = proc.memory_info()
    rss_mb = round(mi.rss / (1024**2), 1)
    priv_mb = round(getattr(mi, "private", mi.rss) / (1024**2), 1)
    vm = psutil.virtual_memory()
    return {
        "process_rss_mb": rss_mb,
        "process_private_mb": priv_mb,
        "system_ram_used_gb": round(vm.used / (1024**3), 2),
        "system_ram_total_gb": round(vm.total / (1024**3), 2),
        "system_ram_percent": round(float(vm.percent), 1),
    }


def trim_process_memory(deep: bool = False, max_voice_idle_seconds: float = 90.0) -> dict[str, Any]:
    """Unload idle voice/TTS models, run GC, and trim Win32 working set pages safely."""
    before = get_memory_stats()["process_rss_mb"]
    voice_unload: dict[str, Any] = {}
    try:
        from app.services.voice import unload_idle_voice_models

        voice_unload = unload_idle_voice_models(max_idle_seconds=max_voice_idle_seconds, force=deep)
    except Exception:
        pass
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
        "voice_models": voice_unload,
    }


def apply_low_memory_profile(
    db: Any,
    enabled: bool = True,
    stop_continuous_mic: bool = True,
    wake_listener: Any = None,
) -> dict[str, Any]:
    """Tune settings for crisp low-RAM boot-to-shutdown execution and release idle audio/LLM RAM."""
    db.set_setting("low_memory_mode", "true" if enabled else "false")
    if enabled:
        db.set_setting("ollama_keep_alive", "5m")
        db.set_setting("ollama_num_ctx", "4096")
    mic_stopped = False
    if stop_continuous_mic:
        db.set_setting("wake_word_enabled", "false")
        if wake_listener is not None:
            try:
                wake_listener.stop()
                mic_stopped = True
            except Exception:
                pass
    trim_res = trim_process_memory(deep=True)
    return {
        "low_memory_mode": enabled,
        "eco_mic_enabled": stop_continuous_mic,
        "mic_stopped": mic_stopped,
        "ollama_keep_alive": db.get_settings_map().get("ollama_keep_alive", "5m"),
        **trim_res,
    }
