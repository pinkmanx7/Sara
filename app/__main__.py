"""Allow launching J.A.R.V.I.S. simply via `python -m app`."""

from __future__ import annotations

import threading
import time
import webbrowser

import uvicorn

from app.config import settings


def _browser_url(url: str) -> str:
    """Wildcard bind addresses are not valid browser destinations."""
    if settings.host in ("0.0.0.0", "::", ""):
        return url.replace(settings.host, "127.0.0.1", 1)
    return url


def _open_browser(url: str) -> None:
    time.sleep(1.2)
    webbrowser.open(_browser_url(url))


def main() -> None:
    url = f"http://{settings.host}:{settings.port}"
    print(f"Starting SARA AGENT at {url} ...")
    threading.Thread(target=_open_browser, args=(url,), daemon=True).start()
    uvicorn.run("app.main:app", host=settings.host, port=settings.port, reload=False)


if __name__ == "__main__":
    main()
