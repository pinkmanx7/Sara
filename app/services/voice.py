"""Local AI Voice Pipeline: Faster-Whisper STT + Piper Bold High-Pitch Neural Voice + SAPI fallback."""

from __future__ import annotations

import html
import io
import os
import re
import tempfile
import threading
import wave
from pathlib import Path
from typing import Any

from app.config import BASE_DIR

VOICE_MODELS_DIR = BASE_DIR / "models" / "voice"
KOKORO_MODELS_DIR = BASE_DIR / "models" / "kokoro"
_TAMIL_RE = re.compile(r"[\u0B80-\u0BFF]")

_whisper_lock = threading.Lock()
_whisper_models: dict[str, Any] = {}
_kokoro_lock = threading.Lock()
_kokoro_instance: Any = None
_wake_suppress_until: float = 0.0
_wake_suppress_lock = threading.Lock()
_LAST_VOICE_USE_MONO: float = 0.0


def mark_tts_active(duration_seconds: float = 3.0) -> None:
    """Suppress wake-word mic listening while SARA TTS audio plays so speaker echo cannot self-trigger."""
    import time

    global _wake_suppress_until
    pad = max(1.5, min(20.0, float(duration_seconds) + 1.5))
    until = time.monotonic() + pad
    with _wake_suppress_lock:
        if until > _wake_suppress_until:
            _wake_suppress_until = until


def is_tts_wake_suppressed() -> bool:
    """Return True while recent TTS playback may still echo into the microphone."""
    import time

    with _wake_suppress_lock:
        return time.monotonic() < _wake_suppress_until


def clear_tts_wake_suppression() -> None:
    """Immediately release TTS wake suppression when Boss interrupts SARA speaking."""
    global _wake_suppress_until
    with _wake_suppress_lock:
        _wake_suppress_until = 0.0

VOICE_PRESETS: dict[str, dict[str, Any]] = {
    "bold_high": {"label": "SARA Bold High-Pitch", "voice_name": "en_US-kristin-medium", "pitch": 5, "rate": 2, "engine": "piper"},
    "kokoro_hd": {"label": "Kokoro HD Bella", "voice_name": "af_bella", "pitch": 1, "rate": 1, "engine": "kokoro"},
    "kokoro_sarah": {"label": "Kokoro HD Sarah", "voice_name": "af_sarah", "pitch": 1, "rate": 1, "engine": "kokoro"},
    "kokoro_adam": {"label": "Kokoro HD Adam (Male)", "voice_name": "am_adam", "pitch": -1, "rate": 1, "engine": "kokoro"},
    "alexa_crisp": {"label": "Alexa-Style Crisp (Amy)", "voice_name": "en_US-amy-medium", "pitch": 2, "rate": 1, "engine": "piper"},
    "jarvis_calm": {"label": "Calm Male (Ryan/HFC)", "voice_name": "en_US-hfc_male-medium", "pitch": -3, "rate": -1, "engine": "piper"},
    "british_alan": {"label": "British Studio (Alan)", "voice_name": "en_GB-alan-medium", "pitch": -1, "rate": 0, "engine": "piper"},
    "tamil_native": {"label": "Tamil Native (ta_IN)", "voice_name": "ta_IN-google-medium", "pitch": 0, "rate": 1, "engine": "piper"},
}

KOKORO_CATALOG: list[tuple[str, str, str]] = [
    ("af_bella", "Female · Warm HD", "en-US"),
    ("af_heart", "Female · Expressive HD", "en-US"),
    ("af_nova", "Female · Crisp HD", "en-US"),
    ("af_sarah", "Female · Assistant HD", "en-US"),
    ("af_sky", "Female · Bright HD", "en-US"),
    ("af_jessica", "Female · Studio HD", "en-US"),
    ("af_kore", "Female · Clear HD", "en-US"),
    ("af_nicole", "Female · Soft HD", "en-US"),
    ("am_adam", "Male · Bold HD", "en-US"),
    ("am_michael", "Male · Calm HD", "en-US"),
    ("am_echo", "Male · Studio HD", "en-US"),
    ("am_fenrir", "Male · Deep HD", "en-US"),
    ("am_liam", "Male · Modern HD", "en-US"),
    ("am_onyx", "Male · Executive HD", "en-US"),
    ("bf_emma", "Female · British HD", "en-GB"),
    ("bf_isabella", "Female · British Warm", "en-GB"),
    ("bm_george", "Male · British Jarvis", "en-GB"),
    ("bm_lewis", "Male · British Crisp", "en-GB"),
    ("hf_alpha", "Female · Hindi HD", "hi-IN"),
    ("hm_omega", "Male · Hindi HD", "hi-IN"),
]

