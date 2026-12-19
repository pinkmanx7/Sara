"""Strict 'SARA' / 'Hey SARA' wake-word listener, anti-system-audio filter, and fullscreen launcher."""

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

from app.config import settings
from app.services.live_sync import live_sync
from app.services.voice import _get_whisper_model, is_tts_wake_suppressed

# Strict allowlist: ONLY exact spoken "Hey SARA" or "SARA" may open the SARA app.
DEFAULT_WAKE_WORDS = ["Hey SARA", "SARA"]
STRICT_WAKE_NORMALIZED = {"sara", "hey sara"}
_STRICT_WAKE_RE = re.compile(r"^(?:hey\s+sara|sara)(?:\s+(?P<trailing>.+))?$", re.IGNORECASE)
_LOOPBACK_DEVICE_TOKENS = ("stereo mix", "what u hear", "loopback", "pc speaker", "wave out", "cable output")


def sanitize_wake_words(raw: str | list[str] | None) -> list[str]:
    """Enforce that app-opening wake phrases are strictly 'Hey SARA' and/or 'SARA'."""
    items = raw.split(",") if isinstance(raw, str) else list(raw or [])
    kept: list[str] = []
    for item in items:
        norm = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", item)).strip().lower()
        if norm in STRICT_WAKE_NORMALIZED:
            canon = "Hey SARA" if norm == "hey sara" else "SARA"
            if canon not in kept:
                kept.append(canon)
    return kept or list(DEFAULT_WAKE_WORDS)


def match_wake_phrase(transcript: str, custom_words: list[str] | None = None) -> tuple[bool, str]:
    """Return (True, trailing_cmd) strictly when transcript starts with 'Hey SARA' or 'SARA' only."""
    clean = re.sub(r"[^\w\s]", " ", (transcript or "").strip())
    clean = re.sub(r"\s+", " ", clean).strip()
    if not clean:
        return False, ""

    m = _STRICT_WAKE_RE.match(clean)
    if not m:
        return False, ""

    allowed = {w.lower() for w in sanitize_wake_words(custom_words)}
    matched_prefix = "hey sara" if clean.lower().startswith("hey sara") else "sara"
    if matched_prefix not in allowed and "sara" not in allowed and "hey sara" not in allowed:
        return False, ""

    trailing = (m.group("trailing") or "").strip()
    trailing = re.sub(
        r"^(?:app|agent|please|now|can you|could you|would you)\b[\s,]*",
        "",
        trailing,
        flags=re.IGNORECASE,
    ).strip()
    return True, trailing


