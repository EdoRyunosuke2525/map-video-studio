"""Free local AivisSpeech Engine HTTP API TTS backend (VOICEVOX-compatible + AIVM management)."""

from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import subprocess
import time
import unicodedata
import wave
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests

from tts.base import TTSBackend, TTSBackendError, TTSResult, TTSUnavailableError
from tts.audio_post import finish_segments
from tts.pronunciation import hiragana_to_katakana
from tts.text_utils import plan_sentence_pauses, split_japanese_sentences

DEFAULT_MODEL_UUID = "47e53151-a378-46f3-abee-ce13aa07feb1"
DEFAULT_SPEAKER_ID = 1310138977
DEFAULT_SPEAKER_NAME = "阿井田 茂"
DEFAULT_STYLE_NAME = "Calm"


def _aivishub_download_url(model_uuid: str) -> str:
    return f"https://api.aivis-project.com/v1/aivm-models/{model_uuid}/download?model_type=AIVMX"


def _is_local_host(host: str | None) -> bool:
    return (host or "").strip().lower() in {"", "127.0.0.1", "localhost", "::1"}


def _read_wav_pcm(wav_bytes: bytes) -> tuple[tuple[int, int, int], bytes, float]:
    """Return ((nchannels, sampwidth, framerate), pcm_frames, duration_sec) from WAV bytes."""
    try:
        with wave.open(io.BytesIO(wav_bytes), "rb") as wf:
            params = (wf.getnchannels(), wf.getsampwidth(), wf.getframerate())
            nframes = wf.getnframes()
            frames = wf.readframes(nframes)
    except wave.Error as exc:
        raise TTSBackendError(f"AivisSpeech returned invalid WAV audio: {exc}") from exc

    framerate = params[2]
    if framerate <= 0:
        raise TTSBackendError("AivisSpeech returned WAV with invalid sample rate.")
    return params, frames, nframes / float(framerate)


def _concat_wav_segments(
    segments: list[tuple[str, bytes, int, str]],
    output_path: Path,
    finish: dict[str, Any] | None = None,
) -> tuple[float, list[dict[str, Any]]]:
    """Concatenate sentence WAV payloads with exact silence pauses and return (total_sec, segment_timings).

    With ``finish`` (tts/audio_post.py) every segment gets click-free edges and the whole scene
    one shared gain + soft limiter, so levels are even and nothing clips.
    """
    if not segments:
        raise TTSBackendError("No audio segments to concatenate.")

    decoded = [_read_wav_pcm(wav) for _t, wav, _p, _k in segments]
    base_params: tuple[int, int, int] = decoded[0][0]
    for params, _f, _d in decoded:
        if params != base_params:
            raise TTSBackendError(
                f"Inconsistent WAV parameters across segments: expected {base_params}, got {params}"
            )
    frames_list = [f for _p, f, _d in decoded]
    if finish and finish.get("enabled", True) and base_params[0] == 1 and base_params[1] == 2:
        frames_list, _info = finish_segments(frames_list, base_params[2], finish)
    bytes_per_sec = float(base_params[0] * base_params[1] * base_params[2])
    pcm_chunks: list[bytes] = []
    segment_timings: list[dict[str, Any]] = []
    cursor_sec = 0.0

    for idx, ((sentence_text, _wav, pause_ms, kind), frames) in enumerate(zip(segments, frames_list)):
        dur_sec = len(frames) / bytes_per_sec
        pcm_chunks.append(frames)
        segment_timings.append(
            {
                "text": sentence_text,
                "start_sec": round(cursor_sec, 3),
                "end_sec": round(cursor_sec + dur_sec, 3),
                "kind": kind,
                "pause_ms": pause_ms if idx < len(segments) - 1 else 0,
            }
        )
        cursor_sec += dur_sec

        if idx < len(segments) - 1 and pause_ms > 0:
            nchannels, sampwidth, framerate = base_params
            silence_frames = int(round(framerate * (pause_ms / 1000.0)))
            if silence_frames > 0:
                pcm_chunks.append(b"\x00" * (silence_frames * nchannels * sampwidth))
                cursor_sec += silence_frames / float(framerate)

    assert base_params is not None
    nchannels, sampwidth, framerate = base_params
    output_path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output_path), "wb") as wf:
        wf.setnchannels(nchannels)
        wf.setsampwidth(sampwidth)
        wf.setframerate(framerate)
        wf.writeframes(b"".join(pcm_chunks))

    return round(cursor_sec, 3), segment_timings


