"""Phase 6 & Local Alexa Environment: Universal Local App Launcher, System Control, File Sandbox & Routines."""

from __future__ import annotations

import json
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
    "file explorer": ["explorer.exe"],
    "paint": ["mspaint.exe"],
    "cmd": ["cmd.exe"],
    "powershell": ["powershell.exe"],
    "terminal": ["wt.exe"],
    "edge": ["msedge.exe"],
    "browser": ["msedge.exe"],
    "chrome": ["chrome.exe"],
    "brave": ["brave.exe"],
    "vscode": ["code"],
    "visual studio code": ["code"],
    "vs code": ["code"],
    "code": ["code"],
    "taskmgr": ["taskmgr.exe"],
    "task manager": ["taskmgr.exe"],
    "snip": ["snippingtool.exe"],
    "snipping tool": ["snippingtool.exe"],
    "control panel": ["control.exe"],
    "settings": ["ms-settings:"],
    "windows settings": ["ms-settings:"],
    "store": ["ms-windows-store:"],
    "microsoft store": ["ms-windows-store:"],
    "word": ["winword.exe"],
    "excel": ["excel.exe"],
    "powerpoint": ["powerpnt.exe"],
}

_BLOCKED_FILE_EXTS = {".exe", ".bat", ".cmd", ".ps1", ".vbs", ".js", ".jse", ".wsf", ".msi", ".scr", ".com", ".reg", ".dll"}
_READABLE_TEXT_EXTS = {".txt", ".md", ".py", ".json", ".yaml", ".yml", ".toml", ".csv", ".log", ".html", ".css", ".js", ".mjs", ".xml", ".ini"}
_REMOTE_SCHEME_RE = re.compile(r"^(?:https?|ftp|ftps|smb|sftp|ssh|file|ldap|mailto)://|^\\\\", re.IGNORECASE)
_PROTECTED_PROCESSES = {
    "csrss", "lsass", "wininit", "winlogon", "services", "smss", "svchost",
    "explorer", "dwm", "system", "registry", "python", "pythonw", "uvicorn",
}
_DESTRUCTIVE_CMD_RE = re.compile(
    r"(?:(?:^|[;&|\s])format(?:\.com|\.exe)?\s+[a-z]:|\bdiskpart\b|\bbcdedit\b|\bcipher\s+/w|\bshutdown\b|\brestart-computer\b|"
    r"\bstop-computer\b|\breg\s+delete\b|\bdel\s+/[sqf]|\brmdir\s+/[sq]|\brm\s+-rf|"
    r"\bremove-item\b.*-recurse|\biex\b|\binvoke-expression\b|-encodedcommand|"
    r"\binvoke-webrequest\b|\bcurl\b|\bwget\b|\bnet\s+user\b)",
    re.IGNORECASE,
)

_START_APPS_CACHE: dict[str, dict[str, str]] = {}
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if sys.platform == "win32" else 0


def discover_installed_apps(refresh: bool = False) -> dict[str, dict[str, str]]:
    """Discover installed Start Menu / UWP / Desktop apps locally on Windows via Get-StartApps."""
    global _START_APPS_CACHE
    if _START_APPS_CACHE and not refresh:
        return dict(_START_APPS_CACHE)
    if sys.platform != "win32":
        return {}

    discovered: dict[str, dict[str, str]] = {}
    try:
        out = subprocess.check_output(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress"],
            text=True,
            timeout=6,
            creationflags=_NO_WINDOW,
        ).strip()
        raw = json.loads(out) if out else []
        if isinstance(raw, dict):
            raw = [raw]
        for entry in raw:
            name = str(entry.get("Name") or "").strip()
            app_id = str(entry.get("AppID") or "").strip()
            if name and app_id:
                discovered[name.lower()] = {"name": name, "app_id": app_id}
    except Exception:
        pass

    _START_APPS_CACHE = discovered
    return dict(_START_APPS_CACHE)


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