PIPER_DOWNLOAD_CATALOG: list[dict[str, Any]] = [
    {
        "id": "en_US-kristin-medium",
        "label": "Kristin (US Bold Female)",
        "language": "en-US",
        "gender": "Female (Bold High)",
        "size_mb": 60.5,
        "repo_path": "en/en_US/kristin/medium/en_US-kristin-medium",
    },
    {
        "id": "en_US-hfc_male-medium",
        "label": "HFC Male (US Calm)",
        "language": "en-US",
        "gender": "Male",
        "size_mb": 60.3,
        "repo_path": "en/en_US/hfc_male/medium/en_US-hfc_male-medium",
    },
    {
        "id": "en_US-amy-medium",
        "label": "Amy (US Crisp Studio)",
        "language": "en-US",
        "gender": "Female (Studio)",
        "size_mb": 60.3,
        "repo_path": "en/en_US/amy/medium/en_US-amy-medium",
    },
    {
        "id": "en_US-lessac-medium",
        "label": "Lessac (US Balanced Neural)",
        "language": "en-US",
        "gender": "Female (Balanced)",
        "size_mb": 60.3,
        "repo_path": "en/en_US/lessac/medium/en_US-lessac-medium",
    },
    {
        "id": "en_US-ryan-medium",
        "label": "Ryan (US Deep Male)",
        "language": "en-US",
        "gender": "Male (Deep)",
        "size_mb": 60.3,
        "repo_path": "en/en_US/ryan/medium/en_US-ryan-medium",
    },
    {
        "id": "en_GB-alan-medium",
        "label": "Alan (UK Jarvis British)",
        "language": "en-GB",
        "gender": "Male (British)",
        "size_mb": 60.3,
        "repo_path": "en/en_GB/alan/medium/en_GB-alan-medium",
    },
    {
        "id": "ta_IN-google-medium",
        "label": "Tamil Neural (Google/Piper)",
        "language": "ta-IN",
        "gender": "Neural (Tamil)",
        "size_mb": 73.3,
        "repo_path": "",
    },
]

_KOKORO_PREFIXES = ("af_", "am_", "bf_", "bm_", "ef_", "em_", "ff_", "hf_", "hm_", "if_", "im_", "jf_", "jm_", "pf_", "pm_", "zf_", "zm_")

_piper_lock = threading.Lock()
_piper_cache: dict[str, Any] = {}


def clean_speech_text(text: str) -> str:
    """Strip markdown formatting and symbols so speech sounds natural."""
    cleaned = re.sub(r"```[\s\S]*?```", " code block omitted. ", text)
    cleaned = re.sub(r"`([^`]+)`", r"\1", cleaned)
    cleaned = re.sub(r"\*\*([^*]+)\*\*", r"\1", cleaned)
    cleaned = re.sub(r"[*_#>~|]", " ", cleaned)
    cleaned = re.sub(r"https?://\S+", "link", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:2000]


def list_piper_models() -> list[dict[str, str]]:
    """Discover local Piper .onnx voice models inside models/voice/."""
    if not VOICE_MODELS_DIR.exists():
        return []
    models = []
    for onnx in sorted(VOICE_MODELS_DIR.glob("*.onnx")):
        stem_low = onnx.stem.lower()
        gender = "Female (Bold High)" if any(k in stem_low for k in ("kristin", "amy", "jenny", "female")) else (
            "Male" if any(k in stem_low for k in ("male", "alan", "ryan")) else "Neural"
        )
        models.append(
            {
                "name": onnx.stem,
                "path": str(onnx),
                "engine": "piper",
                "gender": gender,
                "age": "Adult",
            }
        )
    return models


def list_available_voices() -> list[dict[str, str]]:
    """List local Kokoro HD neural, Piper neural, Tamil Piper, and Windows SAPI voices."""
    voices: list[dict[str, str]] = []
    if (KOKORO_MODELS_DIR / "kokoro-v1.0.int8.onnx").exists() and (KOKORO_MODELS_DIR / "voices-v1.0.bin").exists():
        for k_name, k_gender, k_lang in KOKORO_CATALOG:
            voices.append({"name": k_name, "engine": "kokoro", "gender": f"{k_gender} ({k_lang})", "language": k_lang, "age": "Neural HD"})
    for pm in list_piper_models():
        pm_lang = "ta-IN" if pm["name"].startswith("ta_") else ("en-GB" if pm["name"].startswith("en_GB") else "en-US")
        pm["language"] = pm_lang
        voices.append(pm)
    try:
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        try:
            speaker = win32com.client.Dispatch("SAPI.SpVoice")
            for token in speaker.GetVoices():
                desc = token.GetDescription()
                gender = "Male" if any(k in desc.lower() for k in ("david", "male", "george", "mark")) else "Female"
                voices.append({"name": desc, "engine": "sapi", "gender": gender, "language": "en-US", "age": "Desktop"})
        finally:
            pythoncom.CoUninitialize()
    except Exception:
        pass
    return voices


_WHISPER_RUNTIME: dict[str, Any] = {"device": "cpu", "compute_type": "int8", "cuda_count": 0}


def touch_voice_activity() -> None:
    import time

    global _LAST_VOICE_USE_MONO
    _LAST_VOICE_USE_MONO = time.monotonic()


