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
        self._phone_connections: set[WebSocket] = set()
        self._phone_device: dict[str, Any] = {}
        self._lock = threading.Lock()
        self._loop: asyncio.AbstractEventLoop | None = None

    def set_phone_device(self, info: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            self._phone_device = {**self._phone_device, **info}
            return dict(self._phone_device)

    def get_phone_device(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._phone_device)

    def set_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def phone_count(self) -> int:
        with self._lock:
            return len(self._phone_connections)

    async def connect(self, ws: WebSocket, is_phone: bool = False) -> None:
        await ws.accept()
        with self._lock:
            prev_phones = len(self._phone_connections)
            self._connections.add(ws)
            if is_phone:
                self._phone_connections.add(ws)
            now_phones = len(self._phone_connections)
        if self._loop is None:
            try:
                self._loop = asyncio.get_running_loop()
            except RuntimeError:
                pass
        if is_phone and prev_phones == 0 and now_phones > 0:
            self.broadcast("phone.connected", {"connected": True, "phone_count": now_phones})

    def disconnect(self, ws: WebSocket) -> None:
        went_offline = False
        with self._lock:
            self._connections.discard(ws)
            if ws in self._phone_connections:
                self._phone_connections.discard(ws)
                went_offline = len(self._phone_connections) == 0
        if went_offline:
            self.broadcast("phone.disconnected", {"connected": False, "phone_count": 0})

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
                    self._phone_connections.discard(ws)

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
