"""Strict 'SARA' / 'Hey SARA' continuous ring-buffer wake listener, anti-system-audio filter & fullscreen launcher."""

from __future__ import annotations

from collections import deque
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


def _focus_existing_sara_fullscreen() -> bool:
    """Maximize/focus an existing SARA window on Win32; returns True if already open."""
    if sys.platform != "win32":
        return False
    found = False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        SW_MAXIMIZE = 3
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd: int, _lparam: int) -> bool:
            nonlocal found
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.lower()
            if ("sara //" in title or "sara agent" in title or "holographic ai command center" in title) and (
                "edge" in title or "chrome" in title or "command center" in title or "hud" in title or "sara" in title
            ):
                user32.ShowWindow(hwnd, SW_MAXIMIZE)
                user32.SetForegroundWindow(hwnd)
                found = True
            return True

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        pass
    return found


def open_sara_app(url: str = "http://127.0.0.1:8000", fullscreen: bool = False) -> dict[str, Any]:
    """Focus existing SARA window if open; otherwise launch as a normal maximized Windows app."""
    if sys.platform != "win32":
        return {"launched": False, "fullscreen": fullscreen, "url": url, "reason": "Non-Windows OS"}

    # Strict single-window enforcement: never spawn duplicate SARA browser windows
    if _focus_existing_sara_fullscreen():
        return {"launched": True, "already_open": True, "focused": True, "fullscreen": fullscreen, "url": url}

    no_win = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
    flags = [f"--app={url}", "--start-maximized"]
    if fullscreen:
        flags.append("--start-fullscreen")

    edge_candidates = [
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]
    edge = next((p for p in edge_candidates if p and Path(p).exists()), None)
    if edge:
        subprocess.Popen([edge, *flags], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=no_win)
        return {"launched": True, "fullscreen": fullscreen, "browser": "msedge", "flags": flags, "url": url}

    chrome = shutil.which("chrome") or r"C:\Program Files\Google\Chrome\Application\chrome.exe"
    if chrome and Path(chrome).exists():
        subprocess.Popen([chrome, *flags], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=no_win)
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
        dev = raw = iface = meter = None
        try:
            dev = AudioUtilities.GetSpeakers()
            raw = getattr(dev, "_dev", dev)
            iface = raw.Activate(IAudioMeterInformation._iid_, CLSCTX_ALL, None)
            meter = iface.QueryInterface(IAudioMeterInformation)
            return float(meter.GetPeakValue())
        finally:
            meter = iface = raw = dev = None
            pythoncom.CoUninitialize()
    except Exception:
        return 0.0


