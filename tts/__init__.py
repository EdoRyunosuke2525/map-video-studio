"""TTS package exporting base abstractions, backend factory, and audio duration probe."""

from tts.audio_probe import measure_audio_duration
from tts.base import TTSBackend, TTSBackendError, TTSResult
from tts.factory import create_tts_backend, list_available_backends

__all__ = [
    "TTSBackend",
    "TTSBackendError",
    "TTSResult",
    "create_tts_backend",
    "list_available_backends",
    "measure_audio_duration",
]
