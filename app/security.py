"""Security Shield middleware, rate limiter, input/path guards, and crash protection for SARA AGENT."""

from __future__ import annotations

import time
from collections import defaultdict, deque
from pathlib import Path
from threading import Lock
from typing import Any, Callable

from fastapi import Request, Response
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

ALLOWED_LOCAL_ORIGINS = [
    "http://127.0.0.1:8000",
    "http://localhost:8000",
    "http://127.0.0.1:5173",
    "http://localhost:5173",
    "capacitor://localhost",
    "http://localhost",
    "https://localhost",
]

MAX_UPLOAD_BYTES = 15 * 1024 * 1024  # 15 MB max for audio/files
MAX_JSON_BODY_BYTES = 2 * 1024 * 1024  # 2 MB max for JSON requests

# Sliding-window rate limits per client IP (requests per 60 seconds)
RATE_LIMITS: dict[str, int] = {
    "/api/chat": 60,
    "/api/voice/": 60,
    "/api/google/": 45,
    "/api/phone/": 240,
}


class SlidingWindowLimiter:
    """Thread-safe in-memory rate limiter keyed by (ip, bucket)."""

    def __init__(self) -> None:
        self._hits: dict[tuple[str, str], deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def allow(self, ip: str, bucket: str, limit: int, window_sec: float = 60.0) -> bool:
        now = time.monotonic()
        cutoff = now - window_sec
        key = (ip, bucket)
        with self._lock:
            q = self._hits[key]
            while q and q[0] < cutoff:
                q.popleft()
            if len(q) >= limit:
                return False
            q.append(now)
            return True


_limiter = SlidingWindowLimiter()


def is_safe_workspace_path(target_path: str | Path, allowed_root: Path | None = None) -> bool:
    """Only allow existing directories inside the configured workspace sandbox."""
    try:
        resolved = Path(target_path).resolve()
    except Exception:
        return False
    lower = str(resolved).lower()
    blocked_prefixes = (
        "c:\\windows",
        "c:\\program files",
        "c:\\program files (x86)",
        "/etc",
        "/usr",
        "/bin",
        "/sys",
        "/proc",
    )
    if any(lower.startswith(prefix) for prefix in blocked_prefixes):
        return False
    if not resolved.exists() or not resolved.is_dir():
        return False
    if allowed_root is not None:
        try:
            resolved.relative_to(Path(allowed_root).resolve())
        except (ValueError, OSError):
            return False
    return True


class SecurityShieldMiddleware(BaseHTTPMiddleware):
    """Applies security headers, body size caps, rate limiting, and fail-safe error handling."""

    async def dispatch(self, request: Request, call_next: Callable[[Request], Any]) -> Response:
        path = request.url.path
        raw_ip = request.client.host if request.client else "127.0.0.1"
        forwarded_for = request.headers.get("x-forwarded-for", "").strip()
        if forwarded_for and raw_ip in ("127.0.0.1", "::1"):
            client_ip = forwarded_for.split(",")[0].strip()
        else:
            client_ip = raw_ip

        def _secure(response: Response) -> Response:
            """Apply headers to every response, including early shield rejections."""
            if path == "/" or path.startswith("/static/"):
                response.headers["Cache-Control"] = "no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
            response.headers["Permissions-Policy"] = "camera=(), geolocation=(), microphone=(self)"
            response.headers["Content-Security-Policy"] = (
                "default-src 'self'; "
                "script-src 'self' 'unsafe-inline' https://cdn.tailwindcss.com; "
                "style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
                "font-src 'self' https://fonts.gstatic.com; "
                "img-src 'self' data: blob: https://lh3.googleusercontent.com https://lh3.google.com; "
                "media-src 'self' blob:; "
                "connect-src 'self' ws: wss:; "
                "frame-ancestors 'none';"
            )
            return response

        # 1. Body size protection
        content_length = request.headers.get("content-length")
        if content_length and content_length.isdigit():
            size = int(content_length)
            cap = MAX_UPLOAD_BYTES if "/transcribe" in path or "/credentials" in path else MAX_JSON_BODY_BYTES
            if size > cap:
                return _secure(
                    JSONResponse(
                        status_code=413,
                        content={"detail": f"Request payload exceeds safety limit ({cap // 1024} KB)."},
                    )
                )

        # 2. Rate limiting for expensive AI / Voice / Google endpoints.
        # OPTIONS preflights carry no work and must never consume a client's quota.
        if request.method != "OPTIONS":
            for prefix, limit in RATE_LIMITS.items():
                if path.startswith(prefix):
                    if not _limiter.allow(client_ip, prefix, limit):
                        return _secure(
                            JSONResponse(
                                status_code=429,
                                content={"detail": "Rate limit exceeded. Please wait a moment before retrying."},
                            )
                        )
                    break

        # 3. Global fail-safe execution so unhandled exceptions never crash the server
        try:
            response = await call_next(request)
        except Exception:
            return _secure(
                JSONResponse(
                    status_code=500,
                    content={"detail": "SARA Shield intercepted an unexpected error to prevent malfunction."},
                )
            )

        return _secure(response)