def unload_idle_voice_models(max_idle_seconds: float = 90.0, force: bool = False) -> dict[str, Any]:
    """Free Faster-Whisper & Piper/Kokoro weights from RAM when idle so background footprint stays tiny."""
    import gc
    import time

    global _kokoro_instance
    now = time.monotonic()
    idle_for = (now - _LAST_VOICE_USE_MONO) if _LAST_VOICE_USE_MONO > 0 else max_idle_seconds + 1.0
    if not force and idle_for < max_idle_seconds:
        return {"unloaded": False, "idle_seconds": round(idle_for, 1), "loaded_models": len(_whisper_models) + len(_piper_cache)}

    cleared_whisper = 0
    cleared_tts = 0
    with _whisper_lock:
        cleared_whisper = len(_whisper_models)
        _whisper_models.clear()
    with _piper_lock:
        cleared_tts = len(_piper_cache)
        _piper_cache.clear()
    with _kokoro_lock:
        if _kokoro_instance is not None:
            _kokoro_instance = None
            cleared_tts += 1
    if cleared_whisper or cleared_tts:
        gc.collect()
    return {"unloaded": bool(cleared_whisper or cleared_tts), "cleared_whisper": cleared_whisper, "cleared_tts": cleared_tts}


def _detect_cuda_count() -> int:
    try:
        import ctranslate2

        cnt = int(ctranslate2.get_cuda_device_count())
        if cnt <= 0:
            return 0
        # Verify cuBLAS + cuDNN runtime DLLs actually exist on Win32 before using CUDA,
        # otherwise CTranslate2 can hang or fail inside native inference when toolkit isn't installed.
        if os.name == "nt":
            import ctypes

            for req_dll in ("cublas64_12.dll",):
                try:
                    ctypes.WinDLL(req_dll)
                except OSError:
                    return 0
            has_cudnn = False
            for cudnn_dll in ("cudnn_ops64_8.dll", "cudnn64_9.dll", "cudnn64_8.dll"):
                try:
                    ctypes.WinDLL(cudnn_dll)
                    has_cudnn = True
                    break
                except OSError:
                    pass
            if not has_cudnn:
                return 0
        return cnt
    except Exception:
        return 0


def get_voice_engine_telemetry() -> dict[str, Any]:
    cuda_cnt = _detect_cuda_count()
    try:
        import ctranslate2

        raw_gpu_cnt = int(ctranslate2.get_cuda_device_count())
    except Exception:
        raw_gpu_cnt = 0
    _WHISPER_RUNTIME["cuda_count"] = cuda_cnt
    return {
        "cuda_available": cuda_cnt > 0,
        "cuda_devices": cuda_cnt,
        "gpu_detected_raw": raw_gpu_cnt,
        "cuda_runtime_dlls": cuda_cnt > 0,
        "whisper_device": _WHISPER_RUNTIME["device"],
        "compute_type": _WHISPER_RUNTIME["compute_type"],
        "loaded_models": list(_whisper_models.keys()),
        "models_loaded_in_ram": len(_whisper_models) + len(_piper_cache),
        "eco_auto_unload": True,
        "piper_models": [m["name"] for m in list_piper_models()],
        "bilingual": ["en", "ta"],
    }


def _get_whisper_model(multilingual: bool = False, force_cpu: bool = False) -> Any:
    touch_voice_activity()
    model_id = "base" if multilingual else "base.en"
    cache_key = f"{model_id}:{'cpu' if force_cpu else 'auto'}"
    if cache_key in _whisper_models:
        return _whisper_models[cache_key]
    with _whisper_lock:
        if cache_key not in _whisper_models:
            from faster_whisper import WhisperModel

            cuda_cnt = 0 if force_cpu else _detect_cuda_count()
            _WHISPER_RUNTIME["cuda_count"] = cuda_cnt
            if cuda_cnt > 0:
                try:
                    _whisper_models[cache_key] = WhisperModel(model_id, device="cuda", compute_type="float16")
                    _WHISPER_RUNTIME["device"] = "cuda"
                    _WHISPER_RUNTIME["compute_type"] = "float16"
                    return _whisper_models[cache_key]
                except Exception:
                    pass
            _whisper_models[cache_key] = WhisperModel(model_id, device="cpu", compute_type="int8")
            _WHISPER_RUNTIME["device"] = "cpu"
            _WHISPER_RUNTIME["compute_type"] = "int8"
    return _whisper_models[cache_key]


def _decode_audio_to_16k_mono(file_path: str) -> Any:
    """Decode webm/wav/ogg audio to 16kHz mono float32 numpy array without metadata_errors bug."""
    import av
    import numpy as np

    resampler = av.AudioResampler(format="flt", layout="mono", rate=16000)
    chunks: list[np.ndarray] = []
    with av.open(file_path, mode="r") as container:
        audio_stream = next((s for s in container.streams if s.type == "audio"), None)
        if audio_stream is None:
            return np.zeros(0, dtype=np.float32)
        for frame in container.decode(audio_stream):
            for resampled in resampler.resample(frame):
                arr = resampled.to_ndarray()
                chunks.append(arr.reshape(-1))
        for resampled in resampler.resample(None):
            chunks.append(resampled.to_ndarray().reshape(-1))
    if not chunks:
        return np.zeros(0, dtype=np.float32)
    return np.concatenate(chunks).astype(np.float32, copy=False)


