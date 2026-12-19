"""Standalone Always-On 'SARA' Wake-Word Daemon.

Runs passively on Windows even when SARA AGENT is closed.
Say "SARA" (or "Hey SARA") to auto-start the server if needed and open the app!

Usage:
    python scripts/sara_wake_listener.py            # Listen for "SARA"
    python scripts/sara_wake_listener.py --calibrate # Train/calibrate your voice threshold
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.config import settings
from app.db import Database
from app.services.wake_word import WakeWordListener, open_sara_app


def ensure_server_running(port: int = 8000) -> None:
    health_url = f"http://127.0.0.1:{port}/api/health"
    try:
        with urllib.request.urlopen(health_url, timeout=1.5) as r:
            if r.status == 200:
                return
    except Exception:
        pass
    subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", str(port)],
        cwd=str(ROOT),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(20):
        try:
            with urllib.request.urlopen(health_url, timeout=1.0) as r:
                if r.status == 200:
                    return
        except Exception:
            time.sleep(0.5)


def main() -> None:
    parser = argparse.ArgumentParser(description="SARA Wake-Word Listener")
    parser.add_argument("--calibrate", action="store_true", help="Say 'SARA' to train your personal mic threshold")
    args = parser.parse_args()

    db = Database(settings.db_path)
    listener = WakeWordListener(db=db)

    if args.calibrate:
        print("Speak clearly: say 'SARA' in the next 2.5 seconds...")
        res = listener.calibrate_once(seconds=2.5)
        print("Calibration result:", res)
        return

    print("SARA Wake-Word Daemon listening for 'SARA' (Ctrl+C to stop)...")
    listener.start()
    prev_count = 0
    try:
        while True:
            if listener.trigger_count > prev_count:
                prev_count = listener.trigger_count
                print(f"[WAKE] Detected '{listener.last_heard}' -> opening SARA AGENT app...")
                ensure_server_running(settings.port)
                open_sara_app(f"http://127.0.0.1:{settings.port}")
            time.sleep(0.5)
    except KeyboardInterrupt:
        listener.stop()


if __name__ == "__main__":
    main()
