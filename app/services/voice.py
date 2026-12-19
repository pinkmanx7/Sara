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

_whisper_lock = threading.Lock()
_whisper_models: dict[str, Any] = {}
_wake_suppress_until: float = 0.0
_wake_suppress_lock = threading.Lock()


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

VOICE_PRESETS: dict[str, dict[str, Any]] = {
    "bold_high": {"label": "SARA Bold High-Pitch", "voice_name": "en_US-kristin-medium", "pitch": 5, "rate": 2, "engine": "piper"},
    "alexa_crisp": {"label": "Alexa-Style Crisp", "voice_name": "en_US-kristin-medium", "pitch": 3, "rate": 1, "engine": "piper"},
    "jarvis_calm": {"label": "Hey JARVIS Calm Male", "voice_name": "en_US-hfc_male-medium", "pitch": -3, "rate": -1, "engine": "piper"},
}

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
    """List local Piper neural voices and installed Windows SAPI voices."""
    voices = list_piper_models()
    try:
        import pythoncom
        import win32com.client

        pythoncom.CoInitialize()
        try:
            speaker = win32com.client.Dispatch("SAPI.SpVoice")
            for token in speaker.GetVoices():
                desc = token.GetDescription()
                gender = "Male" if any(k in desc.lower() for k in ("david", "male", "george", "mark")) else "Female"
                voices.append({"name": desc, "engine": "sapi", "gender": gender, "age": "Adult"})
        finally:
            pythoncom.CoUninitialize()
    except Exception:
        pass
    return voices


def _get_whisper_model(multilingual: bool = False) -> Any:
    model_id = "base" if multilingual else "base.en"
    if model_id in _whisper_models:
        return _whisper_models[model_id]
    with _whisper_lock:
        if model_id not in _whisper_models:
            from faster_whisper import WhisperModel

            _whisper_models[model_id] = WhisperModel(model_id, device="cpu", compute_type="int8")
    return _whisper_models[model_id]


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
        whisper_lang = None if lang_arg in ("", "auto", "multi", "multilingual") else lang_arg.split("-")[0]
        segments, info = model.transcribe(
            audio_np,
            beam_size=2,
            vad_filter=True,
            vad_parameters={"min_silence_duration_ms": 400},
            language=whisper_lang,
            initial_prompt="Hey Sara, Sara, open notepad, calculator, local files, workspace, mute volume, open projects, USD, INR, system status",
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


def synthesize_character_speech(
    text: str,
    voice_name: str = "en_US-kristin-medium",
    pitch: int = 5,
    rate: int = 2,
    engine: str = "piper",
) -> bytes:
    """Synthesize a bold, high-pitch, energetic SARA character voice WAV buffer (Piper neural or SAPI)."""
    spoken = clean_speech_text(text)
    if not spoken:
        return b""

    if engine == "piper":
        wav_bytes = _synthesize_piper_wav(spoken, voice_name, pitch=pitch, rate=rate)
        if wav_bytes:
            # Estimate spoken duration from byte length (~44k bytes/sec at 22kHz 16-bit mono)
            mark_tts_active(max(2.0, len(wav_bytes) / 44100.0))
            return wav_bytes

    wav_sapi = _synthesize_sapi_wav(spoken, voice_name=voice_name, pitch=pitch, rate=rate)
    if wav_sapi:
        mark_tts_active(max(2.0, len(wav_sapi) / 44100.0))
    return wav_sapi