def transcribe_audio_with_meta(
    audio_bytes: bytes,
    suffix: str = ".webm",
    language: str | None = None,
) -> dict[str, str]:
    """Transcribe audio locally via Faster-Whisper, returning {text, language}."""
    if not audio_bytes:
        return {"text": "", "language": "en"}
    lang_arg = (language or "").strip().lower()
    use_multi = bool(lang_arg and lang_arg not in ("en", "en-us", "en-gb", "auto"))
    model = _get_whisper_model(multilingual=use_multi)
    fd, tmp_path = tempfile.mkstemp(suffix=suffix or ".webm")
    os.close(fd)
    try:
        Path(tmp_path).write_bytes(audio_bytes)
        audio_np = _decode_audio_to_16k_mono(tmp_path)
        if audio_np.size == 0:
            return {"text": "", "language": "en"}
        whisper_lang = None if lang_arg in ("", "auto", "multi", "multilingual", "en-ta") else lang_arg.split("-")[0]
        prompt = (
            "வணக்கம் சாரா, தமிழ், Hey Sara, open notepad, calculator, local files"
            if use_multi
            else "Hey Sara, Sara, open notepad, calculator, local files, workspace, mute volume, open projects, USD, INR, system status"
        )
        try:
            segments, info = model.transcribe(
                audio_np,
                beam_size=2,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 400},
                language=whisper_lang,
                initial_prompt=prompt,
            )
            text = " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()
        except Exception:
            cpu_model = _get_whisper_model(multilingual=use_multi, force_cpu=True)
            segments, info = cpu_model.transcribe(
                audio_np,
                beam_size=2,
                vad_filter=True,
                vad_parameters={"min_silence_duration_ms": 400},
                language=whisper_lang,
                initial_prompt=prompt,
            )
            text = " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()
        detected = getattr(info, "language", None) or (whisper_lang or "en")
        return {"text": text, "language": str(detected)}
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


def transcribe_audio(audio_bytes: bytes, suffix: str = ".webm", language: str | None = None) -> str:
    """Transcribe recorded microphone audio locally using Faster-Whisper."""
    return transcribe_audio_with_meta(audio_bytes, suffix=suffix, language=language)["text"]


def _get_piper_voice(voice_name: str | None = None) -> Any | None:
    touch_voice_activity()
    models = list_piper_models()
    if not models:
        return None
    chosen = models[0]
    if voice_name:
        for m in models:
            if voice_name.lower() in m["name"].lower():
                chosen = m
                break
    key = chosen["path"]
    if key in _piper_cache:
        return _piper_cache[key]
    with _piper_lock:
        if key not in _piper_cache:
            from piper.voice import PiperVoice

            _piper_cache[key] = PiperVoice.load(key)
    return _piper_cache[key]


def prewarm_voice_pipeline(voice_name: str = "en_US-kristin-medium") -> None:
    """Preload Piper neural TTS and Faster-Whisper STT into memory at startup for instant voice response."""
    try:
        _get_piper_voice(voice_name)
    except Exception:
        pass
    try:
        _get_whisper_model()
    except Exception:
        pass


def _apply_pitch_and_bold_dsp(pcm_bytes: bytes, sample_rate: int, pitch: int) -> tuple[bytes, int]:
    """Shift Piper neural voice pitch cleanly and apply bold presence saturation when pitch >= 2."""
    import numpy as np

    samples = np.frombuffer(pcm_bytes, dtype=np.int16).astype(np.float32)
    if samples.size == 0:
        return pcm_bytes, sample_rate

    p = max(-8, min(10, int(pitch)))
    if p != 0:
        # Pitch shift via linear interpolation + tempo-compensated playback rate
        ratio = 2.0 ** (p / 18.0)
        new_len = max(1, int(round(samples.size / ratio)))
        x_old = np.linspace(0.0, float(samples.size - 1), num=samples.size, dtype=np.float32)
        x_new = np.linspace(0.0, float(samples.size - 1), num=new_len, dtype=np.float32)
        samples = np.interp(x_new, x_old, samples)

    # Bold presence boost: gentle harmonic compression + normalized punch
    if p >= 2:
        norm = samples / 32768.0
        bold = np.tanh(norm * 1.32) / np.tanh(1.32)
        samples = np.clip(bold * 31500.0, -32767.0, 32767.0)

    return samples.astype(np.int16).tobytes(), sample_rate