def _focus_existing_sara_fullscreen() -> None:
    """Best-effort maximize/focus any open SARA Edge/Chrome window on Win32."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        SW_MAXIMIZE = 3
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd: int, _lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.lower()
            if "sara" in title and ("agent" in title or "hud" in title or "edge" in title or "chrome" in title):
                user32.ShowWindow(hwnd, SW_MAXIMIZE)
                user32.SetForegroundWindow(hwnd)
            return True

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        pass


def open_sara_app(url: str = "http://127.0.0.1:8000", fullscreen: bool = True) -> dict[str, Any]:
    """Launch or focus the SARA AGENT desktop app window in fullscreen mode on Windows."""
    if sys.platform != "win32":
        return {"launched": False, "fullscreen": fullscreen, "url": url, "reason": "Non-Windows OS"}

    flags = [f"--app={url}"]
    if fullscreen:
        flags.extend(["--start-fullscreen", "--start-maximized"])

    edge_candidates = [
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    edge = next((p for p in edge_candidates if p and Path(p).exists()), None)
    if edge:
        subprocess.Popen([edge, *flags], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _focus_existing_sara_fullscreen()
        return {"launched": True, "fullscreen": fullscreen, "browser": "msedge", "flags": flags, "url": url}

    chrome = shutil.which("chrome") or r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    if chrome and Path(chrome).exists():
        subprocess.Popen([chrome, *flags], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _focus_existing_sara_fullscreen()
        return {"launched": True, "fullscreen": fullscreen, "browser": "chrome", "flags": flags, "url": url}

    os.startfile(url)  # type: ignore[attr-defined]
    return {"launched": True, "fullscreen": fullscreen, "browser": "default", "url": url}


def _resample_to_16k(mono: np.ndarray, src_rate: int) -> np.ndarray:
    if src_rate == 16000 or mono.size == 0:
        return mono.astype(np.float32, copy=False)
    dst_len = max(1, int(round(mono.size * (16000.0 / float(src_rate)))))
    x_old = np.linspace(0.0, float(mono.size - 1), num=mono.size, dtype=np.float32)
    x_new = np.linspace(0.0, float(mono.size - 1), num=dst_len, dtype=np.float32)
    return np.interp(x_new, x_old, mono).astype(np.float32)


def get_system_audio_peak() -> float:
    """Measure live Windows speaker output peak (0.0..1.0) to ignore system audio playback."""
    if sys.platform != "win32":
        return 0.0
    try:
        import pythoncom
        from comtypes import CLSCTX_ALL
        from pycaw.pycaw import AudioUtilities, IAudioMeterInformation

        pythoncom.CoInitialize()
        try:
            dev = AudioUtilities.GetSpeakers()
            raw = getattr(dev, "_dev", dev)
            iface = raw.Activate(IAudioMeterInformation._iid_, CLSCTX_ALL, None)
            meter = iface.QueryInterface(IAudioMeterInformation)
            return float(meter.GetPeakValue())
        finally:
            pythoncom.CoUninitialize()
    except Exception:
        return 0.0


def has_human_speech_band(mono_16k: np.ndarray, sample_rate: int = 16000) -> bool:
    """Check whether audio energy predominantly sits in the 250Hz-3600Hz human vocal band."""
    if mono_16k.size < 400:
        return False
    centered = mono_16k.astype(np.float32) - float(np.mean(mono_16k))
    spec = np.abs(np.fft.rfft(centered))
    total_energy = float(np.sum(spec * spec))
    if total_energy <= 1e-9:
        return False
    freqs = np.fft.rfftfreq(centered.size, d=1.0 / float(sample_rate))
    band = (freqs >= 250.0) & (freqs <= 3600.0)
    band_energy = float(np.sum(spec[band] * spec[band]))
    return (band_energy / total_energy) >= 0.42


def is_confident_wake_segments(segments: list[Any]) -> tuple[bool, str]:
    """Filter out Whisper low-confidence hallucinations and combine verified segment text."""
    kept: list[str] = []
    for seg in segments:
        txt = (getattr(seg, "text", "") or "").strip()
        if not txt:
            continue
        no_speech = float(getattr(seg, "no_speech_prob", 0.0) or 0.0)
        avg_logprob = float(getattr(seg, "avg_logprob", -0.2) or -0.2)
        if no_speech > 0.42 or avg_logprob < -1.15:
            continue
        kept.append(txt)
    joined = " ".join(kept).strip()
    return (bool(joined), joined)


def _select_physical_mic(sd_mod: Any) -> tuple[int | None, dict[str, Any]]:
    """Prefer physical microphone and explicitly skip Stereo Mix / Loopback system audio devices."""
    default_info = sd_mod.query_devices(kind="input")
    name_low = str(default_info.get("name", "")).lower()
    if not any(tok in name_low for tok in _LOOPBACK_DEVICE_TOKENS):
        return None, default_info

    for idx, dev in enumerate(sd_mod.query_devices()):
        if int(dev.get("max_input_channels") or 0) <= 0:
            continue
        cand_name = str(dev.get("name", "")).lower()
        if "microphone" in cand_name and not any(tok in cand_name for tok in _LOOPBACK_DEVICE_TOKENS):
            return idx, dev
    return None, default_info


class WakeWordListener:
    """Background physical-mic thread listening strictly for 'SARA' or 'Hey SARA' while ignoring system audio."""

    def __init__(self, db: Any, agent: Any = None, threshold: float = 0.018) -> None:
        self.db = db
        self.agent = agent
        self.threshold = threshold
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.running = False
        self.last_heard = ""
        self.last_triggered_at = 0.0
        self.trigger_count = 0
        self.suppressed_count = 0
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
        return sanitize_wake_words(raw)

    def status(self) -> dict[str, Any]:
        return {
            "running": self.running and (self._thread is not None and self._thread.is_alive()),
            "wake_word": "Hey SARA / SARA",
            "wake_words": self.get_custom_words(),
            "strict_mode": True,
            "system_audio_guard": True,
            "threshold": self.threshold,
            "trigger_count": self.trigger_count,
            "suppressed_count": self.suppressed_count,
            "last_heard": self.last_heard,
            "last_error": self.last_error,
        }

    def calibrate_once(self, seconds: float = 2.5) -> dict[str, Any]:
        """Record a short 'Hey SARA' / 'SARA' sample from physical mic to tune threshold."""
        import sounddevice as sd

        dev_idx, dev_info = _select_physical_mic(sd)
        sr = int(dev_info.get("default_samplerate") or 44100)
        rec = sd.rec(int(seconds * sr), samplerate=sr, channels=1, dtype="float32", device=dev_idx)
        sd.wait()
        mono = rec.reshape(-1)
        rms = float(np.sqrt(np.mean(np.square(mono)))) if mono.size else 0.0
        audio_16k = _resample_to_16k(mono, sr)
        model = _get_whisper_model()
        segments, _ = model.transcribe(audio_16k, beam_size=1, vad_filter=True)
        _, transcript = is_confident_wake_segments(list(segments))
        matched, _ = match_wake_phrase(transcript, self.get_custom_words())
        new_threshold = max(0.012, min(0.08, round(rms * 0.5, 4))) if rms > 0.005 else self.threshold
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

            dev_idx, dev_info = _select_physical_mic(sd)
            sr = int(dev_info.get("default_samplerate") or 44100)
        except Exception as exc:
            self.last_error = f"Mic unavailable: {exc}"
            self.running = False
            return

        saved = self.db.get_settings_map().get("wake_word_threshold")
        if saved:
            try:
                self.threshold = max(0.012, float(saved))
            except ValueError:
                pass

        self.running = True
        self.last_error = ""
        chunk_sec = 1.6

        while not self._stop_event.is_set():
            try:
                # 1. Suppress capture completely while SARA TTS is playing over speakers
                if is_tts_wake_suppressed():
                    self.suppressed_count += 1
                    self._stop_event.wait(0.35)
                    continue

                # 2. Sample system speaker meter before & after chunk to prevent system audio loopback triggers
                sys_peak_pre = get_system_audio_peak()
                rec = sd.rec(int(chunk_sec * sr), samplerate=sr, channels=1, dtype="float32", device=dev_idx)
                sd.wait()
                if self._stop_event.is_set():
                    break
                sys_peak_post = get_system_audio_peak()

                if is_tts_wake_suppressed() or max(sys_peak_pre, sys_peak_post) > 0.035:
                    self.suppressed_count += 1
                    continue

                mono = rec.reshape(-1)
                rms = float(np.sqrt(np.mean(np.square(mono)))) if mono.size else 0.0
                if rms < self.threshold:
                    continue

                # 3. Ensure frame sits inside human speech vocal band (filters hum/noise/clicks)
                audio_16k = _resample_to_16k(mono, sr)
                if not has_human_speech_band(audio_16k, 16000):
                    continue

                # 4. Run unbiased Whisper without wake-word prompt priming & verify segment confidence
                model = _get_whisper_model()
                segments, _ = model.transcribe(audio_16k, beam_size=1, vad_filter=True)
                ok_conf, transcript = is_confident_wake_segments(list(segments))
                if not ok_conf or not transcript:
                    continue

                self.last_heard = transcript
                matched, trailing = match_wake_phrase(transcript, self.get_custom_words())
                now = time.monotonic()
                if matched and (now - self.last_triggered_at) > 8.0:
                    self.last_triggered_at = now
                    self.trigger_count += 1
                    open_sara_app(f"http://127.0.0.1:{settings.port}", fullscreen=True)
                    self.db.log_activity("wake.triggered", f"Strict Wake Word detected ('{transcript}') -> Opened SARA Fullscreen")
                    live_sync.broadcast("wake.triggered", {"transcript": transcript, "trailing": trailing, "fullscreen": True})
                    if trailing and self.agent is not None:
                        self.agent.handle_chat(user_message=trailing)
            except Exception as exc:
                self.last_error = str(exc)
                self._stop_event.wait(2.0)

        self.running = False
