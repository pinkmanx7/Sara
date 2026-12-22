"""Allow launching SARA AGENT simply via `python -m app` with single-instance protection."""

from __future__ import annotations

import threading
import time
import urllib.request
import webbrowser

import uvicorn

from app.config import settings


def _browser_url(url: str) -> str:
    """Wildcard bind addresses are not valid browser destinations."""
    if settings.host in ("0.0.0.0", "::", ""):
        return url.replace(settings.host, "127.0.0.1", 1)
    return url


def _is_already_running() -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{settings.port}/health", timeout=0.45) as resp:
            return resp.status == 200
    except Exception:
        return False


def _open_browser(url: str) -> None:
    time.sleep(0.8)
    try:
        from app.services.wake_word import open_sara_app

        open_sara_app(_browser_url(url), fullscreen=False)
    except Exception:
        webbrowser.open(_browser_url(url))


def main() -> None:
    url = f"http://{settings.host}:{settings.port}"
    if _is_already_running():
        print("SARA AGENT is already running — focusing existing HUD window.")
        _open_browser(url)
        return
    print(f"Starting SARA AGENT at {url} ...")
    threading.Thread(target=_open_browser, args=(url,), daemon=True).start()
    uvicorn.run("app.main:app", host=settings.host, port=settings.port, reload=False)


if __name__ == "__main__":
    main()