def _synthesize_piper_wav(text: str, voice_name: str | None, pitch: int, rate: int) -> bytes | None:
    voice = _get_piper_voice(voice_name)
    if voice is None:
        return None
    from piper.config import SynthesisConfig

    # Map rate (-5..6) and compensate tempo slightly when pitch-shifting up
    p = max(-8, min(10, int(pitch)))
    pitch_tempo_comp = 1.0 / (2.0 ** (p / 18.0)) if p != 0 else 1.0
    base_len = max(0.70, min(1.35, 1.0 - (int(rate) * 0.05)))
    length_scale = max(0.55, min(1.50, base_len * pitch_tempo_comp))
    syn_cfg = SynthesisConfig(length_scale=length_scale)
    raw_buf = io.BytesIO()
    with wave.open(raw_buf, "wb") as wav_file:
        voice.synthesize_wav(text, wav_file, syn_config=syn_cfg)

    raw_buf.seek(0)
    with wave.open(raw_buf, "rb") as w_in:
        params = w_in.getparams()
        frames = w_in.readframes(w_in.getnframes())

    shaped_frames, out_rate = _apply_pitch_and_bold_dsp(frames, params.framerate, pitch=p)
    out_buf = io.BytesIO()
    with wave.open(out_buf, "wb") as w_out:
        w_out.setnchannels(params.nchannels)
        w_out.setsampwidth(params.sampwidth)
        w_out.setframerate(out_rate)
        w_out.writeframes(shaped_frames)
    return out_buf.getvalue()


def _synthesize_sapi_wav(text: str, voice_name: str, pitch: int, rate: int) -> bytes:
    import pythoncom
    import win32com.client

    fd, tmp_path = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    pythoncom.CoInitialize()
    try:
        speaker = win32com.client.Dispatch("SAPI.SpVoice")
        selected = None
        for token in speaker.GetVoices():
            desc = token.GetDescription()
            if voice_name and voice_name.lower() in desc.lower():
                selected = token
                break
            if selected is None and any(k in desc.lower() for k in ("david", "george", "mark", "male")):
                selected = token
        if selected is not None:
            speaker.Voice = selected

        speaker.Rate = max(-10, min(10, int(rate)))
        speaker.Volume = 100

        stream = win32com.client.Dispatch("SAPI.SpFileStream")
        stream.Open(tmp_path, 3, False)
        speaker.AudioOutputStream = stream
        try:
            escaped = html.escape(text)
            ssml = f'<pitch absmiddle="{int(pitch)}">{escaped}</pitch>'
            speaker.Speak(ssml, 8)
        finally:
            stream.Close()

        return Path(tmp_path).read_bytes()
    finally:
        pythoncom.CoUninitialize()
        try:
            os.remove(tmp_path)
        except OSError:
            pass


def _get_kokoro() -> Any | None:
    global _kokoro_instance
    onnx_p = KOKORO_MODELS_DIR / "kokoro-v1.0.int8.onnx"
    voices_p = KOKORO_MODELS_DIR / "voices-v1.0.bin"
    if not onnx_p.exists() or not voices_p.exists():
        return None
    if _kokoro_instance is not None:
        return _kokoro_instance
    with _kokoro_lock:
        if _kokoro_instance is None:
            from kokoro_onnx import Kokoro

            _kokoro_instance = Kokoro(str(onnx_p), str(voices_p))
    return _kokoro_instance


def _kokoro_lang_for_voice(voice_name: str) -> str:
    low = (voice_name or "af_bella").strip().lower()
    if low.startswith(("bf_", "bm_")):
        return "en-gb"
    if low.startswith(("hf_", "hm_")):
        return "hi"
    if low.startswith(("jf_", "jm_")):
        return "ja"
    if low.startswith("ff_"):
        return "fr-fr"
    if low.startswith(("ef_", "em_")):
        return "es"
    return "en-us"


def _synthesize_kokoro_wav(text: str, voice_name: str | None, pitch: int, rate: int) -> bytes | None:
    kokoro = _get_kokoro()
    if kokoro is None:
        return None
    import numpy as np

    chosen = (voice_name or "af_bella").strip()
    if not chosen.lower().startswith(_KOKORO_PREFIXES):
        chosen = "af_bella"
    lang_code = _kokoro_lang_for_voice(chosen)
    speed = max(0.75, min(1.45, 1.0 + (int(rate) * 0.05)))
    samples, sr = kokoro.create(text, voice=chosen, speed=speed, lang=lang_code)
    pcm = (np.clip(samples, -1.0, 1.0) * 32767.0).astype(np.int16).tobytes()
    shaped, out_rate = _apply_pitch_and_bold_dsp(pcm, int(sr), pitch=pitch)
    out_buf = io.BytesIO()
    with wave.open(out_buf, "wb") as w_out:
        w_out.setnchannels(1)
        w_out.setsampwidth(2)
        w_out.setframerate(out_rate)
        w_out.writeframes(shaped)
    return out_buf.getvalue()


