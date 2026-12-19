"""Always-on 'SARA' wake-word listener, voice calibrator, and app launcher."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

import numpy as np

from app.config import BASE_DIR, settings
from app.services.live_sync import live_sync
from app.services.voice import _get_whisper_model

# Common Faster-Whisper phonetic spellings for spoken "Hey JARVIS" and "SARA"
DEFAULT_WAKE_WORDS = ["Hey JARVIS", "JARVIS", "SARA", "Hey SARA"]
WAKE_WORD_PATTERNS = (
    r"\bhey\s+jarvis\b",
    r"\bopen\s+jarvis\b",
    r"\bwake\s+up\s+jarvis\b",
    r"\bjarvis\b",
    r"\bhey\s+sara+h?\b",
    r"\bopen\s+sara+h?\b",
    r"\bwake\s+up\s+sara+h?\b",
    r"\bsara+h?\b",
    r"\bsera\b",
)
_WAKE_RE = re.compile("|".join(WAKE_WORD_PATTERNS), re.IGNORECASE)


def match_wake_phrase(transcript: str, custom_words: list[str] | None = None) -> tuple[bool, str]:
    """Return (matched, trailing_command) when 'Hey JARVIS', 'SARA', or custom wake word is detected."""
    clean = re.sub(r"[^\w\s]", " ", (transcript or "").strip())
    clean = re.sub(r"\s+", " ", clean).strip()
    if not clean:
        return False, ""
    pattern = _WAKE_RE
    if custom_words:
        extras = [re.escape(w.strip()) for w in custom_words if w.strip()]
        if extras:
            pattern = re.compile("|".join([*WAKE_WORD_PATTERNS, *(rf"\b{e}\b" for e in extras)]), re.IGNORECASE)
    m = pattern.search(clean)
    if not m:
        return False, ""
    trailing = (clean[m.end():]).strip()
    trailing = re.sub(r"^(?:app|agent|please|now)\b", "", trailing, flags=re.IGNORECASE).strip()
    return True, trailing


def open_sara_app(url: str = "http://127.0.0.1:8000") -> dict[str, Any]:
    """Launch or focus the SARA AGENT desktop app window on Windows."""
    if sys.platform != "win32":
        return {"launched": False, "url": url, "reason": "Non-Windows OS"}

    edge_candidates = [
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    edge = next((p for p in edge_candidates if p and Path(p).exists()), None)
    if edge:
        subprocess.Popen([edge, f"--app={url}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"launched": True, "browser": "msedge", "url": url}

    chrome = shutil.which("chrome") or r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    if chrome and Path(chrome).exists():
        subprocess.Popen([chrome, f"--app={url}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"launched": True, "browser": "chrome", "url": url}

    os.startfile(url)  # type: ignore[attr-defined]
    return {"launched": True, "browser": "default", "url": url}


def _resample_to_16k(mono: np.ndarray, src_rate: int) -> np.ndarray:
    if src_rate == 16000 or mono.size == 0:
        return mono.astype(np.float32, copy=False)
    dst_len = max(1, int(round(mono.size * (16000.0 / float(src_rate)))))
    x_old = np.linspace(0.0, float(mono.size - 1), num=mono.size, dtype=np.float32)
    x_new = np.linspace(0.0, float(mono.size - 1), num=dst_len, dtype=np.float32)
    return np.interp(x_new, x_old, mono).astype(np.float32)


class WakeWordListener:
    """Background microphone thread that listens for 'SARA' and opens/commands the app."""

    def __init__(self, db: Any, agent: Any = None, threshold: float = 0.015) -> None:
        self.db = db
        self.agent = agent
        self.threshold = threshold
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.running = False
        self.last_heard = ""
        self.last_triggered_at = 0.0
        self.trigger_count = 0
        self.last_error = ""

    def start(self) -> bool:
        if self._thread is not None and self._thread.is_alive():
            return True
        if sys.platform != "win32":
            return False
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="sara-wake-listener")
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop_event.set()
        self.running = False
        if self._thread is not None:
            self._thread.join(timeout=2.0)

    def get_custom_words(self) -> list[str]:
        raw = self.db.get_settings_map().get("wake_word_list", "")
        if not raw:
            return list(DEFAULT_WAKE_WORDS)
        return [w.strip() for w in raw.split(",") if w.strip()]

    def status(self) -> dict[str, Any]:
        return {
            "running": self.running and (self._thread is not None and self._thread.is_alive()),
            "wake_word": "Hey JARVIS / SARA",
            "wake_words": self.get_custom_words(),
            "threshold": self.threshold,
            "trigger_count": self.trigger_count,
            "last_heard": self.last_heard,
            "last_error": self.last_error,
        }

    def calibrate_once(self, seconds: float = 2.5) -> dict[str, Any]:
        """Record a short 'SARA' sample from the default mic to tune threshold and verify recognition."""
        import sounddevice as sd

        dev_info = sd.query_devices(kind="input")
        sr = int(dev_info.get("default_samplerate") or 44100)
        rec = sd.rec(int(seconds * sr), samplerate=sr, channels=1, dtype="float32")
        sd.wait()
        mono = rec.reshape(-1)
        rms = float(np.sqrt(np.mean(np.square(mono)))) if mono.size else 0.0
        audio_16k = _resample_to_16k(mono, sr)
        model = _get_whisper_model()
        segments, _ = model.transcribe(
            audio_16k,
            beam_size=1,
            vad_filter=True,
            initial_prompt="Hey JARVIS, JARVIS, SARA, Hey SARA, Open SARA",
        )
        transcript = " ".join(s.text.strip() for s in segments if s.text.strip()).strip()
        matched, _ = match_wake_phrase(transcript, self.get_custom_words())
        new_threshold = max(0.008, min(0.08, round(rms * 0.45, 4))) if rms > 0.005 else self.threshold
        self.threshold = new_threshold
        self.db.set_setting("wake_word_threshold", str(new_threshold))
        return {
            "transcript": transcript,
            "matched": matched,
            "rms": round(rms, 5),
            "threshold": new_threshold,
            "mic": dev_info.get("name", "Default Mic"),
        }

    def _loop(self) -> None:
        try:
            import sounddevice as sd
            dev_info = sd.query_devices(kind="input")
            sr = int(dev_info.get("default_samplerate") or 44100)
        except Exception as exc:
            self.last_error = f"Mic unavailable: {exc}"
            self.running = False
            return

        saved = self.db.get_settings_map().get("wake_word_threshold")
        if saved:
            try:
                self.threshold = float(saved)
            except ValueError:
                pass

        self.running = True
        self.last_error = ""
        chunk_sec = 1.6

        while not self._stop_event.is_set():
            try:
                rec = sd.rec(int(chunk_sec * sr), samplerate=sr, channels=1, dtype="float32")
                sd.wait()
                if self._stop_event.is_set():
                    break
                mono = rec.reshape(-1)
                rms = float(np.sqrt(np.mean(np.square(mono)))) if mono.size else 0.0
                if rms < self.threshold:
                    continue

                audio_16k = _resample_to_16k(mono, sr)
                model = _get_whisper_model()
                segments, _ = model.transcribe(
                    audio_16k,
                    beam_size=1,
                    vad_filter=True,
                    initial_prompt="Hey JARVIS, JARVIS, SARA, Hey SARA, Open SARA",
                )
                transcript = " ".join(s.text.strip() for s in segments if s.text.strip()).strip()
                if transcript:
                    self.last_heard = transcript
                matched, trailing = match_wake_phrase(transcript, self.get_custom_words())
                now = time.monotonic()
                if matched and (now - self.last_triggered_at) > 6.0:
                    self.last_triggered_at = now
                    self.trigger_count += 1
                    open_sara_app(f"http://127.0.0.1:{settings.port}")
                    self.db.log_activity("wake.triggered", f"Wake word 'SARA' detected: {transcript}")
                    live_sync.broadcast("wake.triggered", {"transcript": transcript, "trailing": trailing})
                    if trailing and self.agent is not None:
                        self.agent.handle_chat(user_message=trailing)
            except Exception as exc:
                self.last_error = str(exc)
                self._stop_event.wait(2.0)

        self.running = False