def calculate_expression(expression: str) -> dict[str, Any]:
    """Level 1 Automatic: Pure-Python safe AST arithmetic calculator (zero shell execution)."""
    import ast
    import operator

    raw = (expression or "").strip()
    if not raw:
        return {"ok": False, "action": "calculate", "error": "Math expression is required."}
    ops = {
        ast.Add: operator.add,
        ast.Sub: operator.sub,
        ast.Mult: operator.mul,
        ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv,
        ast.Mod: operator.mod,
        ast.Pow: operator.pow,
        ast.UAdd: operator.pos,
        ast.USub: operator.neg,
    }

    def _eval(node: ast.AST) -> float:
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.UnaryOp) and type(node.op) in ops:
            return ops[type(node.op)](_eval(node.operand))  # type: ignore[operator]
        if isinstance(node, ast.BinOp) and type(node.op) in ops:
            right = _eval(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 100:
                raise ValueError("Exponent too large")
            return ops[type(node.op)](_eval(node.left), right)  # type: ignore[operator]
        raise ValueError("Only basic arithmetic operations (+, -, *, /, //, %, **) are allowed.")

    try:
        tree = ast.parse(raw, mode="eval")
        val = _eval(tree.body)
        clean_val: int | float = int(val) if val.is_integer() else round(val, 6)
        return {"ok": True, "action": "calculate", "expression": raw, "result": clean_val}
    except Exception as exc:
        return {"ok": False, "action": "calculate", "error": str(exc)}


def create_local_file(target: str, content: str = "") -> dict[str, Any]:
    """Level 2 Configurable: Create an ordinary local file via controlled pathlib (blocks scripts/executables)."""
    fpath, err = resolve_local_safe_path(target)
    if err or fpath is None:
        return {"ok": False, "action": "create_file", "error": err or "Invalid file path"}
    if fpath.suffix.lower() in _BLOCKED_FILE_EXTS:
        return {"ok": False, "action": "create_file", "error": f"Blocked executable/script extension: {fpath.suffix}"}
    if fpath.suffix and fpath.suffix.lower() not in _READABLE_TEXT_EXTS:
        return {"ok": False, "action": "create_file", "error": f"Unsupported file extension: {fpath.suffix}"}
    fpath.parent.mkdir(parents=True, exist_ok=True)
    fpath.write_text(content or "", encoding="utf-8")
    return {"ok": True, "action": "create_file", "path": str(fpath), "bytes": len((content or "").encode("utf-8"))}


def delete_local_files(target: str, recursive: bool = False, confirm_explicit: bool = False) -> dict[str, Any]:
    """Level 3 Explicit Confirmation: Delete local files via controlled pathlib ONLY after explicit confirmation."""
    if not confirm_explicit:
        return {
            "ok": False,
            "action": "delete_files",
            "requires_confirmation": True,
            "error": "Level 3 Explicit confirmation required before deleting local files.",
        }
    fpath, err = resolve_local_safe_path(target)
    if err or fpath is None:
        return {"ok": False, "action": "delete_files", "error": err or "Invalid file path"}
    if not fpath.exists():
        return {"ok": False, "action": "delete_files", "error": f"Local path not found: {fpath}"}
    # Guard against wiping workspace root or home directory itself
    if fpath.resolve() in (Path(BASE_DIR).resolve(), Path.home().resolve(), Path(settings.workspace_root).resolve()):
        return {"ok": False, "action": "delete_files", "error": f"Blocked: Cannot wipe root folder {fpath}."}

    deleted: list[str] = []
    if fpath.is_file():
        fpath.unlink()
        deleted.append(fpath.name)
    elif fpath.is_dir():
        for child in list(fpath.iterdir()):
            if child.name.startswith(".git"):
                continue
            if child.is_file():
                child.unlink()
                deleted.append(child.name)
            elif child.is_dir() and recursive:
                shutil.rmtree(child)
                deleted.append(f"{child.name}/")
    return {"ok": True, "action": "delete_files", "path": str(fpath), "deleted_count": len(deleted), "deleted": deleted[:30]}


def install_software(package: str, confirm_explicit: bool = False) -> dict[str, Any]:
    """Level 3 Explicit Confirmation: Install approved software via winget ONLY after explicit confirmation."""
    if not confirm_explicit:
        return {
            "ok": False,
            "action": "install_software",
            "requires_confirmation": True,
            "error": "Level 3 Explicit confirmation required before installing software.",
        }
    pkg = (package or "").strip()
    if not pkg or not re.fullmatch(r"[A-Za-z0-9._\-\s]{2,80}", pkg):
        return {"ok": False, "action": "install_software", "error": "Invalid software package name."}
    if sys.platform != "win32":
        return {"ok": False, "action": "install_software", "error": "Software installation requires Win32 winget."}
    winget = shutil.which("winget")
    if not winget:
        return {"ok": False, "action": "install_software", "error": "winget package manager not found."}
    proc = subprocess.run(
        [winget, "install", "--accept-package-agreements", "--accept-source-agreements", pkg],
        capture_output=True,
        text=True,
        timeout=60,
        creationflags=_NO_WINDOW,
    )
    return {"ok": proc.returncode == 0, "action": "install_software", "package": pkg, "output": (proc.stdout or proc.stderr)[:1500]}


def open_local_file(target: str) -> dict[str, Any]:
    """Open a safe local document or folder locally on Windows (blocks executables & remote links)."""
    fpath, err = resolve_local_safe_path(target)
    if err or fpath is None:
        return {"ok": False, "action": "open_file", "error": err or "Invalid file path"}
    if not fpath.exists():
        return {"ok": False, "action": "open_file", "error": f"Local path not found: {fpath}"}
    if fpath.is_file() and fpath.suffix.lower() in _BLOCKED_FILE_EXTS:
        return {"ok": False, "action": "open_file", "error": f"Blocked: Executable/script '{fpath.name}' cannot be launched as a file. Use launch_app instead."}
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


def _find_binary(exe_name: str) -> str | None:
    if exe_name == "msedge" or exe_name == "msedge.exe":
        for cand in (
            shutil.which("msedge"),
            r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
            r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        ):
            if cand and Path(cand).exists():
                return cand
    elif exe_name == "chrome.exe":
        for cand in (
            shutil.which("chrome"),
            r"C:\Program Files\Google\Chrome\Application\chrome.exe",
            r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        ):
            if cand and Path(cand).exists():
                return cand
    elif exe_name == "brave.exe":
        for cand in (
            shutil.which("brave"),
            r"C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.exe",
        ):
            if cand and Path(cand).exists():
                return cand
    return shutil.which(exe_name) or shutil.which(exe_name.replace(".exe", ""))


def launch_windows_app(app_name: str) -> dict[str, Any]:
    """Launch ANY known local Windows app, Start Menu UWP app, or System utility."""
    key = re.sub(r"\s+", " ", (app_name or "").strip().lower())
    if not key:
        return {"ok": False, "action": "launch_app", "error": "Application name is required."}
    if key in ("sara", "sara agent", "sara app"):
        from app.services.wake_word import open_sara_app

        res = open_sara_app(f"http://127.0.0.1:{settings.port}", fullscreen=True)
        return {"ok": bool(res.get("launched", True)), "action": "launch_app", "app": "sara", **res}

    if sys.platform != "win32":
        return {"ok": False, "error": "Windows automation requires Win32."}

    if key in ALLOWED_WIN_APPS:
        cmd = list(ALLOWED_WIN_APPS[key])
        if cmd[0].startswith("ms-"):
            os.startfile(cmd[0])  # type: ignore[attr-defined]
            return {"ok": True, "action": "launch_app", "app": key, "uri": cmd[0]}
        resolved = _find_binary(cmd[0])
        if resolved:
            cmd[0] = resolved
        try:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"ok": True, "action": "launch_app", "app": key, "command": cmd[0]}
        except Exception as exc:
            return {"ok": False, "action": "launch_app", "app": key, "error": str(exc)}

    # Dynamic lookup across all installed Windows Start Menu / Store / Desktop apps
    installed = discover_installed_apps()
    match_entry = installed.get(key)
    if match_entry is None:
        # Prefix match first, then substring match
        for cand_k, entry in installed.items():
            if cand_k.startswith(key):
                match_entry = entry
                break
        if match_entry is None:
            for cand_k, entry in installed.items():
                if key in cand_k:
                    match_entry = entry
                    break

    if match_entry is not None:
        app_id = match_entry["app_id"]
        subprocess.Popen(
            ["explorer.exe", f"shell:AppsFolder\\{app_id}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return {
            "ok": True,
            "action": "launch_app",
            "app": match_entry["name"],
            "app_id": app_id,
            "source": "windows_start_apps",
        }

    # Final safe PATH check for clean single binary names (no shell injection characters)
    if re.fullmatch(r"[a-z0-9._-]+", key):
        bin_hit = shutil.which(key) or shutil.which(f"{key}.exe")
        if bin_hit:
            subprocess.Popen([bin_hit], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"ok": True, "action": "launch_app", "app": key, "command": bin_hit}

    return {
        "ok": False,
        "action": "launch_app",
        "error": f"App '{app_name}' was not found on this PC. Try 'list installed apps' to see available apps.",
    }


def close_windows_app(app_name: str) -> dict[str, Any]:
    """Safely close a user-space GUI application without touching OS critical processes."""
    key = re.sub(r"\s+", " ", (app_name or "").strip().lower()).removesuffix(".exe")
    if not key:
        return {"ok": False, "action": "close_app", "error": "Application name is required."}
    alias = {
        "calculator": "CalculatorApp",
        "calc": "CalculatorApp",
        "edge": "msedge",
        "chrome": "chrome",
        "brave": "brave",
        "paint": "mspaint",
        "vscode": "Code",
        "code": "Code",
    }
    proc = alias.get(key, key)
    if proc.lower() in _PROTECTED_PROCESSES or key in _PROTECTED_PROCESSES:
        return {"ok": False, "action": "close_app", "error": f"Blocked: Protected system process '{app_name}' cannot be closed."}
    if sys.platform != "win32":
        return {"ok": False, "error": "Requires Win32."}

    res = subprocess.run(
        ["taskkill", "/IM", f"{proc}.exe", "/T"],
        capture_output=True,
        text=True,
        timeout=5,
        creationflags=_NO_WINDOW,
    )
    if res.returncode == 0:
        return {"ok": True, "action": "close_app", "app": proc}
    return {"ok": False, "action": "close_app", "app": proc, "error": (res.stderr or res.stdout or "Process not running").strip()}


def window_control(action: str) -> dict[str, Any]:
    """Control active desktop window (maximize, minimize, restore, snap_left, snap_right, switch_window, fullscreen, close_window, show_desktop)."""
    if sys.platform != "win32":
        return {"ok": False, "error": "Window control requires Win32."}
    act = re.sub(r"[\s-]+", "_", (action or "").strip().lower())
    try:
        import pyautogui

        mapping = {
            "maximize": ("win", "up"),
            "minimize": ("win", "down"),
            "restore": ("win", "down"),
            "snap_left": ("win", "left"),
            "snap_right": ("win", "right"),
            "switch_window": ("alt", "tab"),
            "close_window": ("alt", "f4"),
            "show_desktop": ("win", "d"),
        }
        if act == "fullscreen":
            pyautogui.press("f11")
            return {"ok": True, "action": "window_control", "control": act}
        combo = mapping.get(act)
        if not combo:
            return {"ok": False, "action": "window_control", "error": f"Unknown window control: {action}"}
        pyautogui.hotkey(*combo)
        return {"ok": True, "action": "window_control", "control": act}
    except Exception as exc:
        return {"ok": False, "action": "window_control", "error": str(exc)}


def type_in_app(text: str, press_enter: bool = False) -> dict[str, Any]:
    """Type text safely into the currently focused desktop application."""
    if sys.platform != "win32":
        return {"ok": False, "error": "Typing requires Win32."}
    if not text:
        return {"ok": False, "action": "type_text", "error": "Text is required."}
    try:
        import pyautogui
        import pyperclip

        # Clipboard-paste preserves Unicode & punctuation faster/cleaner than key-by-key typing
        pyperclip.copy(text)
        pyautogui.hotkey("ctrl", "v")
        if press_enter:
            pyautogui.press("enter")
        return {"ok": True, "action": "type_text", "length": len(text)}
    except Exception as exc:
        return {"ok": False, "action": "type_text", "error": str(exc)}


def send_hotkey(keys: str) -> dict[str, Any]:
    """Trigger a safe desktop keyboard shortcut (copy, paste, save, undo, select_all, new_tab)."""
    if sys.platform != "win32":
        return {"ok": False, "error": "Hotkey requires Win32."}
    presets = {
        "copy": ("ctrl", "c"),
        "paste": ("ctrl", "v"),
        "cut": ("ctrl", "x"),
        "save": ("ctrl", "s"),
        "undo": ("ctrl", "z"),
        "select_all": ("ctrl", "a"),
        "new_tab": ("ctrl", "t"),
        "close_tab": ("ctrl", "w"),
        "find": ("ctrl", "f"),
    }
    key = re.sub(r"[\s-]+", "_", (keys or "").strip().lower())
    combo = presets.get(key)
    if not combo:
        return {"ok": False, "action": "hotkey", "error": f"Shortcut '{keys}' not in safe presets ({', '.join(sorted(presets))})."}
    try:
        import pyautogui
        pyautogui.hotkey(*combo)
        return {"ok": True, "action": "hotkey", "shortcut": key}
    except Exception as exc:
        return {"ok": False, "action": "hotkey", "error": str(exc)}


def get_system_info(topic: str = "summary") -> dict[str, Any]:
    """Read real local hardware/OS diagnostics (battery, wifi/network, processes, disk, apps)."""
    import psutil

    t = re.sub(r"[\s-]+", "_", (topic or "summary").strip().lower())
    if t in ("apps", "installed_apps"):
        apps = sorted(v["name"] for v in discover_installed_apps().values())
        return {"ok": True, "action": "system_info", "topic": "installed_apps", "count": len(apps), "apps": apps[:40]}

    if t in ("battery", "power"):
        bat = psutil.sensors_battery()
        return {
            "ok": True,
            "action": "system_info",
            "topic": "battery",
            "percent": round(bat.percent, 1) if bat else None,
            "plugged_in": bool(bat.power_plugged) if bat else None,
        }

    if t in ("processes", "running", "top_processes"):
        procs = []
        for p in psutil.process_iter(["pid", "name", "memory_percent"]):
            try:
                info = p.info
                procs.append({"name": info["name"], "pid": info["pid"], "mem_pct": round(info.get("memory_percent") or 0.0, 2)})
            except Exception:
                pass
        procs.sort(key=lambda x: x["mem_pct"], reverse=True)
        return {"ok": True, "action": "system_info", "topic": "processes", "top": procs[:12]}

    if t in ("wifi", "network", "net"):
        ssid = ""
        if sys.platform == "win32":
            try:
                out = subprocess.check_output(["netsh", "wlan", "show", "interfaces"], text=True, timeout=4, creationflags=_NO_WINDOW)
                m = re.search(r"^\s*SSID\s*:\s*(.+)$", out, flags=re.MULTILINE)
                if m:
                    ssid = m.group(1).strip()
            except Exception:
                pass
        addrs = []
        for iface, items in psutil.net_if_addrs().items():
            for it in items:
                if getattr(it.family, "name", "") == "AF_INET" and not it.address.startswith("127."):
                    addrs.append({"iface": iface, "ip": it.address})
        return {"ok": True, "action": "system_info", "topic": "network", "wifi_ssid": ssid, "addresses": addrs[:8]}

    vm = psutil.virtual_memory()
    disk = psutil.disk_usage(str(BASE_DIR))
    bat = psutil.sensors_battery()
    return {
        "ok": True,
        "action": "system_info",
        "topic": "summary",
        "cpu_percent": psutil.cpu_percent(interval=0.1),
        "ram_used_gb": round(vm.used / (1024**3), 2),
        "ram_total_gb": round(vm.total / (1024**3), 2),
        "disk_free_gb": round(disk.free / (1024**3), 2),
        "battery_percent": round(bat.percent, 1) if bat else None,
        "plugged_in": bool(bat.power_plugged) if bat else None,
    }


def run_admin_powershell(command: str, confirm_explicit: bool = False) -> dict[str, Any]:
    """Level 3 Explicit Confirmation ONLY: Run approved administrative PowerShell (never exposed unrestricted)."""
    if not confirm_explicit:
        return {
            "ok": False,
            "action": "admin_powershell",
            "requires_confirmation": True,
            "error": "Level 3 Explicit confirmation required. Arbitrary unapproved PowerShell is forbidden.",
        }
    cmd = (command or "").strip()
    if not cmd:
        return {"ok": False, "action": "admin_powershell", "error": "Command is required."}
    if _DESTRUCTIVE_CMD_RE.search(cmd) or _REMOTE_SCHEME_RE.search(cmd):
        return {
            "ok": False,
            "action": "admin_powershell",
            "error": "Blocked: Destructive OS/disk wipe or remote script download payloads are prohibited.",
        }
    if sys.platform != "win32":
        return {"ok": False, "error": "Administrative PowerShell requires Win32."}

    try:
        proc = subprocess.run(
            ["powershell", "-NoProfile", "-WindowStyle", "Hidden", "-Command", cmd],
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
            timeout=10,
            creationflags=_NO_WINDOW,
        )
        out = (proc.stdout or proc.stderr or "").strip()
        return {
            "ok": proc.returncode == 0,
            "action": "admin_powershell",
            "command": cmd,
            "exit_code": proc.returncode,
            "output": out[:2000],
        }
    except subprocess.TimeoutExpired:
        return {"ok": False, "action": "admin_powershell", "command": cmd, "error": "Command timed out after 10s."}
    except Exception as exc:
        return {"ok": False, "action": "admin_powershell", "command": cmd, "error": str(exc)}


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
    content: str = "",
) -> dict[str, Any]:
    """Dispatcher for Level 1 & Level 2 Windows controls (subprocess apps, psutil, pathlib, pyautogui). Never runs unrestricted shell."""
    act = action.strip().lower()
    resolved_target = (target or query or "").strip()
    if act in ("launch", "launch_app", "open", "open_app"):
        return launch_windows_app(resolved_target)
    if act in ("close", "close_app", "quit_app"):
        return close_windows_app(resolved_target)
    if act in ("window", "window_control"):
        return window_control(resolved_target)
    if act in ("type", "type_text", "type_in_app"):
        return type_in_app(resolved_target, press_enter=bool(value))
    if act in ("hotkey", "shortcut"):
        return send_hotkey(resolved_target)
    if act in ("list_apps", "installed_apps"):
        return get_system_info("installed_apps")
    if act in ("system_info", "diagnostics"):
        return get_system_info(resolved_target or "summary")
    if act in ("calculate", "calc_math"):
        return calculate_expression(resolved_target)
    if act in ("create_file", "write_file"):
        return create_local_file(resolved_target, content=content)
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
    if act in ("run_command", "run_ps", "powershell", "exec", "delete_files", "install_software", "admin_powershell"):
        return {
            "ok": False,
            "requires_confirmation": True,
            "error": f"Action '{act}' is Level 3 / restricted. Arbitrary shell is forbidden; use explicit confirmation via /api/approvals.",
        }
    return {"ok": False, "error": f"Unsupported local automation action: {action}"}
