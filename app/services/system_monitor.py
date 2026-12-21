"""Real Windows & NVIDIA GPU hardware telemetry collector (never fabricates readings)."""

from __future__ import annotations

import subprocess
import time
from typing import Any

import psutil

_LAST_NET_SAMPLE: dict[str, float] = {"ts": 0.0, "sent": 0.0, "recv": 0.0}


def read_nvidia_gpu() -> dict[str, Any]:
    """Query local NVIDIA GPU via nvidia-smi without blocking the event loop."""
    try:
        proc = subprocess.run(
            [
                "nvidia-smi",
                "--query-gpu=name,utilization.gpu,memory.used,memory.total,temperature.gpu",
                "--format=csv,noheader,nounits",
            ],
            capture_output=True,
            text=True,
            timeout=2.0,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            first_line = proc.stdout.strip().splitlines()[0]
            parts = [p.strip() for p in first_line.split(",")]
            if len(parts) >= 5:
                vram_used = float(parts[2])
                vram_total = float(parts[3])
                return {
                    "available": True,
                    "name": parts[0],
                    "utilization_percent": round(float(parts[1]), 1),
                    "vram_used_mb": round(vram_used, 0),
                    "vram_total_mb": round(vram_total, 0),
                    "vram_percent": round((vram_used / vram_total) * 100.0, 1) if vram_total > 0 else 0.0,
                    "temperature_c": round(float(parts[4]), 0),
                }
    except Exception:
        pass
    return {
        "available": False,
        "name": "GPU telemetry unavailable",
        "utilization_percent": None,
        "vram_used_mb": None,
        "vram_total_mb": None,
        "vram_percent": None,
        "temperature_c": None,
    }


def collect_hardware_telemetry(anchor_path: str = "D:\\") -> dict[str, Any]:
    """Collect real CPU, GPU, RAM, Storage, and Network counters via psutil + nvidia-smi."""
    vm = psutil.virtual_memory()
    cpu_pct = round(float(psutil.cpu_percent(interval=None)), 1)
    freq = psutil.cpu_freq()
    disk = psutil.disk_usage(anchor_path or "/")
    net = psutil.net_io_counters()
    now = time.monotonic()

    prev_ts = _LAST_NET_SAMPLE["ts"]
    dt = max(0.2, now - prev_ts) if prev_ts > 0 else 1.0
    upload_kbps = round(max(0.0, (net.bytes_sent - _LAST_NET_SAMPLE["sent"]) / dt / 1024.0), 1) if prev_ts > 0 else 0.0
    download_kbps = round(max(0.0, (net.bytes_recv - _LAST_NET_SAMPLE["recv"]) / dt / 1024.0), 1) if prev_ts > 0 else 0.0
    _LAST_NET_SAMPLE["ts"] = now
    _LAST_NET_SAMPLE["sent"] = float(net.bytes_sent)
    _LAST_NET_SAMPLE["recv"] = float(net.bytes_recv)

    return {
        "cpu": {
            "percent": cpu_pct,
            "cores_logical": psutil.cpu_count(logical=True) or 0,
            "freq_mhz": round(float(freq.current), 0) if freq else None,
        },
        "gpu": read_nvidia_gpu(),
        "ram": {
            "percent": round(float(vm.percent), 1),
            "used_gb": round(vm.used / (1024**3), 2),
            "total_gb": round(vm.total / (1024**3), 2),
        },
        "storage": {
            "percent": round(float(disk.percent), 1),
            "used_gb": round(disk.used / (1024**3), 1),
            "total_gb": round(disk.total / (1024**3), 1),
            "free_gb": round(disk.free / (1024**3), 1),
        },
        "network": {
            "sent_mb": round(net.bytes_sent / (1024**2), 1),
            "recv_mb": round(net.bytes_recv / (1024**2), 1),
            "upload_kbps": upload_kbps,
            "download_kbps": download_kbps,
        },
    }