def infer_engine_for_voice(voice_name: str | None, requested_engine: str | None = None) -> str:
    """Resolve the true synthesis engine from voice_name so voice switches never mismatch."""
    v = (voice_name or "").strip()
    low = v.lower()
    if low.startswith(_KOKORO_PREFIXES):
        return "kokoro"
    if any(low == m["name"].lower() or low in m["name"].lower() for m in list_piper_models()) and ("medium" in low or "-" in low):
        return "piper"
    if "microsoft" in low or "desktop" in low:
        return "sapi"
    return (requested_engine or "piper").strip().lower() or "piper"


def synthesize_character_speech(
    text: str,
    voice_name: str = "en_US-kristin-medium",
    pitch: int = 5,
    rate: int = 2,
    engine: str = "piper",
) -> bytes:
    """Synthesize a crisp English or Tamil voice WAV locally (Kokoro HD, Piper Neural, Tamil Piper, or SAPI)."""
    spoken = clean_speech_text(text)
    if not spoken:
        return b""

    # Capability #2: Auto-route Tamil script cleanly to local native Tamil Piper model
    if _TAMIL_RE.search(spoken):
        wav_ta = _synthesize_piper_wav(spoken, "ta_IN-google-medium", pitch=0, rate=rate)
        if wav_ta:
            mark_tts_active(max(2.0, len(wav_ta) / 44100.0))
            return wav_ta

    resolved_engine = infer_engine_for_voice(voice_name, requested_engine=engine)

    if resolved_engine == "kokoro":
        wav_k = _synthesize_kokoro_wav(spoken, voice_name=voice_name, pitch=pitch, rate=rate)
        if wav_k:
            mark_tts_active(max(2.0, len(wav_k) / 44100.0))
            return wav_k

    if resolved_engine in ("piper", "kokoro"):
        wav_bytes = _synthesize_piper_wav(spoken, voice_name, pitch=pitch, rate=rate)
        if wav_bytes:
            mark_tts_active(max(2.0, len(wav_bytes) / 44100.0))
            return wav_bytes

    wav_sapi = _synthesize_sapi_wav(spoken, voice_name=voice_name, pitch=pitch, rate=rate)
    if wav_sapi:
        mark_tts_active(max(2.0, len(wav_sapi) / 44100.0))
    return wav_sapi


def get_voice_catalog(db: Any | None = None) -> dict[str, Any]:
    """Return full in-app Voice Model Catalog (Kokoro HD, Piper Neural, Whisper STT, SAPI)."""
    VOICE_MODELS_DIR.mkdir(parents=True, exist_ok=True)
    KOKORO_MODELS_DIR.mkdir(parents=True, exist_ok=True)
    s_map = db.get_settings_map() if db is not None else {}
    active_voice = s_map.get("voice_name") or "en_US-kristin-medium"
    active_engine = s_map.get("voice_engine") or "piper"

    kokoro_ready = (KOKORO_MODELS_DIR / "kokoro-v1.0.int8.onnx").exists() and (KOKORO_MODELS_DIR / "voices-v1.0.bin").exists()
    piper_items: list[dict[str, Any]] = []
    seen_ids: set[str] = set()
    for item in PIPER_DOWNLOAD_CATALOG:
        pid = item["id"]
        seen_ids.add(pid)
        onnx_p = VOICE_MODELS_DIR / f"{pid}.onnx"
        json_p = VOICE_MODELS_DIR / f"{pid}.onnx.json"
        installed = onnx_p.exists() and onnx_p.stat().st_size > 10000 and json_p.exists()
        actual_mb = round(onnx_p.stat().st_size / (1024**2), 1) if installed else item["size_mb"]
        piper_items.append(
            {
                "id": pid,
                "label": item["label"],
                "engine": "piper",
                "language": item["language"],
                "gender": item["gender"],
                "size_mb": actual_mb,
                "installed": installed,
                "downloadable": bool(item.get("repo_path")),
                "active": active_voice == pid,
            }
        )
    # Include any extra custom local .onnx files dropped into models/voice/
    for extra in list_piper_models():
        if extra["name"] not in seen_ids:
            p = Path(extra["path"])
            piper_items.append(
                {
                    "id": extra["name"],
                    "label": extra["name"],
                    "engine": "piper",
                    "language": "ta-IN" if extra["name"].startswith("ta_") else "en-US",
                    "gender": extra["gender"],
                    "size_mb": round(p.stat().st_size / (1024**2), 1),
                    "installed": True,
                    "downloadable": False,
                    "active": active_voice == extra["name"],
                }
            )

    kokoro_items = [
        {
            "id": k_name,
            "label": f"Kokoro {k_name}",
            "engine": "kokoro",
            "language": k_lang,
            "gender": k_gender,
            "size_mb": 115.0,
            "installed": kokoro_ready,
            "downloadable": False,
            "active": active_engine == "kokoro" and active_voice == k_name,
        }
        for k_name, k_gender, k_lang in KOKORO_CATALOG
    ]

    stt_items: list[dict[str, Any]] = []
    for stt_id, stt_desc in (("tiny.en", "Fast English Whisper (~75 MB)"), ("base.en", "Accurate English Whisper (~145 MB)"), ("base", "Multilingual EN/TA Whisper (~145 MB)")):
        stt_items.append(
            {
                "id": stt_id,
                "label": stt_desc,
                "engine": "faster-whisper",
                "installed": any(stt_id in k for k in _whisper_models) or True,
            }
        )

    return {
        "ok": True,
        "active_engine": active_engine,
        "active_voice": active_voice,
        "kokoro_ready": kokoro_ready,
        "piper_installed_count": sum(1 for p in piper_items if p["installed"]),
        "piper_total_count": len(piper_items),
        "kokoro_count": len(kokoro_items) if kokoro_ready else 0,
        "piper_models": piper_items,
        "kokoro_models": kokoro_items,
        "stt_models": stt_items,
        "presets": VOICE_PRESETS,
    }


