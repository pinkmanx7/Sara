"""Phase 6 & Local Alexa Environment: Strictly Local-Only App, File, Volume, Media, Screenshot & Routine Automation."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

from app.config import BASE_DIR, settings

ALLOWED_WIN_APPS: dict[str, list[str]] = {
    "sara": ["msedge", "--app=http://127.0.0.1:8000", "--start-fullscreen", "--start-maximized"],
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

_BLOCKED_FILE_EXTS = {".exe", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".jse", ".wsf", ".msi", ".scr", ".com", ".reg", ".dll"}
_READABLE_TEXT_EXTS = {".txt", ".md", ".py", ".json", ".yaml", ".yml", ".toml", ".csv", ".log", ".html", ".css", ".js", ".mjs", ".xml", ".ini"}
_REMOTE_SCHEME_RE = re.compile(r"^(?:https?|ftp|ftps|smb|sftp|ssh|file|ldap|mailto)://|^\\\\", re.IGNORECASE)


def _get_local_safe_roots() -> list[Path]:
    home = Path.home()
    roots = [
        Path(BASE_DIR).resolve(),
        Path(settings.workspace_root).resolve(),
        (home / "Desktop").resolve(),
        (home / "Documents").resolve(),
        (home / "Downloads").resolve(),
        (home / "Pictures").resolve(),
        (home / "Music").resolve(),
        (home / "Videos").resolve(),
    ]
    seen: list[Path] = []
    for r in roots:
        if r not in seen:
            seen.append(r)
    return seen


def resolve_local_safe_path(target: str | None) -> tuple[Path | None, str | None]:
    """Resolve a target strictly within local sandbox roots; block UNC/URLs/system dirs."""
    raw = (target or "").strip().strip('"').strip("'")
    if not raw or raw.lower() in ("workspace", "sara", "repo", "project"):
        return Path(BASE_DIR).resolve(), None

    shortcut_map = {
        "desktop": Path.home() / "Desktop",
        "documents": Path.home() / "Documents",
        "docs": Path.home() / "Documents",
        "downloads": Path.home() / "Downloads",
        "pictures": Path.home() / "Pictures",
        "screenshots": Path(BASE_DIR) / "data" / "screenshots",
        "music": Path.home() / "Music",
        "videos": Path.home() / "Videos",
    }
    if raw.lower() in shortcut_map:
        return shortcut_map[raw.lower()].resolve(), None

    if _REMOTE_SCHEME_RE.match(raw):
        return None, "Blocked: Only local PC files are allowed (network/remote URLs and UNC paths are forbidden)."

    cand = Path(raw)
    if not cand.is_absolute():
        cand = (Path(BASE_DIR) / raw).resolve()
    else:
        cand = cand.resolve()

    low_parts = {part.lower() for part in cand.parts}
    if any(forbidden in low_parts for forbidden in ("windows", "system32", "syswow64", ".ssh")):
        return None, f"Blocked: System or credential folder access is restricted ({cand})."
    if cand.name.lower() in (".env", "id_rsa", "id_ed25519", "credentials.json", "token.json"):
        return None, f"Blocked: Secret file '{cand.name}' cannot be accessed directly."

    safe_roots = _get_local_safe_roots()
    if not any(cand == root or root in cand.parents for root in safe_roots):
        return None, f"Blocked: '{cand}' is outside approved local folders (Workspace, Desktop, Documents, Downloads, Pictures)."

    return cand, None


def list_local_files(target: str = "workspace", limit: int = 30) -> dict[str, Any]:
    """List files and folders inside a safe local directory."""
    folder, err = resolve_local_safe_path(target)
    if err or folder is None:
        return {"ok": False, "action": "list_files", "error": err or "Invalid path"}
    if not folder.exists():
        return {"ok": False, "action": "list_files", "error": f"Folder not found locally: {folder}"}
    if folder.is_file():
        folder = folder.parent

    entries = []
    for item in sorted(folder.iterdir(), key=lambda p: (not p.is_dir(), p.name.lower())):
        if item.name.startswith(".") or item.name in ("__pycache__", "node_modules", ".venv"):
            continue
        entries.append(
            {
                "name": item.name,
                "type": "dir" if item.is_dir() else "file",
                "size_kb": round(item.stat().st_size / 1024.0, 1) if item.is_file() else None,
                "path": str(item),
            }
        )
        if len(entries) >= max(1, min(limit, 60)):
            break

    return {"ok": True, "action": "list_files", "folder": str(folder), "count": len(entries), "entries": entries}


def search_local_files(query: str, target: str = "workspace", limit: int = 20) -> dict[str, Any]:
    """Search local filenames strictly inside approved local folders (no network access)."""
    q = (query or "").strip().lower()
    if not q:
        return {"ok": False, "action": "search_files", "error": "Search query is required."}
    folder, err = resolve_local_safe_path(target)
    if err or folder is None:
        return {"ok": False, "action": "search_files", "error": err or "Invalid path"}
    if not folder.exists():
        return {"ok": False, "action": "search_files", "error": f"Folder not found locally: {folder}"}

    matches = []
    for root_dir, dirnames, filenames in os.walk(folder):
        dirnames[:] = [d for d in dirnames if not d.startswith(".") and d not in ("__pycache__", "node_modules", ".venv")]
        for fname in filenames:
            if q in fname.lower():
                p = Path(root_dir) / fname
                matches.append({"name": fname, "path": str(p)})
                if len(matches) >= max(1, min(limit, 40)):
                    return {"ok": True, "action": "search_files", "query": q, "folder": str(folder), "matches": matches}
    return {"ok": True, "action": "search_files", "query": q, "folder": str(folder), "matches": matches}


def read_local_file(target: str) -> dict[str, Any]:
    """Safely read a local UTF-8 text/code file inside approved local folders."""
    fpath, err = resolve_local_safe_path(target)
    if err or fpath is None:
        return {"ok": False, "action": "read_file", "error": err or "Invalid file path"}
    if not fpath.exists() or not fpath.is_file():
        return {"ok": False, "action": "read_file", "error": f"Local file not found: {fpath}"}
    if fpath.suffix.lower() in _BLOCKED_FILE_EXTS:
        return {"ok": False, "action": "read_file", "error": f"Blocked binary/script extension: {fpath.suffix}"}
    if fpath.suffix and fpath.suffix.lower() not in _READABLE_TEXT_EXTS:
        return {"ok": False, "action": "read_file", "error": f"Unsupported file format for text preview: {fpath.suffix}"}

    text = fpath.read_text(encoding="utf-8", errors="replace")
    return {
        "ok": True,
        "action": "read_file",
        "path": str(fpath),
        "truncated": len(text) > 4000,
        "content": text[:4000],
    }


def open_local_file(target: str) -> dict[str, Any]:
    """Open a safe local document or folder locally on Windows (blocks executables & remote links)."""
    fpath, err = resolve_local_safe_path(target)
    if err or fpath is None:
        return {"ok": False, "action": "open_file", "error": err or "Invalid file path"}
    if not fpath.exists():
        return {"ok": False, "action": "open_file", "error": f"Local path not found: {fpath}"}
    if fpath.is_file() and fpath.suffix.lower() in _BLOCKED_FILE_EXTS:
        return {"ok": False, "action": "open_file", "error": f"Blocked: Executable/script '{fpath.name}' cannot be launched as a file. Use whitelisted launch_app instead."}
    if sys.platform != "win32":
        return {"ok": True, "action": "open_file", "path": str(fpath), "simulated": True}

    os.startfile(str(fpath))  # type: ignore[attr-defined]
    return {"ok": True, "action": "open_file", "path": str(fpath), "status": f"Opened locally: {fpath.name}"}


def run_alexa_routine(routine_name: str) -> dict[str, Any]:
    """Execute a multi-step local-only Alexa automation routine safely."""
    name = re.sub(r"[\s-]+", "_", (routine_name or "").strip().lower())
    steps: list[dict[str, Any]] = []

    if name in ("work", "work_mode", "coding", "dev_mode"):
        steps.append(launch_windows_app("vscode"))
        steps.append(launch_windows_app("terminal"))
        steps.append(list_local_files("workspace", limit=8))
    elif name in ("focus", "focus_mode", "study", "study_mode"):
        steps.append(control_volume("mute"))
        steps.append(launch_windows_app("notepad"))
        steps.append(launch_windows_app("sara"))
    elif name in ("chill", "chill_mode", "music", "music_mode"):
        steps.append(control_volume("unmute"))
        steps.append(control_volume("set", level=45))
        steps.append(media_control("play_pause"))
    elif name in ("morning", "morning_routine", "start_day"):
        steps.append(control_volume("unmute"))
        steps.append(launch_windows_app("sara"))
        steps.append(list_local_files("desktop", limit=6))
    else:
        return {
            "ok": False,
            "action": "routine",
            "error": f"Unknown routine '{routine_name}'. Try: work_mode, focus_mode, chill_mode, morning_routine.",
        }

    return {"ok": True, "action": "routine", "routine": name, "steps": steps}


def launch_windows_app(app_name: str) -> dict[str, Any]:
    """Launch a safe whitelisted local Windows application by friendly name."""
    key = app_name.strip().lower()
    if key == "sara":
        from app.services.wake_word import open_sara_app

        res = open_sara_app(f"http://127.0.0.1:{settings.port}", fullscreen=True)
        return {"ok": bool(res.get("launched", True)), "action": "launch_app", "app": "sara", **res}

    if key not in ALLOWED_WIN_APPS:
        return {
            "ok": False,
            "error": f"App '{app_name}' is not in the local Windows automation allowlist ({', '.join(sorted(ALLOWED_WIN_APPS))}).",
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
            raw_dev = getattr(devices, "_dev", devices)
            interface = raw_dev.Activate(IAudioEndpointVolume._iid_, CLSCTX_ALL, None)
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
    """Capture desktop screenshot into local data/screenshots/."""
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


def run_windows_automation(
    action: str,
    target: str = "",
    value: int | None = None,
    query: str = "",
) -> dict[str, Any]:
    """Unified strictly local-only Alexa automation dispatcher for local apps, files, routines & hardware."""
    act = action.strip().lower()
    resolved_target = (target or query or "").strip()
    if act in ("launch", "launch_app", "open", "open_app"):
        return launch_windows_app(resolved_target)
    if act in ("volume", "volume_up", "volume_down", "volume_mute", "volume_unmute", "volume_set"):
        sub = resolved_target.lower() if act == "volume" and resolved_target else act.replace("volume_", "")
        return control_volume(sub or "mute", level=value)
    if act in ("play_pause", "media_play_pause", "next", "media_next", "prev", "media_prev"):
        return media_control(act.replace("media_", ""))
    if act in ("screenshot", "capture_screen"):
        return capture_desktop_screenshot()
    if act in ("clipboard_get", "clipboard_set"):
        return clipboard_action(act.replace("clipboard_", ""), text=resolved_target)
    if act in ("list_files", "list_local_files"):
        return list_local_files(resolved_target or "workspace", limit=value or 30)
    if act in ("search_files", "search_local_files"):
        return search_local_files(query or resolved_target, target="workspace" if not query else target, limit=value or 20)
    if act in ("read_file", "read_local_file"):
        return read_local_file(resolved_target)
    if act in ("open_file", "open_local_file"):
        return open_local_file(resolved_target)
    if act in ("routine", "alexa_routine", "run_routine"):
        return run_alexa_routine(resolved_target)
    return {"ok": False, "error": f"Unsupported local automation action: {action}"}
