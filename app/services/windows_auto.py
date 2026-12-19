"""Phase 6: Safe, Whitelisted Windows Desktop Automation (Apps, Volume, Media, Screenshot, Clipboard)."""

from __future__ import annotations

import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from app.config import BASE_DIR

ALLOWED_WIN_APPS: dict[str, list[str]] = {
    "sara": ["msedge", "--app=http://127.0.0.1:8000"],
    "notepad": ["notepad.exe"],
    "calculator": ["calc.exe"],
    "calc": ["calc.exe"],
    "explorer": ["explorer.exe"],
    "paint": ["mspaint.exe"],
    "cmd": ["cmd.exe"],
    "powershell": ["powershell.exe"],
    "terminal": ["wt.exe"],
    "edge": ["msedge.exe"],
    "browser": ["msedge.exe"],
    "chrome": ["chrome.exe"],
    "vscode": ["code"],
    "code": ["code"],
    "taskmgr": ["taskmgr.exe"],
}


def launch_windows_app(app_name: str) -> dict[str, Any]:
    """Launch a safe whitelisted Windows application by friendly name."""
    key = app_name.strip().lower()
    if key not in ALLOWED_WIN_APPS:
        return {
            "ok": False,
            "error": f"App '{app_name}' is not in the Windows automation allowlist ({', '.join(sorted(ALLOWED_WIN_APPS))}).",
        }
    if sys.platform != "win32":
        return {"ok": False, "error": "Windows automation requires Win32."}

    cmd = list(ALLOWED_WIN_APPS[key])
    exe = cmd[0]
    if exe == "msedge":
        for cand in (
            shutil.which("msedge"),
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ):
            if cand and Path(cand).exists():
                cmd[0] = cand
                break
    elif exe == "chrome.exe":
        for cand in (
            shutil.which("chrome"),
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        ):
            if cand and Path(cand).exists():
                cmd[0] = cand
                break

    try:
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True, "action": "launch_app", "app": key, "command": cmd[0]}
    except Exception as exc:
        return {"ok": False, "action": "launch_app", "app": key, "error": str(exc)}


def control_volume(action: str, level: int | None = None) -> dict[str, Any]:
    """Control Windows master audio volume (up, down, mute, unmute, set 0..100)."""
    if sys.platform != "win32":
        return {"ok": False, "error": "Windows volume control requires Win32."}
    act = action.strip().lower()
    try:
        import pythoncom
        from ctypes import POINTER, cast
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioEndpointVolume

        pythoncom.CoInitialize()
        try:
            devices = AudioUtilities.GetSpeakers()
            interface = devices.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
            vol = cast(interface, POINTER(IAudioEndpointVolume))
            if act == "mute":
                vol.SetMute(1, None)
            elif act == "unmute":
                vol.SetMute(0, None)
            elif act == "set" and level is not None:
                clamped = max(0, min(100, int(level)))
                vol.SetMasterVolumeLevelScalar(clamped / 100.0, None)
            elif act == "up":
                cur = float(vol.GetMasterVolumeLevelScalar())
                vol.SetMasterVolumeLevelScalar(min(1.0, cur + 0.1), None)
            elif act == "down":
                cur = float(vol.GetMasterVolumeLevelScalar())
                vol.SetMasterVolumeLevelScalar(max(0.0, cur - 0.1), None)
            final_pct = round(float(vol.GetMasterVolumeLevelScalar()) * 100)
            muted = bool(vol.GetMute())
            return {"ok": True, "action": f"volume_{act}", "volume_percent": final_pct, "muted": muted}
        finally:
            pythoncom.CoUninitialize()
    except Exception as exc:
        # PyAutoGUI media-key fallback
        try:
            import pyautogui
            keymap = {"up": "volumeup", "down": "volumedown", "mute": "volumemute", "unmute": "volumemute"}
            if act in keymap:
                pyautogui.press(keymap[act])
                return {"ok": True, "action": f"volume_{act}", "fallback": "key"}
        except Exception:
            pass
        return {"ok": False, "error": str(exc)}


def media_control(action: str) -> dict[str, Any]:
    """Send media key (play_pause, next, prev, stop) on Windows."""
    if sys.platform != "win32":
        return {"ok": False, "error": "Windows media control requires Win32."}
    keymap = {
        "play_pause": "playpause",
        "pause": "playpause",
        "play": "playpause",
        "next": "nexttrack",
        "prev": "prevtrack",
        "previous": "prevtrack",
        "stop": "stop",
    }
    key = keymap.get(action.strip().lower())
    if not key:
        return {"ok": False, "error": f"Unknown media action: {action}"}
    try:
        import pyautogui
        pyautogui.press(key)
        return {"ok": True, "action": f"media_{action}"}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def capture_desktop_screenshot() -> dict[str, Any]:
    """Capture desktop screenshot into data/screenshots/."""
    if sys.platform != "win32":
        return {"ok": False, "error": "Screenshot requires Win32."}
    out_dir = BASE_DIR / "data" / "screenshots"
    out_dir.mkdir(parents=True, exist_ok=True)
    fname = f"sara_shot_{datetime.now().strftime('%Y%m%d_%H%M%S')}.png"
    out_path = out_dir / fname
    try:
        import mss
        import mss.tools

        with mss.mss() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            img = sct.grab(mon)
            mss.tools.to_png(img.rgb, img.size, output=str(out_path))
        return {"ok": True, "action": "screenshot", "path": str(out_path), "filename": fname}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def clipboard_action(action: str, text: str = "") -> dict[str, Any]:
    """Read or write the Windows clipboard safely."""
    try:
        import pyperclip
        if action == "set":
            pyperclip.copy(text)
            return {"ok": True, "action": "clipboard_set", "length": len(text)}
        content = pyperclip.paste() or ""
        return {"ok": True, "action": "clipboard_get", "text": content[:2000]}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


def run_windows_automation(action: str, target: str = "", value: int | None = None) -> dict[str, Any]:
    """Unified safe dispatcher for Phase 6 Windows desktop automation."""
    act = action.strip().lower()
    if act in ("launch", "launch_app", "open", "open_app"):
        return launch_windows_app(target)
    if act in ("volume_up", "volume_down", "volume_mute", "volume_unmute", "volume_set"):
        return control_volume(act.replace("volume_", ""), level=value)
    if act in ("play_pause", "media_play_pause", "next", "media_next", "prev", "media_prev"):
        return media_control(act.replace("media_", ""))
    if act in ("screenshot", "capture_screen"):
        return capture_desktop_screenshot()
    if act in ("clipboard_get", "clipboard_set"):
        return clipboard_action(act.replace("clipboard_", ""), text=target)
    return {"ok": False, "error": f"Unsupported automation action: {action}"}