class AivisSpeechBackend(TTSBackend):
    """Synthesize natural Japanese documentary narration via a locally running AivisSpeech Engine."""

    name = "aivisspeech"
    file_extension = ".wav"

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:10101",
        speaker_id: int = DEFAULT_SPEAKER_ID,
        model_uuid: str = DEFAULT_MODEL_UUID,
        speaker_name: str = DEFAULT_SPEAKER_NAME,
        style_name: str = DEFAULT_STYLE_NAME,
        speed_scale: float = 0.96,
        pitch_scale: float = 0.0,
        intonation_scale: float = 1.0,
        tempo_dynamics_scale: float = 1.0,
        volume_scale: float = 1.0,
        pre_phoneme_length: float = 0.06,
        post_phoneme_length: float = 0.06,
        pause_length_scale: float = 1.0,
        enable_sentence_pauses: bool = True,
        sentence_pause_ms: int = 340,
        question_pause_ms: int = 520,
        timeout_sec: int = 120,
        startup_timeout_sec: int = 180,
        auto_start: bool = False,
        auto_install_model: bool = False,
        engine_executable: str | None = None,
        engine_log_path: Path | str | None = None,
        cache_dir: Path | str | None = None,
        enable_cache: bool = False,
        pronunciation_strategy: str = "substitute",
        user_dict_accent_type: int = 0,
        user_dict_priority: int = 7,
        keep_engine_running: bool = True,
        engine_retries: int = 2,
        finish: dict[str, Any] | None = None,
        prosody: dict[str, Any] | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        strategy = (pronunciation_strategy or "substitute").strip().lower()
        self.pronunciation_strategy = strategy if strategy in {"substitute", "user_dict", "both"} else "substitute"
        self.user_dict_accent_type = max(0, int(user_dict_accent_type))
        self.user_dict_priority = min(10, max(0, int(user_dict_priority)))
        self.speaker_id = int(speaker_id)
        self.model_uuid = (model_uuid or "").strip()
        self.speaker_name = (speaker_name or "").strip()
        self.style_name = (style_name or "").strip()
        self.speed_scale = float(speed_scale)
        self.pitch_scale = float(pitch_scale)
        self.intonation_scale = float(intonation_scale)
        self.tempo_dynamics_scale = float(tempo_dynamics_scale)
        self.volume_scale = float(volume_scale)
        self.pre_phoneme_length = max(0.0, float(pre_phoneme_length))
        self.post_phoneme_length = max(0.0, float(post_phoneme_length))
        self.pause_length_scale = max(0.3, float(pause_length_scale))
        # A shared local engine may serve parallel runs: never kill it on close() by default
        # (killing it mid-run was the cause of mixed narrator voices inside one video).
        self.keep_engine_running = bool(keep_engine_running)
        self.engine_retries = max(0, int(engine_retries))
        self.finish = dict(finish) if finish else None
        # Pause / pacing rules (tts.prosody) + per-call hints set by NarrationSynthesizer.
        self.prosody_rules: dict[str, Any] = dict(prosody or {})
        self.prosody: dict[str, Any] | None = None
        self.enable_sentence_pauses = bool(enable_sentence_pauses)
        self.sentence_pause_ms = int(sentence_pause_ms)
        self.question_pause_ms = int(question_pause_ms)
        self.timeout_sec = int(timeout_sec)
        self.startup_timeout_sec = int(startup_timeout_sec)
        self.auto_start = bool(auto_start)
        self.auto_install_model = bool(auto_install_model)
        self.engine_executable = engine_executable
        self.engine_log_path = Path(engine_log_path) if engine_log_path else None
        self.cache_root = Path(cache_dir) if cache_dir else None
        self.audio_cache_dir = (self.cache_root / "aivisspeech") if self.cache_root else None
        self.enable_cache = bool(enable_cache) and (self.audio_cache_dir is not None)

        self._ready_verified = False
        self._resolved_speaker_id: int | None = None
        self._resolved_voice_label: str = ""
        self._managed_process: subprocess.Popen[bytes] | None = None
        self._engine_log_handle: Any = None

    @property
    def keeps_kanji_for_registered(self) -> bool:
        """With `user_dict`, registered words stay in kanji so BERT prosody keeps full context."""
        return self.pronunciation_strategy == "user_dict"

    def register_pronunciations(self, entries: list[Any]) -> set[str]:
        """Register readings in the AivisSpeech Engine user dictionary (VOICEVOX-compatible API).

        Returns the surfaces whose reading is guaranteed by the engine dictionary. Only active
        for `pronunciation_strategy` `user_dict` / `both`; `substitute` performs no engine calls.
        Registration failures are swallowed so callers fall back to text substitution.
        """
        if self.pronunciation_strategy == "substitute" or not entries:
            return set()
        try:
            self._ensure_ready()
            resp = requests.get(f"{self.base_url}/user_dict", timeout=10, **self._proxy_kwargs())
            resp.raise_for_status()
            payload = resp.json()
            existing = payload if isinstance(payload, dict) else {}
        except (requests.RequestException, ValueError, TTSBackendError):
            return set()

        def _norm(text: str) -> str:
            # Engine stores surfaces as full-width; compare on NFKC-normalised text.
            return unicodedata.normalize("NFKC", text or "")

        existing_by_surface = {
            _norm(str(w.get("surface") or "")): str(w.get("pronunciation") or "")
            for w in existing.values()
            if isinstance(w, dict)
        }
        registered: set[str] = set()
        for entry in entries:
            surface = str(getattr(entry, "surface", "") or "")
            reading = str(getattr(entry, "reading", "") or "")
            if not surface or not reading:
                continue
            # Guarded entries depend on context; the engine dictionary cannot express that.
            if any(
                getattr(entry, attr, None)
                for attr in ("not_before", "not_after", "no_kanji_before", "no_kanji_after")
            ):
                continue
            pron = hiragana_to_katakana(reading).replace("・", "")
            if existing_by_surface.get(_norm(surface)) == pron:
                registered.add(surface)
                continue
            try:
                add = requests.post(
                    f"{self.base_url}/user_dict_word",
                    params={
                        "surface": surface,
                        "pronunciation": pron,
                        "accent_type": self.user_dict_accent_type,
                        "word_type": "PROPER_NOUN",
                        "priority": self.user_dict_priority,
                    },
                    timeout=10,
                    **self._proxy_kwargs(),
                )
                if add.status_code < 300:
                    registered.add(surface)
            except requests.RequestException:
                continue
        return registered

    def _cache_key(self, text: str) -> str:
        payload = json.dumps(
            {
                "speaker_id": self.speaker_id,
                "model_uuid": self.model_uuid,
                "speaker_name": self.speaker_name,
                "style_name": self.style_name,
                "speed_scale": self.speed_scale,
                "pitch_scale": self.pitch_scale,
                "intonation_scale": self.intonation_scale,
                "tempo_dynamics_scale": self.tempo_dynamics_scale,
                "volume_scale": self.volume_scale,
                "pre_phoneme_length": self.pre_phoneme_length,
                "post_phoneme_length": self.post_phoneme_length,
                "enable_sentence_pauses": self.enable_sentence_pauses,
                "sentence_pause_ms": self.sentence_pause_ms,
                "question_pause_ms": self.question_pause_ms,
                "pause_length_scale": self.pause_length_scale,
                "finish": self.finish,
                "prosody_rules": self.prosody_rules,
                "prosody": self.prosody,
                "text": text,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:24]

    def _resolve_speaker_from_list(self, speakers: list[dict[str, Any]]) -> tuple[int | None, str]:
        """Resolve an installed style_id and human-readable label from GET /speakers."""
        if self.speaker_id > 0:
            for sp in speakers:
                sp_name = str(sp.get("name") or "")
                for st in sp.get("styles") or []:
                    if int(st.get("id", -1)) == self.speaker_id:
                        st_name = str(st.get("name") or "")
                        label = f"{sp_name}({st_name})" if st_name else sp_name
                        return self.speaker_id, label

        if self.speaker_name:
            for sp in speakers:
                sp_name = str(sp.get("name") or "").strip()
                if sp_name == self.speaker_name:
                    styles = sp.get("styles") or []
                    if self.style_name:
                        for st in styles:
                            if str(st.get("name") or "").strip().lower() == self.style_name.lower():
                                return int(st["id"]), f"{sp_name}({st['name']})"
                    if styles:
                        st0 = styles[0]
                        return int(st0["id"]), f"{sp_name}({st0.get('name', '')})"

        return None, ""

    def _proxy_kwargs(self) -> dict[str, Any]:
        """Bypass HTTP(S)_PROXY env vars when talking to a local AivisSpeech engine."""
        if _is_local_host(urlparse(self.base_url).hostname):
            return {"proxies": {"http": "", "https": ""}}
        return {}

    def _fetch_speakers(self, timeout: float = 3.0) -> list[dict[str, Any]]:
        resp = requests.get(f"{self.base_url}/speakers", timeout=timeout, **self._proxy_kwargs())
        resp.raise_for_status()
        data = resp.json()
        if not isinstance(data, list):
            raise TTSBackendError(f"Unexpected /speakers payload from AivisSpeech: {type(data)}")
        return data

    def _start_local_engine(self) -> list[dict[str, Any]]:
        """Launch local AivisSpeech Engine executable and wait until /speakers responds."""
        parsed = urlparse(self.base_url)
        if not _is_local_host(parsed.hostname):
            raise TTSUnavailableError(
                f"AivisSpeech Engine at {self.base_url} is unreachable and auto_start only supports localhost."
            )
        if not self.engine_executable or not Path(self.engine_executable).is_file():
            raise TTSUnavailableError(
                f"AivisSpeech Engine is not running at {self.base_url} and no local executable was found."
            )

        host = parsed.hostname or "127.0.0.1"
        port = parsed.port or 10101
        log_path = self.engine_log_path or (
            (self.cache_root / "aivisspeech_engine.log")
            if self.cache_root
            else Path("runs/.tts_cache/aivisspeech_engine.log")
        )
        log_path.parent.mkdir(parents=True, exist_ok=True)
        # Never attach an unread stdout PIPE on Windows; write logs directly to disk to prevent deadlocks.
        self._engine_log_handle = open(log_path, "a", encoding="utf-8", errors="replace")

        popen_kwargs: dict[str, Any] = {
            "stdout": self._engine_log_handle,
            "stderr": subprocess.STDOUT,
            "cwd": str(Path(self.engine_executable).parent),
        }
        if os.name == "nt" and hasattr(subprocess, "CREATE_NO_WINDOW"):
            popen_kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW

        self._managed_process = subprocess.Popen(
            [str(self.engine_executable), "--host", host, "--port", str(port)],
            **popen_kwargs,
        )

        deadline = time.monotonic() + max(10, self.startup_timeout_sec)
        while time.monotonic() < deadline:
            exit_code = self._managed_process.poll()
            if exit_code is not None:
                self._engine_log_handle.flush()
                tail = ""
                try:
                    tail = log_path.read_text(encoding="utf-8", errors="replace")[-1200:]
                except OSError:
                    pass
                raise TTSUnavailableError(
                    f"AivisSpeech Engine exited unexpectedly (code={exit_code}): {tail}"
                )
            try:
                return self._fetch_speakers(timeout=2.0)
            except requests.RequestException:
                time.sleep(1.5)

        self.close()
        raise TTSUnavailableError(
            f"Timed out after {self.startup_timeout_sec}s waiting for AivisSpeech Engine at {self.base_url}."
        )

    def _ensure_model_installed_and_loaded(self, speakers: list[dict[str, Any]]) -> tuple[int, str]:
        resolved_id, resolved_label = self._resolve_speaker_from_list(speakers)
        if resolved_id is None:
            if not self.auto_install_model or not self.model_uuid:
                raise TTSUnavailableError(
                    f"Configured AivisSpeech speaker (speaker_id={self.speaker_id}, "
                    f"speaker_name='{self.speaker_name}') is not installed and auto_install_model is disabled."
                )
            install_url = _aivishub_download_url(self.model_uuid)
            try:
                install_resp = requests.post(
                    f"{self.base_url}/aivm_models/install",
                    data={"url": install_url},
                    timeout=max(180, self.timeout_sec),
                    **self._proxy_kwargs(),
                )
                install_resp.raise_for_status()
                speakers = self._fetch_speakers(timeout=10.0)
            except requests.RequestException as exc:
                raise TTSUnavailableError(
                    f"Failed to install AivisSpeech model {self.model_uuid} from AivisHub: {exc}"
                ) from exc

            resolved_id, resolved_label = self._resolve_speaker_from_list(speakers)
            if resolved_id is None:
                raise TTSBackendError(
                    f"Installed model {self.model_uuid}, but could not match speaker_id={self.speaker_id} "
                    f"or {self.speaker_name}({self.style_name}) in /speakers."
                )

        if self.model_uuid:
            try:
                requests.post(
                    f"{self.base_url}/aivm_models/{self.model_uuid}/load",
                    timeout=max(60, self.timeout_sec),
                    **self._proxy_kwargs(),
                )
            except requests.RequestException:
                pass

        return resolved_id, resolved_label

    def _ensure_ready(self) -> None:
        if self._ready_verified:
            return

        if not self.auto_start and not self.auto_install_model:
            self._resolved_speaker_id = self.speaker_id
            self._ready_verified = True
            return

        try:
            speakers = self._fetch_speakers(timeout=3.0)
        except requests.RequestException as exc:
            if self.auto_start:
                speakers = self._start_local_engine()
            else:
                raise TTSUnavailableError(
                    f"AivisSpeech Engine is not reachable at {self.base_url}: {exc}"
                ) from exc

        resolved_id, resolved_label = self._ensure_model_installed_and_loaded(speakers)
        self._resolved_speaker_id = resolved_id
        self._resolved_voice_label = resolved_label
        self._ready_verified = True

    def _synthesize_segment(
        self,
        text: str,
        speaker_id: int,
        *,
        is_segmented: bool = False,
        speed_mult: float = 1.0,
    ) -> bytes:
        """One sentence, retried through an engine restart on connection loss (never a voice switch)."""
        attempt = 0
        while True:
            try:
                return self._synthesize_segment_once(text, speaker_id, is_segmented=is_segmented, speed_mult=speed_mult)
            except TTSUnavailableError:
                if attempt >= self.engine_retries:
                    raise
                attempt += 1
                time.sleep(2.0 * attempt)
                self._ready_verified = False
                try:
                    self._ensure_ready()  # auto-starts the local engine again when allowed
                    speaker_id = self._resolved_speaker_id or speaker_id
                except TTSBackendError:
                    if attempt >= self.engine_retries:
                        raise

    def _synthesize_segment_once(
        self,
        text: str,
        speaker_id: int,
        *,
        is_segmented: bool = False,
        speed_mult: float = 1.0,
    ) -> bytes:
        try:
            query_resp = requests.post(
                f"{self.base_url}/audio_query",
                params={"text": text, "speaker": speaker_id},
                timeout=self.timeout_sec,
                **self._proxy_kwargs(),
            )
            query_resp.raise_for_status()
            audio_query = query_resp.json()
            # Keep full kanji context in `kana` so AivisSpeech uses Style-Bert-VITS2 natural prosody.
            audio_query["kana"] = text
            audio_query["speedScale"] = round(self.speed_scale * speed_mult, 4)
            audio_query["pitchScale"] = self.pitch_scale
            audio_query["intonationScale"] = self.intonation_scale
            if "tempoDynamicsScale" in audio_query:
                audio_query["tempoDynamicsScale"] = self.tempo_dynamics_scale
            if "volumeScale" in audio_query:
                audio_query["volumeScale"] = self.volume_scale
            if "pauseLengthScale" in audio_query:
                audio_query["pauseLengthScale"] = self.pause_length_scale  # 、 pauses inside a sentence
            if is_segmented:
                audio_query["prePhonemeLength"] = self.pre_phoneme_length
                audio_query["postPhonemeLength"] = self.post_phoneme_length

            synth_resp = requests.post(
                f"{self.base_url}/synthesis",
                params={"speaker": speaker_id},
                json=audio_query,
                timeout=max(self.timeout_sec * 2, 180),
                **self._proxy_kwargs(),
            )
            synth_resp.raise_for_status()
        except (requests.ConnectionError, requests.Timeout) as exc:
            raise TTSUnavailableError(
                f"AivisSpeech engine unreachable at {self.base_url}: {exc}"
            ) from exc
        except requests.RequestException as exc:
            raise TTSBackendError(
                f"AivisSpeech engine request failed at {self.base_url}: {exc}"
            ) from exc

        if not synth_resp.content:
            raise TTSBackendError("AivisSpeech returned an empty WAV payload.")
        return synth_resp.content

    def synthesize(self, text: str, output_stem: Path) -> TTSResult:
        output_path = output_stem.with_suffix(self.file_extension)
        output_path.parent.mkdir(parents=True, exist_ok=True)

        cache_wav: Path | None = None
        cache_meta: Path | None = None
        if self.enable_cache and self.audio_cache_dir is not None:
            key = self._cache_key(text)
            cache_wav = self.audio_cache_dir / f"{key}.wav"
            cache_meta = self.audio_cache_dir / f"{key}.meta.json"
            if cache_wav.exists() and cache_wav.stat().st_size > 44:
                shutil.copy2(cache_wav, output_path)
                cached_extra: dict[str, Any] = {"cache_hit": True}
                cached_voice = f"aivis:{self.speaker_id}"
                cached_duration: float | None = None
                if cache_meta.exists():
                    try:
                        meta = json.loads(cache_meta.read_text(encoding="utf-8"))
                        cached_extra.update(meta.get("extra", {}))
                        cached_extra["cache_hit"] = True
                        cached_voice = meta.get("voice_id") or cached_voice
                        cached_duration = meta.get("duration_sec")
                    except (json.JSONDecodeError, OSError):
                        pass
                return TTSResult(
                    backend_name=self.name,
                    audio_path=output_path,
                    duration_sec=cached_duration,
                    voice_id=cached_voice,
                    extra=cached_extra,
                )

        self._ensure_ready()
        active_speaker_id = self._resolved_speaker_id or self.speaker_id
        voice_id = (
            f"aivis:{self._resolved_voice_label}:{active_speaker_id}"
            if self._resolved_voice_label
            else f"aivis:{active_speaker_id}"
        )

        sentences = split_japanese_sentences(text)
        use_segmented = self.enable_sentence_pauses and (len(sentences) > 1 or bool(self.finish))
        hints = dict(self.prosody or {})
        speed_mult = float(hints.get("speed_mult", 1.0) or 1.0)

        duration_sec: float | None = None
        extra: dict[str, Any] = {
            "cache_hit": False,
            "model_uuid": self.model_uuid,
            "speaker_id": active_speaker_id,
            "speed_scale": self.speed_scale,
            "intonation_scale": self.intonation_scale,
            "tempo_dynamics_scale": self.tempo_dynamics_scale,
            "pause_length_scale": self.pause_length_scale,
            "speed_mult": speed_mult,
            "story_beat": hints.get("beat", ""),
        }

        if not use_segmented:
            wav_bytes = self._synthesize_segment(text, active_speaker_id, is_segmented=False, speed_mult=speed_mult)
            output_path.write_bytes(wav_bytes)
            if output_path.stat().st_size == 0:
                raise TTSBackendError("AivisSpeech returned an empty WAV payload.")
            if len(wav_bytes) >= 44 and wav_bytes[:4] == b"RIFF" and wav_bytes[8:12] == b"WAVE":
                _, _, duration_sec = _read_wav_pcm(wav_bytes)
                duration_sec = round(duration_sec, 3)
            extra["segmented"] = False
        else:
            segments: list[tuple[str, bytes, int, str]] = []
            plan = plan_sentence_pauses(
                sentences,
                beat=str(hints.get("beat") or ""),
                rules={
                    "sentence_pause_ms": self.sentence_pause_ms,
                    "question_pause_ms": self.question_pause_ms,
                    **self.prosody_rules,
                },
            )
            for sentence, (pause_ms, kind) in zip(sentences, plan):
                wav_bytes = self._synthesize_segment(
                    sentence,
                    active_speaker_id,
                    is_segmented=True,
                    speed_mult=speed_mult,
                )
                segments.append((sentence, wav_bytes, pause_ms, kind))

            duration_sec, segment_timings = _concat_wav_segments(segments, output_path, self.finish)
            if self.finish:
                extra["finished"] = True
            extra["segmented"] = True
            extra["segment_count"] = len(sentences)
            extra["segment_timings"] = segment_timings

        if self.enable_cache and cache_wav is not None and cache_meta is not None:
            self.audio_cache_dir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(output_path, cache_wav)
            cache_meta.write_text(
                json.dumps(
                    {
                        "voice_id": voice_id,
                        "duration_sec": duration_sec,
                        "extra": extra,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )

        return TTSResult(
            backend_name=self.name,
            audio_path=output_path,
            duration_sec=duration_sec,
            voice_id=voice_id,
            extra=extra,
        )

    def close(self) -> None:
        """Terminate any AivisSpeech Engine process started by this backend instance."""
        if self._managed_process is not None and self.keep_engine_running:
            # Leave the engine up for parallel / later runs (it is a shared local server).
            self._managed_process = None
        if self._managed_process is not None:
            proc = self._managed_process
            self._managed_process = None
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
        if self._engine_log_handle is not None:
            try:
                self._engine_log_handle.close()
            except OSError:
                pass
            self._engine_log_handle = None
        self._ready_verified = False