def should_suppress_for_system_audio(mic_rms: float, speaker_peak: float | None = None) -> bool:
    """Suppress wake evaluation during SARA TTS or when loud system speakers dominate the mic."""
    if is_tts_wake_suppressed():
        return True
    peak = get_system_audio_peak() if speaker_peak is None else float(speaker_peak)
    # Only suppress when speakers are genuinely loud (>0.30) and mic pickup looks like quiet bleed
    if peak > 0.30 and mic_rms < (peak * 0.25):
        return True
    return False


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
        if no_speech > 0.45 or avg_logprob < -1.15:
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
    """Continuous ring-buffer physical-mic listener strictly matching 'Hey SARA' / 'SARA'."""

    def __init__(self, db: Any, agent: Any = None, threshold: float = 0.012) -> None:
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
            self._thread.join(timeout=2.5)

    def get_custom_words(self) -> list[str]:
        raw = self.db.get_settings_map().get("wake_word_list", "")
        return sanitize_wake_words(raw)

    def status(self) -> dict[str, Any]:
        active = self.running and (self._thread is not None and self._thread.is_alive())
        return {
            "running": active,
            "mic_mode": "always_on" if active else "on_demand_eco",
            "wake_word": "Hey SARA / SARA",
            "wake_words": self.get_custom_words(),
            "strict_mode": True,
            "continuous_ring_buffer": active,
            "system_audio_guard": True,
            "threshold": self.threshold,
            "trigger_count": self.trigger_count,
            "suppressed_count": self.suppressed_count,
            "last_heard": self.last_heard,
            "last_error": self.last_error,
        }

    def evaluate_audio_window(self, mono_samples: np.ndarray, src_rate: int = 16000) -> dict[str, Any]:
        """Process a captured PCM audio window through anti-echo, vocal-band, Whisper, and strict wake gates."""
        if mono_samples.size == 0:
            return {"matched": False, "reason": "empty"}
        rms = float(np.sqrt(np.mean(np.square(mono_samples))))
        if rms < self.threshold:
            return {"matched": False, "reason": "below_threshold", "rms": rms}

        if should_suppress_for_system_audio(rms):
            self.suppressed_count += 1
            return {"matched": False, "reason": "system_audio_or_tts_suppressed", "rms": rms}

        audio_16k = _resample_to_16k(mono_samples, src_rate)
        if not has_human_speech_band(audio_16k, 16000):
            return {"matched": False, "reason": "non_vocal_spectrum", "rms": rms}

        # Zero-pad 200ms on both ends so single-word "SARA" never clips at boundary
        pad = np.zeros(3200, dtype=np.float32)
        padded = np.concatenate([pad, audio_16k, pad])

        model = _get_whisper_model(multilingual=False)
        segments, _ = model.transcribe(
            padded,
            beam_size=2,
            vad_filter=False,
            initial_prompt="Sara, Hey Sara.",
        )
        ok_conf, transcript = is_confident_wake_segments(list(segments))
        if not ok_conf or not transcript:
            return {"matched": False, "reason": "low_confidence", "rms": rms}

        self.last_heard = transcript
        matched, trailing = match_wake_phrase(transcript, self.get_custom_words())
        return {
            "matched": matched,
            "transcript": transcript,
            "trailing": trailing,
            "rms": round(rms, 5),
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
        new_threshold = max(0.008, min(0.06, round(rms * 0.42, 4))) if rms > 0.004 else self.threshold
        self.threshold = new_threshold
        self.db.set_setting("wake_word_threshold", str(new_threshold))
        res = self.evaluate_audio_window(mono, src_rate=sr)
        return {
            "transcript": res.get("transcript", ""),
            "matched": bool(res.get("matched", False)),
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
                self.threshold = max(0.008, float(saved))
            except ValueError:
                pass

        # Continuous overlapping 2.4s ring buffer so wake phrases are never sliced across chunk edges
        window_samples = int(sr * 2.4)
        ring: deque[np.ndarray] = deque()
        ring_samples = 0
        ring_lock = threading.Lock()

        def _audio_cb(indata: np.ndarray, _frames: int, _time_info: Any, _status: Any) -> None:
            nonlocal ring_samples
            chunk = indata[:, 0].copy()
            with ring_lock:
                ring.append(chunk)
                ring_samples += chunk.size
                while ring_samples > window_samples and len(ring) > 1:
                    oldest = ring.popleft()
                    ring_samples -= oldest.size

        self.running = True
        self.last_error = ""

        try:
            with sd.InputStream(
                samplerate=sr,
                channels=1,
                dtype="float32",
                blocksize=int(sr * 0.15),
                device=dev_idx,
                callback=_audio_cb,
            ):
                while not self._stop_event.wait(0.55):
                    try:
                        with ring_lock:
                            if ring_samples < int(sr * 0.9):
                                continue
                            snap = np.concatenate(list(ring))
                        res = self.evaluate_audio_window(snap, src_rate=sr)
                        now = time.monotonic()
                        if res.get("matched") and (now - self.last_triggered_at) > 6.5:
                            self.last_triggered_at = now
                            self.trigger_count += 1
                            with ring_lock:
                                ring.clear()
                                ring_samples = 0
                            transcript = res.get("transcript", "Hey SARA")
                            trailing = res.get("trailing", "")
                            open_sara_app(f"http://127.0.0.1:{settings.port}", fullscreen=False)
                            self.db.log_activity(
                                "wake.triggered",
                                f"Strict Wake Word ('{transcript}') -> Focused SARA Window",
                            )
                            live_sync.broadcast(
                                "wake.triggered",
                                {"transcript": transcript, "trailing": trailing, "fullscreen": False},
                            )
                            if trailing and self.agent is not None:
                                self.agent.handle_chat(user_message=trailing, voice_fast_path=True)
                    except Exception as exc:
                        self.last_error = str(exc)
                        self._stop_event.wait(1.5)
        except Exception as exc:
            self.last_error = f"InputStream failed: {exc}"

        self.running = False
