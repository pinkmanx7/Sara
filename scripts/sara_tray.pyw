"""Native Windows Global Hotkey (Alt+Space) Quick Command Launcher Shell for SARA."""

from __future__ import annotations

import ctypes
import json
import sys
import threading
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

API_BASE = "http://127.0.0.1:8000"
HOTKEY_ID = 101
MOD_ALT = 0x0001
VK_SPACE = 0x20


def _focus_main_sara() -> None:
    try:
        from app.services.wake_word import open_sara_app

        open_sara_app(API_BASE, fullscreen=False)
    except Exception:
        pass


def _send_quick_command(text: str) -> str:
    req = urllib.request.Request(
        f"{API_BASE}/api/chat",
        data=json.dumps({"message": text}).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=15.0) as resp:
        data = json.loads(resp.read().decode("utf-8"))
        return str(data.get("reply") or "Done.")


def run_hotkey_tray_shell() -> None:
    """Register global Alt+Space hotkey on Windows and show a frameless dark quick command overlay."""
    import tkinter as tk

    root = tk.Tk()
    root.title("SARA // Quick Command")
    root.overrideredirect(True)
    root.attributes("-topmost", True)
    root.configure(bg="#050914")
    root.withdraw()

    w, h = 520, 132
    sw = root.winfo_screenwidth()
    sh = root.winfo_screenheight()
    root.geometry(f"{w}x{h}+{(sw - w) // 2}+{int(sh * 0.24)}")

    frame = tk.Frame(root, bg="#39D9FF", padx=1, pady=1)
    frame.pack(fill="both", expand=True)
    inner = tk.Frame(frame, bg="#0C1423", padx=16, pady=12)
    inner.pack(fill="both", expand=True)

    top_row = tk.Frame(inner, bg="#0C1423")
    top_row.pack(fill="x")
    tk.Label(top_row, text="SARA // ALT+SPACE COMMAND BAR", fg="#39D9FF", bg="#0C1423", font=("Segoe UI", 9, "bold")).pack(side="left")
    tk.Button(top_row, text="Open Full HUD", command=lambda: (root.withdraw(), _focus_main_sara()), bg="#121F32", fg="#F4F8FF", bd=0, padx=8, font=("Segoe UI", 8)).pack(side="right")

    entry = tk.Entry(inner, bg="#040711", fg="#F4F8FF", insertbackground="#39D9FF", relief="flat", font=("Segoe UI", 12))
    entry.pack(fill="x", pady=(8, 6), ipady=5)

    reply_var = tk.StringVar(value="Type any command or press Esc to hide.")
    tk.Label(inner, textvariable=reply_var, fg="#8D9BB1", bg="#0C1423", anchor="w", font=("Segoe UI", 9)).pack(fill="x")

    def _submit(_ev=None) -> None:
        q = entry.get().strip()
        if not q:
            return
        reply_var.set("Executing via SARA core...")
        entry.delete(0, tk.END)

        def _worker() -> None:
            try:
                ans = _send_quick_command(q)
            except Exception as exc:
                ans = f"Offline or error: {exc}"
            root.after(0, lambda: reply_var.set(ans[:110]))

        threading.Thread(target=_worker, daemon=True).start()

    entry.bind("<Return>", _submit)
    root.bind("<Escape>", lambda _e: root.withdraw())

    def _toggle_popup() -> None:
        if root.state() == "withdrawn":
            root.deiconify()
            root.lift()
            entry.focus_force()
        else:
            root.withdraw()

    if sys.platform == "win32":
        def _hotkey_listener() -> None:
            user32 = ctypes.windll.user32
            if not user32.RegisterHotKey(None, HOTKEY_ID, MOD_ALT, VK_SPACE):
                return
            try:
                from ctypes import wintypes

                msg = wintypes.MSG()
                while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                    if msg.message == 0x0312 and msg.wParam == HOTKEY_ID:
                        root.after(0, _toggle_popup)
            finally:
                user32.UnregisterHotKey(None, HOTKEY_ID)

        threading.Thread(target=_hotkey_listener, daemon=True).start()

    root.mainloop()


if __name__ == "__main__":
    run_hotkey_tray_shell()
