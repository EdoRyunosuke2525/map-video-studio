"""Factory for instantiating configured TTS backends."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from tts.backends.aivisspeech_backend import (
    DEFAULT_MODEL_UUID,
    DEFAULT_SPEAKER_ID,
    DEFAULT_SPEAKER_NAME,
    DEFAULT_STYLE_NAME,
    AivisSpeechBackend,
)
from tts.backends.edge_tts_backend import EdgeTtsBackend
from tts.backends.gemini_tts_backend import GeminiTtsBackend
from tts.backends.sapi_backend import WindowsSapiBackend
from tts.backends.tone_stub_backend import ToneStubBackend
from tts.backends.voicevox_backend import VoicevoxBackend
from tts.base import TTSBackend, TTSBackendError


def list_available_backends() -> list[str]:
    return ["aivisspeech", "gemini_tts", "edge_tts", "voicevox", "sapi", "tone_stub"]


def create_tts_backend(
    tts_config: dict[str, Any],
    backend_override: str | None = None,
    ffmpeg_executable: str | None = None,
    ffprobe_executable: str | None = None,
    aivisspeech_executable: str | None = None,
) -> TTSBackend:
    """Instantiate a TTSBackend from config['tts'] and optional CLI override."""
    backend_name = (backend_override or tts_config.get("backend") or "aivisspeech").strip().lower()
    cache_dir = Path(tts_config.get("cache_dir", "runs/.tts_cache"))

    if backend_name == "aivisspeech":
        params = tts_config.get("aivisspeech", {})
        return AivisSpeechBackend(
            base_url=params.get("base_url", "http://127.0.0.1:10101"),
            speaker_id=int(params.get("speaker_id", DEFAULT_SPEAKER_ID)),
            model_uuid=str(params.get("model_uuid", DEFAULT_MODEL_UUID)),
            speaker_name=str(params.get("speaker_name", DEFAULT_SPEAKER_NAME)),
            style_name=str(params.get("style_name", DEFAULT_STYLE_NAME)),
            speed_scale=float(params.get("speed_scale", 0.96)),
            pitch_scale=float(params.get("pitch_scale", 0.0)),
            intonation_scale=float(params.get("intonation_scale", 1.0)),
            tempo_dynamics_scale=float(params.get("tempo_dynamics_scale", 1.0)),
            volume_scale=float(params.get("volume_scale", 1.0)),
            pre_phoneme_length=float(params.get("pre_phoneme_length", 0.06)),
            post_phoneme_length=float(params.get("post_phoneme_length", 0.06)),
            enable_sentence_pauses=bool(params.get("enable_sentence_pauses", True)),
            sentence_pause_ms=int(params.get("sentence_pause_ms", 340)),
            question_pause_ms=int(params.get("question_pause_ms", 520)),
            timeout_sec=int(params.get("timeout_sec", 120)),
            startup_timeout_sec=int(params.get("startup_timeout_sec", 180)),
            auto_start=bool(params.get("auto_start", True)),
            auto_install_model=bool(params.get("auto_install_model", True)),
            engine_executable=aivisspeech_executable or (params.get("engine_executable") or None),
            engine_log_path=cache_dir / "aivisspeech_engine.log",
            cache_dir=cache_dir,
            enable_cache=bool(params.get("enable_cache", True)),
            pronunciation_strategy=str(params.get("pronunciation_strategy", "substitute")),
            user_dict_accent_type=int(params.get("user_dict_accent_type", 0)),
            user_dict_priority=int(params.get("user_dict_priority", 7)),
            pause_length_scale=float(params.get("pause_length_scale", 1.0)),
            keep_engine_running=bool(params.get("keep_engine_running", True)),
            engine_retries=int(params.get("engine_retries", 2)),
            finish=dict(tts_config.get("finish") or {}) or None,
            prosody=dict(tts_config.get("prosody") or {}) or None,
        )
    if backend_name == "gemini_tts":
        params = tts_config.get("gemini_tts", {})
        return GeminiTtsBackend(
            api_key_env=params.get("api_key_env", "GEMINI_API_KEY"),
            fallback_api_key_env=params.get("fallback_api_key_env", "GOOGLE_API_KEY"),
            models=params.get("models"),
            voice=params.get("voice", "Charon"),
            style_prompt=params.get(
                "style_prompt",
                "落ち着いた知的な日本の地理・歴史ドキュメンタリーのナレーターとして、自然な抑揚と聞き取りやすい間合いで、丁寧かつ明瞭に語ってください。",
            ),
            min_request_interval_sec=float(params.get("min_request_interval_sec", 21.0)),
            max_rpd_per_model=int(params.get("max_rpd_per_model", 12)),
            timeout_sec=int(params.get("timeout_sec", 90)),
            cache_dir=cache_dir,
            enable_cache=bool(params.get("enable_cache", True)),
        )
    if backend_name == "edge_tts":
        params = tts_config.get("edge_tts", {})
        return EdgeTtsBackend(
            voice=params.get("voice", "ja-JP-KeitaNeural"),
            rate=params.get("rate", "-4%"),
            pitch=params.get("pitch", "-3Hz"),
            enable_sentence_pauses=bool(params.get("enable_sentence_pauses", True)),
            sentence_pause_ms=int(params.get("sentence_pause_ms", 340)),
            question_pause_ms=int(params.get("question_pause_ms", 520)),
            question_rate=params.get("question_rate", "-7%"),
            question_pitch=params.get("question_pitch", "+0Hz"),
            concluding_rate=params.get("concluding_rate", "-8%"),
            concluding_pitch=params.get("concluding_pitch", "-4Hz"),
            ffmpeg_executable=ffmpeg_executable,
            ffprobe_executable=ffprobe_executable,
        )
    if backend_name == "voicevox":
        params = tts_config.get("voicevox", {})
        return VoicevoxBackend(
            base_url=params.get("base_url", "http://127.0.0.1:50021"),
            speaker_id=int(params.get("speaker_id", 13)),
            speed_scale=float(params.get("speed_scale", 0.96)),
            pitch_scale=float(params.get("pitch_scale", -0.02)),
            intonation_scale=float(params.get("intonation_scale", 1.08)),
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
