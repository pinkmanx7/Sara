"""Termux Hardware Sync & Guild Agent for Android.

Run inside Termux on your phone to stream 100% original hardware details
(manufacturer, model, Android OS, battery %, network) to SARA AGENT on PC
and execute Guild commands:

    python scripts/termux_phone_sync.py --server http://10.136.133.69:8000 --token <X-Sara-Phone-Token>
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
import urllib.request


def _cmd(args: list[str]) -> str:
    try:
        return subprocess.check_output(args, stderr=subprocess.DEVNULL, text=True, timeout=3).strip()
    except Exception:
        return ""


def read_android_hardware() -> dict[str, str]:
    mfg = _cmd(["getprop", "ro.product.manufacturer"]) or "Android"
    model = _cmd(["getprop", "ro.product.model"]) or _cmd(["getprop", "ro.product.device"]) or "Unknown"
    os_ver = _cmd(["getprop", "ro.build.version.release"]) or ""
    sdk = _cmd(["getprop", "ro.build.version.sdk"]) or ""
    bat_str = "--"
    bat_raw = _cmd(["termux-battery-status"])
    if bat_raw:
        try:
            b = json.loads(bat_raw)
            pct = b.get("percentage", "--")
            chg = " ⚡" if str(b.get("status", "")).upper() == "CHARGING" else ""
            bat_str = f"{pct}%{chg}"
        except Exception:
            pass
    name = f"{mfg.capitalize()} {model}".strip() if mfg.lower() not in model.lower() else model
    os_label = f"Android {os_ver} (SDK {sdk})".strip() if os_ver else "Android"
    return {
        "device_name": name,
        "device_model": model,
        "manufacturer": mfg,
        "os_version": os_label,
        "battery": bat_str,
        "network": "Termux Live",
    }


def push_device(server: str, token: str) -> dict:
    payload = read_android_hardware()
    req = urllib.request.Request(
        f"{server.rstrip('/')}/api/phone/device",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "X-Sara-Phone-Token": token},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=8) as resp:
        return json.loads(resp.read().decode("utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser(description="Sync original Android Termux hardware details to SARA AGENT")
    parser.add_argument("--server", default="http://127.0.0.1:8000", help="PC or Termux SARA server URL")
    parser.add_argument("--token", required=True, help="X-Sara-Phone-Token from PC Settings -> Phone Sync")
    parser.add_argument("--interval", type=int, default=30, help="Refresh interval seconds (0 = run once)")
    args = parser.parse_args()

    while True:
        try:
            res = push_device(args.server, args.token)
            print("Synced original phone details:", res.get("phone_device"))
        except Exception as exc:
            print("Sync error:", exc)
        if args.interval <= 0:
            break
        time.sleep(args.interval)


if __name__ == "__main__":
    main()
