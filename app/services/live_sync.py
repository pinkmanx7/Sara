"""Real-time WebSocket broadcast hub for live PC <-> Android Phone synchronization."""

from __future__ import annotations

import asyncio
import json
import threading
from typing import Any

from fastapi import WebSocket


class LiveSyncHub:
    """Tracks active WebSocket clients (PC HUD & Android app) and broadcasts state updates."""

    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        with self._lock:
            self._connections.add(ws)
        if self._loop is None:
            try:
                self._loop = asyncio.get_running_loop()
            except RuntimeError:
                pass

    def disconnect(self, ws: WebSocket) -> None:
        with self._lock:
            self._connections.discard(ws)

    async def _send_all(self, payload: str) -> None:
        with self._lock:
            targets = list(self._connections)
        dead: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_text(payload)
            except Exception:
                dead.append(ws)
        if dead:
            with self._lock:
                for ws in dead:
                    self._connections.discard(ws)

    def broadcast(self, event_type: str, data: dict[str, Any] | None = None) -> None:
        """Broadcast a live sync event from any sync/async thread."""
        msg = json.dumps({"event": event_type, "data": data or {}})
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self._send_all(msg))
            return
        except RuntimeError:
            pass
        if self._loop is not None and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(self._send_all(msg), self._loop)


live_sync = LiveSyncHub()