def install_voice_model(model_id: str) -> dict[str, Any]:
    """Download and verify a curated Piper neural voice pack into models/voice/ inside the app."""
    import json
    from app.net import get_client

    target = next((m for m in PIPER_DOWNLOAD_CATALOG if m["id"] == model_id), None)
    if target is None:
        raise ValueError(f"Unknown Piper voice id: {model_id}")
    VOICE_MODELS_DIR.mkdir(parents=True, exist_ok=True)
    onnx_dst = VOICE_MODELS_DIR / f"{model_id}.onnx"
    json_dst = VOICE_MODELS_DIR / f"{model_id}.onnx.json"
    if onnx_dst.exists() and onnx_dst.stat().st_size > 10000 and json_dst.exists():
        return {"ok": True, "id": model_id, "status": "already_installed", "size_mb": round(onnx_dst.stat().st_size / (1024**2), 1)}

    rel = str(target.get("repo_path") or "").strip()
    if not rel:
        raise ValueError(f"Model '{model_id}' is local-only without an external download URL.")

    client = get_client()
    for ext, dst in ((".onnx", onnx_dst), (".onnx.json", json_dst)):
        url = f"https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0/{rel}{ext}"
        resp = client.get(url, follow_redirects=True, timeout=120.0)
        resp.raise_for_status()
        if ext == ".onnx.json":
            json.loads(resp.content.decode("utf-8"))
        elif len(resp.content) < 50000:
            raise RuntimeError(f"Downloaded {dst.name} appears truncated ({len(resp.content)} bytes).")
        tmp = dst.with_suffix(dst.suffix + ".part")
        tmp.write_bytes(resp.content)
        tmp.replace(dst)

    return {"ok": True, "id": model_id, "status": "installed", "size_mb": round(onnx_dst.stat().st_size / (1024**2), 1)}


def _wav_rms_and_rate(wav_bytes: bytes) -> tuple[float, int, float]:
    import numpy as np

    with wave.open(io.BytesIO(wav_bytes), "rb") as w:
        sr = w.getframerate()
        nframes = w.getnframes()
        raw = w.readframes(nframes)
    arr = np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0
    rms = float(np.sqrt(np.mean(arr * arr))) if arr.size else 0.0
    dur = round(nframes / max(1, sr), 2)
    return round(rms, 4), int(sr), dur


