"""Single-instance headless launcher with sleek dark loading dialog for SARA AGENT."""

from __future__ import annotations

import argparse
import ctypes
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

HEALTH_URL = "http://127.0.0.1:8000/health"
APP_URL = "http://127.0.0.1:8000"


def _is_server_alive(timeout: float = 0.45) -> bool:
    try:
        with urllib.request.urlopen(HEALTH_URL, timeout=timeout) as resp:
            return resp.status == 200
    except Exception:
        return False


def _acquire_single_instance_mutex() -> tuple[Any, bool]:
    """Acquire a Windows named mutex so only ONE SARA launcher/server starts at logon."""
    if sys.platform != "win32":
        return None, True
    handle = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\SARA_AGENT_BOOTSTRAP_MUTEX")
    err = ctypes.windll.kernel32.GetLastError()
    # ERROR_ALREADY_EXISTS = 183
    return handle, (err != 183)


def _find_pythonw() -> str:
    exe = Path(sys.executable)
    if exe.name.lower() == "pythonw.exe" and exe.exists():
        return str(exe)
    cand = exe.with_name("pythonw.exe")
    if cand.exists():
        return str(cand)
    default_pw = Path(r"C:\Users\hogri\AppData\Local\Python\pythoncore-3.12-64\pythonw.exe")
    if default_pw.exists():
        return str(default_pw)
    return sys.executable


def _spawn_background_server() -> None:
    data_dir = ROOT / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    out_log = (data_dir / "autostart.log").open("a", encoding="utf-8", errors="ignore")
    err_log = (data_dir / "autostart.err.log").open("a", encoding="utf-8", errors="ignore")
    flags = 0
    if sys.platform == "win32":
        flags = (
            getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_BREAKAWAY_FROM_JOB", 0x01000000)
        )
    subprocess.Popen(
        [
            _find_pythonw(),
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "0.0.0.0",
            "--port",
            "8000",
            "--workers",
            "1",
            "--no-access-log",
            "--limit-concurrency",
            "64",
        ],
        cwd=str(ROOT),
        stdout=out_log,
        stderr=err_log,
        stdin=subprocess.DEVNULL,
        creationflags=flags,
        close_fds=True,
    )


def _open_or_focus_hud() -> None:
    try:
        from app.services.wake_word import open_sara_app

        open_sara_app(APP_URL, fullscreen=False)
    except Exception:
        pass


def _ensure_hotkey_tray_running() -> None:
    """Ensure the Alt+Space quick-command shell runs silently once alongside SARA."""
    tray_script = ROOT / "scripts" / "sara_tray.pyw"
    if not tray_script.exists() or sys.platform != "win32":
        return
    try:
        handle = ctypes.windll.kernel32.CreateMutexW(None, False, "Local\\SARA_AGENT_TRAY_MUTEX")
        err = ctypes.windll.kernel32.GetLastError()
        if err == 183:  # Already running
            return
        ctypes.windll.kernel32.CloseHandle(handle)
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) | getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        subprocess.Popen([_find_pythonw(), str(tray_script)], cwd=str(ROOT), creationflags=flags, close_fds=True)
    except Exception:
        pass


def _run_with_loading_dialog(open_hud: bool = True) -> None:
    import tkinter as tk

    root = tk.Tk()
    root.title("SARA AGENT")
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.configure(bg="#050914")

    w, h = 380, 148
    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()
    root.geometry(f"{w}x{h}+{(sw - w) // 2}+{(sh - h) // 2}")

    border = tk.Frame(root, bg="#39D9FF", padx=1, pady=1)
    border.pack(fill="both", expand=True)
    inner = tk.Frame(border, bg="#0C1423", padx=20, pady=18)
    inner.pack(fill="both", expand=True)

    tk.Label(inner, text="SARA // HOLOGRAPHIC CORE", fg="#39D9FF", bg="#0C1423", font=("Segoe UI", 12, "bold")).pack(anchor="w")
    status_var = tk.StringVar(value="Initializing single-instance background core...")
    tk.Label(inner, textvariable=status_var, fg="#8D9BB1", bg="#0C1423", font=("Segoe UI", 9)).pack(anchor="w", pady=(6, 12))

    track = tk.Frame(inner, bg="#040711", height=6)
    track.pack(fill="x")
    bar = tk.Frame(track, bg="#39D9FF", height=6, width=40)
    bar.place(x=0, y=0)

    state = {"pct": 15, "done": False}

    def _poll() -> None:
        if state["done"]:
            return
        if _is_server_alive(timeout=0.35):
            state["done"] = True
            bar.place(x=0, y=0, width=338)
            status_var.set("Core online. Opening HUD...")
            root.update_idletasks()
            if open_hud:
                _open_or_focus_hud()
            root.after(250, root.destroy)
            return
        state["pct"] = min(310, state["pct"] + 16)
        bar.place(x=0, y=0, width=state["pct"])
        root.after(160, _poll)

    def _timeout_guard() -> None:
        time.sleep(20.0)
        if not state["done"]:
            state["done"] = True
            try:
                root.after(0, root.destroy)
            except Exception:
                pass

    threading.Thread(target=_timeout_guard, daemon=True).start()
    root.after(120, _poll)
    root.mainloop()


def main() -> None:
    parser = argparse.ArgumentParser(description="SARA single-instance launcher")
    parser.add_argument("--startup", action="store_true", help="Windows logon mode: ensure single background server")
    parser.add_argument("--silent", action="store_true", help="Skip loading splash dialog")
    parser.add_argument("--no-browser", action="store_true", help="Do not open Edge/Chrome window")
    args = parser.parse_args()

    _mutex_handle, acquired = _acquire_single_instance_mutex()
    _ensure_hotkey_tray_running()
    if _is_server_alive():
        if not args.startup and not args.no_browser:
            _open_or_focus_hud()
        return

    if not acquired:
        # Another launcher is already booting the server cleanly
        for _ in range(40):
            if _is_server_alive(timeout=0.3):
                if not args.startup and not args.no_browser:
                    _open_or_focus_hud()
                return
            time.sleep(0.25)
        return

    _spawn_background_server()

    if args.silent or args.startup:
        for _ in range(60):
            if _is_server_alive(timeout=0.35):
                return
            time.sleep(0.25)
        return

    _run_with_loading_dialog(open_hud=(not args.no_browser))


if __name__ == "__main__":
    main()
