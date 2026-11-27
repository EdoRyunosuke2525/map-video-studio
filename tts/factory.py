"""Factory for instantiating configured TTS backends."""

from __future__ import annotations

from typing import Any

from tts.backends.edge_tts_backend import EdgeTtsBackend
from tts.backends.sapi_backend import WindowsSapiBackend
from tts.backends.tone_stub_backend import ToneStubBackend
from tts.backends.voicevox_backend import VoicevoxBackend
from tts.base import TTSBackend, TTSBackendError


def list_available_backends() -> list[str]:
    return ["edge_tts", "voicevox", "sapi", "tone_stub"]


def create_tts_backend(tts_config: dict[str, Any], backend_override: str | None = None) -> TTSBackend:
    """Instantiate a TTSBackend from config['tts'] and optional CLI override."""
    backend_name = (backend_override or tts_config.get("backend") or "edge_tts").strip().lower()

    if backend_name == "edge_tts":
        params = tts_config.get("edge_tts", {})
        return EdgeTtsBackend(
            voice=params.get("voice", "ja-JP-KeitaNeural"),
            rate=params.get("rate", "+0%"),
            pitch=params.get("pitch", "+0Hz"),
        )
    if backend_name == "voicevox":
        params = tts_config.get("voicevox", {})
        return VoicevoxBackend(
            base_url=params.get("base_url", "http://127.0.0.1:50021"),
            speaker_id=int(params.get("speaker_id", 13)),
            speed_scale=float(params.get("speed_scale", 1.0)),
        )
    if backend_name == "sapi":
        params = tts_config.get("sapi", {})
        return WindowsSapiBackend(
            voice_name=params.get("voice_name", ""),
            rate=int(params.get("rate", 0)),
        )
    if backend_name == "tone_stub":
        params = tts_config.get("tone_stub", {})
        return ToneStubBackend(
            chars_per_sec=float(params.get("chars_per_sec", 7.5)),
            sample_rate=int(params.get("sample_rate", 24000)),
        )

    raise TTSBackendError(
        f"Unknown TTS backend '{backend_name}'. Supported: {', '.join(list_available_backends())}"
    )