def test_all_voice_models(include_all_kokoro: bool = True, verify_stt_roundtrip: bool = True) -> dict[str, Any]:
    """Synthesize and validate EVERY installed Kokoro, Piper, Tamil, and SAPI voice model + STT roundtrip."""
    import time

    results: list[dict[str, Any]] = []
    # 1. Test all installed Piper neural models
    for pm in list_piper_models():
        name = pm["name"]
        sample_txt = "வணக்கம் பாஸ்" if name.startswith("ta_") else "SARA neural voice online, Boss."
        t0 = time.monotonic()
        try:
            wav = synthesize_character_speech(sample_txt, voice_name=name, pitch=2 if not name.startswith("ta_") else 0, rate=1, engine="piper")
            rms, sr, dur = _wav_rms_and_rate(wav)
            ok = len(wav) > 2000 and rms > 0.01
            results.append({"engine": "piper", "voice_name": name, "passed": ok, "latency_ms": int((time.monotonic() - t0) * 1000), "wav_kb": round(len(wav) / 1024.0, 1), "rms": rms, "sample_rate": sr, "duration_s": dur})
        except Exception as exc:
            results.append({"engine": "piper", "voice_name": name, "passed": False, "latency_ms": int((time.monotonic() - t0) * 1000), "detail": str(exc)})

    # 2. Test Kokoro HD neural voices
    if (KOKORO_MODELS_DIR / "kokoro-v1.0.int8.onnx").exists() and (KOKORO_MODELS_DIR / "voices-v1.0.bin").exists():
        k_targets = KOKORO_CATALOG if include_all_kokoro else KOKORO_CATALOG[:8]
        for k_name, _, k_lang in k_targets:
            t0 = time.monotonic()
            sample_txt = "नमस्ते बॉस" if k_lang == "hi-IN" else "Kokoro high definition voice ready, Boss."
            try:
                wav = synthesize_character_speech(sample_txt, voice_name=k_name, pitch=1, rate=1, engine="kokoro")
                rms, sr, dur = _wav_rms_and_rate(wav)
                ok = len(wav) > 2000 and rms > 0.01
                results.append({"engine": "kokoro", "voice_name": k_name, "passed": ok, "latency_ms": int((time.monotonic() - t0) * 1000), "wav_kb": round(len(wav) / 1024.0, 1), "rms": rms, "sample_rate": sr, "duration_s": dur})
            except Exception as exc:
                results.append({"engine": "kokoro", "voice_name": k_name, "passed": False, "latency_ms": int((time.monotonic() - t0) * 1000), "detail": str(exc)})

    # 3. Test 1 Windows SAPI desktop fallback voice
    sapi_list = [v for v in list_available_voices() if v["engine"] == "sapi"]
    if sapi_list:
        s_name = sapi_list[0]["name"]
        t0 = time.monotonic()
        try:
            wav = _synthesize_sapi_wav("SARA SAPI fallback check.", voice_name=s_name, pitch=0, rate=1)
            rms, sr, dur = _wav_rms_and_rate(wav)
            results.append({"engine": "sapi", "voice_name": s_name, "passed": len(wav) > 1500, "latency_ms": int((time.monotonic() - t0) * 1000), "wav_kb": round(len(wav) / 1024.0, 1), "rms": rms, "sample_rate": sr, "duration_s": dur})
        except Exception as exc:
            results.append({"engine": "sapi", "voice_name": s_name, "passed": False, "latency_ms": int((time.monotonic() - t0) * 1000), "detail": str(exc)})

    # 4. End-to-End TTS -> Faster-Whisper STT Roundtrip Verification
    stt_check: dict[str, Any] = {"tested": False}
    if verify_stt_roundtrip and list_piper_models():
        t0 = time.monotonic()
        try:
            probe_wav = synthesize_character_speech("Hey SARA, open notepad", voice_name="en_US-kristin-medium", pitch=0, rate=0, engine="piper")
            meta = transcribe_audio_with_meta(probe_wav, suffix=".wav", language="en")
            txt = (meta.get("text") or "").lower()
            stt_ok = ("sara" in txt) or ("notepad" in txt)
            stt_check = {
                "tested": True,
                "passed": stt_ok,
                "transcript": meta.get("text", ""),
                "language": meta.get("language", "en"),
                "latency_ms": int((time.monotonic() - t0) * 1000),
            }
        except Exception as exc:
            stt_check = {"tested": True, "passed": False, "detail": str(exc)}

    passed = sum(1 for r in results if r.get("passed"))
    total = len(results)
    return {
        "ok": passed == total and (not stt_check["tested"] or stt_check.get("passed", False)),
        "total_voices": total,
        "passed_voices": passed,
        "failed_voices": total - passed,
        "pass_rate": round((passed / total) * 100.0, 1) if total else 0.0,
        "stt_roundtrip": stt_check,
        "results": results,
    }


def train_voice_suite(db: Any) -> dict[str, Any]:
    """Train & calibrate SARA's voice command intent recognizer, Ollama voice persona, and TTS/STT pipeline."""
    from app.services.voice_command_trainer import ensure_default_voice_commands, get_voice_analytics, train_voice_command

    ensure_default_voice_commands(db)
    # Seed voice-model switching & multilingual fast intents cleanly
    extra_phrases = [
        ("switch voice to kokoro", "Voice switched to Kokoro H D neural core, Boss.", "voice:preset:kokoro_hd"),
        ("switch voice to bold", "Bold high-pitch neural voice activated, Boss.", "voice:preset:bold_high"),
        ("test all voice models", "Running diagnostics across all installed voice models now, Boss.", "voice:test_all"),
        ("vanakkam sara", "வணக்கம் பாஸ்! சாரா உங்கள் கட்டளைக்கு தயாராக உள்ளேன்.", ""),
    ]
    for phr, rep, act in extra_phrases:
        train_voice_command(db, phr, rep, ui_action=act, intent="voice_trained_pack")

    # Regenerate ChatML training JSONL so sara-voice dataset stays fresh
    dataset_count = 0
    try:
        from training.prepare_sara_dataset import DEFAULT_OUT, OUT_DIR, build_dataset
        dataset_count = build_dataset(OUT_DIR / "sara_train.jsonl", with_hf=False)
    except Exception:
        try:
            from training.prepare_sara_dataset import OUT_DIR, build_dataset
            dataset_count = build_dataset(OUT_DIR / "sara_train.jsonl", with_hf=False)
        except Exception:
            pass

    test_summary = test_all_voice_models(include_all_kokoro=False, verify_stt_roundtrip=True)
    db.log_activity(
        "voice.train_suite",
        f"Voice suite trained: {test_summary['passed_voices']}/{test_summary['total_voices']} voices passed · {dataset_count} ChatML turns",
    )
    return {
        "ok": test_summary["ok"],
        "trained_dataset_turns": dataset_count,
        "voice_analytics": get_voice_analytics(db),
        "voice_verification": test_summary,
    }
