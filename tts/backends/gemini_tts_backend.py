"""Gemini TTS backend (Charon etc.) with free-tier RPD/RPM tracking and disk caching."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import time
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

from tts.base import TTSAuthError, TTSBackend, TTSBackendError, TTSQuotaExceededError, TTSResult

PT_TIMEZONE = timezone(timedelta(hours=-8))
DEFAULT_MODELS = ["gemini-2.5-flash-preview-tts", "gemini-2.5-pro-preview-tts"]


def _current_pt_date() -> str:
    return datetime.now(PT_TIMEZONE).strftime("%Y-%m-%d")


def _parse_sample_rate(mime_type: str, default_rate: int = 24000) -> int:
    match = re.search(r"rate=(\d+)", mime_type or "")
    if match:
        try:
            rate = int(match.group(1))
            if rate > 0:
                return rate
        except ValueError:
            pass
    return default_rate


def write_pcm_wav(output_path: Path, pcm_bytes: bytes, sample_rate: int = 24000) -> None:
    """Write 16-bit mono PCM audio data to a standard WAV file."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output_path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm_bytes)


class GeminiTtsBackend(TTSBackend):
    """Synthesize natural documentary narration via Gemini TTS (free-tier aware)."""

    name = "gemini_tts"
    file_extension = ".wav"

    def __init__(
        self,
        api_key_env: str = "GEMINI_API_KEY",
        fallback_api_key_env: str = "GOOGLE_API_KEY",
        models: list[str] | None = None,
        voice: str = "Charon",
        style_prompt: str = (
            "落ち着いた知的な日本の地理・歴史ドキュメンタリーのナレーターとして、"
            "自然な抑揚と聞き取りやすい間合いで、丁寧かつ明瞭に語ってください。"
        ),
        min_request_interval_sec: float = 21.0,
        max_rpd_per_model: int = 12,
        timeout_sec: int = 90,
        cache_dir: Path | str = Path("runs/.tts_cache"),
        enable_cache: bool = True,
        endpoint_base: str = "https://generativelanguage.googleapis.com/v1beta/models",
    ) -> None:
        self.api_key_env = api_key_env
        self.fallback_api_key_env = fallback_api_key_env
        self.models = list(models) if models else list(DEFAULT_MODELS)
        self.voice = voice
        self.style_prompt = style_prompt
        self.min_request_interval_sec = float(min_request_interval_sec)
        self.max_rpd_per_model = int(max_rpd_per_model)
        self.timeout_sec = int(timeout_sec)
        self.cache_root = Path(cache_dir)
        self.audio_cache_dir = self.cache_root / "gemini_tts"
        self.quota_state_path = self.cache_root / "gemini_quota_state.json"
        self.enable_cache = bool(enable_cache)
        self.endpoint_base = endpoint_base.rstrip("/")
        self._last_request_monotonic: float = 0.0
        self._exhausted_models_session: set[str] = set()

    def _resolve_api_key(self) -> str:
        key = os.environ.get(self.api_key_env, "").strip()
        if not key and self.fallback_api_key_env:
            key = os.environ.get(self.fallback_api_key_env, "").strip()
        if not key:
            raise TTSAuthError(
                f"Gemini TTS API key is not set in env '{self.api_key_env}' or '{self.fallback_api_key_env}'."
            )
        return key

    def _cache_key(self, text: str) -> str:
        payload = json.dumps(
            {
                "models": self.models,
                "voice": self.voice,
                "style_prompt": self.style_prompt,
                "text": text,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]

    def _load_quota_state(self) -> dict[str, Any]:
        today = _current_pt_date()
        if self.quota_state_path.exists():
            try:
                data = json.loads(self.quota_state_path.read_text(encoding="utf-8"))
                if data.get("pt_date") == today and isinstance(data.get("counts"), dict):
                    return data
            except (json.JSONDecodeError, OSError):
                pass
        return {"pt_date": today, "counts": {}}

    def _save_quota_state(self, state: dict[str, Any]) -> None:
        self.quota_state_path.parent.mkdir(parents=True, exist_ok=True)
        self.quota_state_path.write_text(
            json.dumps(state, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def _increment_quota_count(self, model: str) -> int:
        state = self._load_quota_state()
        counts = state.setdefault("counts", {})
        counts[model] = int(counts.get(model, 0)) + 1
        self._save_quota_state(state)
        return counts[model]

    def _pace_request(self) -> None:
        if self.min_request_interval_sec <= 0 or self._last_request_monotonic <= 0:
            return
        elapsed = time.monotonic() - self._last_request_monotonic
        wait = self.min_request_interval_sec - elapsed
        if wait > 0:
            time.sleep(wait)

    def synthesize(self, text: str, output_stem: Path) -> TTSResult:
        output_path = output_stem.with_suffix(self.file_extension)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        cache_file = self.audio_cache_dir / f"{self._cache_key(text)}.wav"
        if self.enable_cache and cache_file.exists() and cache_file.stat().st_size > 44:
            shutil.copy2(cache_file, output_path)
            return TTSResult(
                backend_name=self.name,
                audio_path=output_path,
                voice_id=self.voice,
                extra={"cache_hit": True, "model": "cached"},
            )

        api_key = self._resolve_api_key()
        state = self._load_quota_state()
        counts = state.get("counts", {})

        candidate_models = [
            m
            for m in self.models
            if m not in self._exhausted_models_session
            and int(counts.get(m, 0)) < self.max_rpd_per_model
        ]
        if not candidate_models:
            raise TTSQuotaExceededError(
                f"Gemini TTS free-tier daily quota ({self.max_rpd_per_model} RPD/model) reached for all models: {self.models}"
            )

        prompt_text = (
            f"{self.style_prompt}\n\n"
            f"以下の日本語ナレーション本文のみをそのまま音声化してください（指示文や記号は読まないこと）:\n"
            f"{text}"
        )
        body = {
            "contents": [{"parts": [{"text": prompt_text}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {
                            "voiceName": self.voice,
                        }
                    }
                },
            },
        }

        last_err = ""
        for model in candidate_models:
            self._pace_request()
            url = f"{self.endpoint_base}/{model}:generateContent"
            self._last_request_monotonic = time.monotonic()
            try:
                resp = requests.post(
                    url,
                    params={"key": api_key},
                    json=body,
                    timeout=self.timeout_sec,
                )
            except requests.RequestException as exc:
                last_err = f"Network error calling {model}: {exc}"
                continue

            if resp.status_code in (401, 403):
                raise TTSAuthError(
                    f"Gemini TTS authentication failed (HTTP {resp.status_code}): {resp.text[:200]}"
                )

            if resp.status_code in (429, 503):
                self._exhausted_models_session.add(model)
                self._increment_quota_count(model)
                last_err = f"Model {model} returned HTTP {resp.status_code}: {resp.text[:200]}"
                continue

            if resp.status_code >= 400:
                last_err = f"Model {model} returned HTTP {resp.status_code}: {resp.text[:240]}"
                continue

            try:
                payload = resp.json()
                parts = payload["candidates"][0]["content"]["parts"]
                inline = next(p["inlineData"] for p in parts if "inlineData" in p)
                pcm_bytes = base64.b64decode(inline["data"])
                sample_rate = _parse_sample_rate(inline.get("mimeType", ""), default_rate=24000)
            except (KeyError, IndexError, StopIteration, ValueError, TypeError) as exc:
                last_err = f"Invalid audio payload from {model}: {exc}"
                continue

            if not pcm_bytes:
                last_err = f"Empty PCM audio returned by {model}"
                continue

            write_pcm_wav(output_path, pcm_bytes, sample_rate=sample_rate)
            used_today = self._increment_quota_count(model)
            if self.enable_cache:
                self.audio_cache_dir.mkdir(parents=True, exist_ok=True)
                shutil.copy2(output_path, cache_file)

            return TTSResult(
                backend_name=self.name,
                audio_path=output_path,
                voice_id=self.voice,
                extra={
                    "cache_hit": False,
                    "model": model,
                    "sample_rate": sample_rate,
                    "rpd_used_today": used_today,
                },
            )

        if len(self._exhausted_models_session) >= len(candidate_models):
            raise TTSQuotaExceededError(f"Gemini TTS rate/quota limit reached: {last_err}")
        raise TTSBackendError(f"Gemini TTS failed across models {candidate_models}: {last_err}")
