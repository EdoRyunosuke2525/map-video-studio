"""Voice stage: synthesize per-scene narration with sticky fallback & measure timings."""

from __future__ import annotations

import json
import math
from typing import Any

from src.config import PipelineConfig, resolve_aivisspeech_executable, resolve_ffmpeg_executables
from src.run_manager import RunPaths, save_run_meta
from src.schema_validator import assert_valid_json
from tts.audio_probe import measure_audio_duration
from tts.base import (
    TTSAuthError,
    TTSBackend,
    TTSBackendError,
    TTSQuotaExceededError,
    TTSUnavailableError,
)
from tts.factory import create_tts_backend
from tts.pronunciation import PronunciationDictionary, build_pronunciation_dictionary, sentence_signature
from tts.subtitle_sync import align_subtitles_to_audio
from tts.text_utils import split_japanese_sentences


def _build_subtitle_chunks(
    subtitle_lines: list[str],
    highlight_tokens: list[str],
    card_frames: int,
    audio_frames: int,
    fps: int = 30,
    segment_timings: list[dict[str, Any]] | None = None,
    audio_path: Any | None = None,
    audio_duration_sec: float | None = None,
    trailing_hold_frames: int = 0,
) -> list[dict[str, Any]]:
    """Split scene subtitle lines cleanly across the active audio frame window."""
    dur_sec = float(audio_duration_sec) if audio_duration_sec is not None else (audio_frames / float(max(1, fps)))
    return align_subtitles_to_audio(
        subtitle_lines=subtitle_lines,
        highlight_tokens=highlight_tokens,
        audio_path=audio_path,
        audio_duration_sec=dur_sec,
        start_offset_frames=card_frames,
        audio_frames=audio_frames,
        fps=fps,
        segment_timings=segment_timings,
        trailing_hold_frames=trailing_hold_frames,
    )


def _build_fallback_chain(tts_cfg: dict[str, Any], active_name: str) -> list[str]:
    names: list[str] = []
    for item in tts_cfg.get("fallback_backends", []) or []:
        s = str(item).strip().lower()
        if s and s != active_name and s not in names:
            names.append(s)
    single = str(tts_cfg.get("fallback_backend") or "").strip().lower()
    if single and single != active_name and single not in names:
        names.append(single)
    return names


def restore_segment_texts(
    segment_timings: list[dict[str, Any]] | None,
    original_text: str,
    tts_text: str,
) -> list[dict[str, Any]] | None:
    """Map TTS segment texts (with kana readings) back to the original kanji sentences.

    Subtitle alignment compares subtitle lines against segment texts, so segments must carry
    the on-screen wording. Readings never change punctuation, so sentence splits line up 1:1.
    """
    if not segment_timings or original_text == tts_text:
        return segment_timings
    orig_sents = split_japanese_sentences(original_text)
    tts_sents = split_japanese_sentences(tts_text)
    if len(orig_sents) != len(tts_sents) or len(orig_sents) != len(segment_timings):
        return segment_timings
    restored: list[dict[str, Any]] = []
    for seg, orig, spoken in zip(segment_timings, orig_sents, tts_sents):
        item = dict(seg)
        if str(item.get("text") or "").strip() == spoken.strip():
            item["tts_text"] = item.get("text")
            item["text"] = orig
        restored.append(item)
    return restored


def prepare_tts_text(
    narration: str,
    dictionary: PronunciationDictionary | None,
    skip_surfaces: set[str] | None = None,
    normalize: bool = True,
) -> tuple[str, list[dict[str, Any]]]:
    """Apply reading substitutions + number/symbol normalisation for TTS only.

    Readings never change punctuation (checked); the normaliser may add 「、」 pauses but never
    adds or removes sentence enders, so segment ↔ subtitle alignment is unaffected.
    """
    from tts.text_normalize import normalize_for_tts, sentence_enders

    def _norm(text: str) -> str:
        if not normalize:
            return text
        out = normalize_for_tts(text)
        return out if sentence_enders(out) == sentence_enders(text) else text

    if dictionary is None or not len(dictionary):
        return _norm(narration), []
    active = dictionary
    if skip_surfaces:
        active = PronunciationDictionary(
            {k: v for k, v in dictionary.entries.items() if k not in skip_surfaces}
        )
    result = active.apply(narration)
    if sentence_signature(result.text) != sentence_signature(narration):
        # Should never happen (readings are kana-only), but never risk shifting pauses.
        return _norm(narration), []
    return _norm(result.text), result.as_log()


class NarrationSynthesizer:
    """TTS with sticky fallback + TTS-only reading dictionary, shared by voice and shorts stages.

    `synthesize(narration, output_stem)` returns (TTSResult, tts_text, applied_readings,
    backend_used). Kana readings are applied only to the text sent to the engine; callers keep
    the original kanji for subtitles.
    """

    def __init__(
        self,
        cfg: PipelineConfig,
        script_data: dict[str, Any] | None,
        *,
        tts_backend_override: str | None = None,
        allow_fallback: bool = True,
        tts_cfg: dict[str, Any] | None = None,
    ) -> None:
        self.ffmpeg_exe, self.ffprobe_exe = resolve_ffmpeg_executables(cfg)
        self.aivis_exe = resolve_aivisspeech_executable(cfg)
        self.tts_cfg = tts_cfg if tts_cfg is not None else cfg.tts
        self.allow_fallback = allow_fallback
        self.active_backend: TTSBackend = create_tts_backend(
            self.tts_cfg,
            backend_override=tts_backend_override,
            ffmpeg_executable=self.ffmpeg_exe,
            ffprobe_executable=self.ffprobe_exe,
            aivisspeech_executable=self.aivis_exe,
        )
        self.fallback_names = _build_fallback_chain(self.tts_cfg, self.active_backend.name)
        self.cached_backends: dict[str, TTSBackend] = {self.active_backend.name: self.active_backend}
        self.pron_dict = build_pronunciation_dictionary(self.tts_cfg, script_data, cfg.resolve_path)
        self.engine_dict_surfaces: dict[str, set[str]] = {}
        self.backend_transitions: list[str] = [self.active_backend.name]
        self.warnings: list[dict[str, Any]] = []

    def _engine_registered(self, backend: TTSBackend) -> set[str]:
        if backend.name in self.engine_dict_surfaces:
            return self.engine_dict_surfaces[backend.name]
        registered: set[str] = set()
        register = getattr(backend, "register_pronunciations", None)
        if self.pron_dict is not None and len(self.pron_dict) and callable(register):
            try:
                registered = set(register(list(self.pron_dict.entries.values())) or [])
            except Exception:  # noqa: BLE001 - dictionary registration is best effort
                registered = set()
        self.engine_dict_surfaces[backend.name] = registered
        return registered

    def tts_text_for(self, backend: TTSBackend, narration_text: str) -> tuple[str, list[dict[str, Any]]]:
        skip = self._engine_registered(backend) if getattr(backend, "keeps_kanji_for_registered", False) else set()
        return prepare_tts_text(
            narration_text,
            self.pron_dict,
            skip_surfaces=skip,
            normalize=bool(self.tts_cfg.get("text_normalization", True)),
        )

    def _apply_prosody(self, backend: TTSBackend, beat: str) -> None:
        """Hand story-beat pacing hints (tts.prosody) to backends that support them."""
        if not hasattr(backend, "prosody"):
            return
        speeds = (self.tts_cfg.get("prosody") or {}).get("beat_speed") or {}
        backend.prosody = {"beat": beat, "speed_mult": float(speeds.get(beat, 1.0))} if beat else None

    @property
    def used_backend_name(self) -> str:
        return "->".join(self.backend_transitions)

    def force_backend(self, name: str) -> None:
        """Pin one backend for every scene (used by the single-voice-per-video pass)."""
        if name not in self.cached_backends:
            self.cached_backends[name] = create_tts_backend(
                self.tts_cfg,
                backend_override=name,
                ffmpeg_executable=self.ffmpeg_exe,
                ffprobe_executable=self.ffprobe_exe,
                aivisspeech_executable=self.aivis_exe,
            )
        self.active_backend = self.cached_backends[name]
        self.allow_fallback = False
        self.backend_transitions = [name]

    def synthesize(
        self, narration: str, output_stem: Any, label: str = "", beat: str = ""
    ) -> tuple[Any, str, list[dict[str, Any]], TTSBackend]:
        backend_used = self.active_backend
        for backend in self.cached_backends.values():
            self._apply_prosody(backend, beat)
        tts_text, applied_readings = self.tts_text_for(self.active_backend, narration)
        try:
            return self.active_backend.synthesize(tts_text, output_stem), tts_text, applied_readings, backend_used
        except TTSBackendError as exc:
            if not self.allow_fallback or not self.fallback_names:
                raise
            sticky_promote = isinstance(exc, (TTSAuthError, TTSQuotaExceededError, TTSUnavailableError))
            last_fb_exc: Exception = exc
            for fb_name in list(self.fallback_names):
                if fb_name not in self.cached_backends:
                    self.cached_backends[fb_name] = create_tts_backend(
                        self.tts_cfg,
                        backend_override=fb_name,
                        ffmpeg_executable=self.ffmpeg_exe,
                        ffprobe_executable=self.ffprobe_exe,
                        aivisspeech_executable=self.aivis_exe,
                    )
                fb_backend = self.cached_backends[fb_name]
                self._apply_prosody(fb_backend, beat)
                try:
                    tts_text, applied_readings = self.tts_text_for(fb_backend, narration)
                    result = fb_backend.synthesize(tts_text, output_stem)
                    self.warnings.append(
                        {
                            "scene_id": label,
                            "warning": (
                                f"Backend '{self.active_backend.name}' failed ({exc}); "
                                f"fell back to '{fb_backend.name}'"
                                f"{' (sticky for remaining scenes)' if sticky_promote else ''}"
                            ),
                        }
                    )
                    if fb_backend.name not in self.backend_transitions:
                        self.backend_transitions.append(fb_backend.name)
                    if sticky_promote:
                        self.active_backend = fb_backend
                        self.fallback_names = [n for n in self.fallback_names if n != fb_name]
                    return result, tts_text, applied_readings, fb_backend
                except TTSBackendError as fb_exc:
                    last_fb_exc = fb_exc
                    continue
            raise last_fb_exc

    def close(self) -> None:
        for backend in self.cached_backends.values():
            try:
                backend.close()
            except Exception:  # noqa: BLE001
                pass


def run_voice_stage(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    tts_backend_override: str | None = None,
    allow_fallback: bool = True,
) -> dict[str, Any]:
    """Generate audio files in 03_audio/ and output 05_timings.json."""
    if not run_paths.script_file.exists():
        raise FileNotFoundError(f"02_script.json not found in {run_paths.root}. Run 'script' stage first.")

    script_data = json.loads(run_paths.script_file.read_text(encoding="utf-8"))
    synth = NarrationSynthesizer(
        cfg, script_data, tts_backend_override=tts_backend_override, allow_fallback=allow_fallback
    )
    ffprobe_exe = synth.ffprobe_exe
    tts_cfg = synth.tts_cfg
    pron_dict = synth.pron_dict

    fps = int(cfg.video.get("fps", 30))
    width = int(cfg.video.get("width", 1920))
    height = int(cfg.video.get("height", 1080))
    padding_sec = float(tts_cfg.get("scene_padding_sec", 0.55))
    intro_lead_in_sec = max(0.0, float(tts_cfg.get("intro_lead_in_sec", 1.0)))
    intro_lead_in_frames = max(0, round(intro_lead_in_sec * fps))
    chapter_card_sec = float(tts_cfg.get("chapter_card_duration_sec", 2.8))
    end_credits_sec = float(tts_cfg.get("end_credits_sec", 0.0))
    end_card_cfg = dict(cfg.video.get("end_card") or {})
    end_card_sec = max(0.0, float(end_card_cfg.get("duration_sec", 0.0))) if end_card_cfg.get("enabled") else 0.0

    voice_logs: list[dict[str, Any]] = []
    timed_scenes: list[dict[str, Any]] = []
    current_frame = 0
    scenes_list = script_data["scenes"]
    single_voice = bool(tts_cfg.get("single_voice_per_video", True))
    beat_padding = dict(tts_cfg.get("beat_padding_sec") or {})
    carried_logs: list[dict[str, Any]] = []

    try:
        for pass_no in (1, 2):
            voice_logs = list(carried_logs)
            timed_scenes = []
            current_frame = 0
            for idx, scene in enumerate(scenes_list):
                scene_id = scene["scene_id"]
                narration = scene["narration"]
                output_stem = run_paths.audio_dir / scene_id

                beat = str(scene.get("story_beat") or "")
                tts_result, tts_text, applied_readings, backend_used = synth.synthesize(
                    narration, output_stem, label=scene_id, beat=beat
                )
                while synth.warnings:
                    voice_logs.append(synth.warnings.pop(0))

                measured_sec = measure_audio_duration(tts_result.audio_path, ffprobe_executable=ffprobe_exe)
                show_card = bool(scene.get("show_chapter_card", False))
                card_frames = round(chapter_card_sec * fps) if show_card else 0
                lead_in_frames = intro_lead_in_frames if (idx == 0 and not show_card) else 0
                narration_offset_frames = card_frames + lead_in_frames
                audio_frames = max(fps, math.ceil(measured_sec * fps))
                # Longer silence after questions / reveals lets the point land (tts.beat_padding_sec).
                padding_frames = max(0, round(float(beat_padding.get(beat, padding_sec)) * fps))
                is_last_scene = idx == len(scenes_list) - 1
                extra_credits_frames = round(end_credits_sec * fps) if (is_last_scene and end_credits_sec > 0) else 0
                # Channel end card (subscribe / like + YouTube end-screen slots) closes the last scene.
                end_card_frames = round(end_card_sec * fps) if (is_last_scene and end_card_sec > 0) else 0
                duration_frames = (
                    narration_offset_frames + audio_frames + padding_frames + extra_credits_frames + end_card_frames
                )
                scene_duration_sec = round(duration_frames / float(fps), 3)
                trailing_hold_frames = min(padding_frames, round(0.2 * fps))

                chunks = _build_subtitle_chunks(
                    subtitle_lines=scene.get("subtitle_lines", [narration]),
                    highlight_tokens=scene.get("highlight_tokens", []),
                    card_frames=narration_offset_frames,
                    audio_frames=audio_frames,
                    fps=fps,
                    segment_timings=restore_segment_texts(
                        tts_result.extra.get("segment_timings"), narration, tts_text
                    ),
                    audio_path=tts_result.audio_path,
                    audio_duration_sec=measured_sec,
                    trailing_hold_frames=trailing_hold_frames,
                )

                rel_audio = f"03_audio/{tts_result.audio_path.name}"
                timed_scenes.append(
                    {
                        "scene_id": scene_id,
                        "chapter_no": int(scene.get("chapter_no", 0)),
                        "show_chapter_card": show_card,
                        "chapter_card_frames": card_frames,
                        "narration_offset_frames": narration_offset_frames,
                        **({"end_card_frames": end_card_frames} if end_card_frames else {}),
                        "audio_file": rel_audio,
                        "audio_duration_sec": round(measured_sec, 3),
                        "scene_duration_sec": scene_duration_sec,
                        "start_frame": current_frame,
                        "duration_frames": duration_frames,
                        "subtitle_chunks": chunks,
                    }
                )
                voice_logs.append(
                    {
                        "scene_id": scene_id,
                        "backend": backend_used.name,
                        "voice_id": tts_result.voice_id,
                        "audio_file": rel_audio,
                        "audio_duration_sec": round(measured_sec, 3),
                        "duration_frames": duration_frames,
                        "story_beat": beat,
                        "applied_readings": applied_readings,
                        **({"tts_text": tts_text} if tts_text != narration else {}),
                        "extra": tts_result.extra,
                    }
                )
                current_frame += duration_frames
            used = {log["backend"] for log in voice_logs if log.get("backend")}
            if pass_no == 1 and single_voice and len(used) > 1:
                # A fallback switched the narrator mid-video. Re-voice every scene with the
                # backend that finished the run so the whole video keeps ONE voice.
                final = synth.active_backend.name
                carried_logs = [log for log in voice_logs if "warning" in log] + [
                    {
                        "scene_id": "*",
                        "warning": f"mixed narrator voices {sorted(used)}; re-synthesized every scene with '{final}' (tts.single_voice_per_video)",
                    }
                ]
                synth.force_backend(final)
                continue
            break
    finally:
        synth.close()

    used_backend_name = synth.used_backend_name
    configured_primary = str(tts_backend_override or tts_cfg.get("backend") or "").strip().lower()
    final_backend = synth.active_backend.name
    fallback_used = bool(configured_primary and final_backend != configured_primary)
    if fallback_used:
        print(
            f"[voice] WARNING: primary TTS '{configured_primary}' was unavailable; "
            f"synthesized with fallback '{final_backend}' ({used_backend_name}). "
            f"Check AivisSpeech engine before rendering/uploading.",
            flush=True,
        )
        if bool(tts_cfg.get("strict_primary_backend", False)) and not tts_backend_override:
            raise TTSUnavailableError(
                f"Primary TTS '{configured_primary}' failed and tts.strict_primary_backend is enabled "
                f"(fell back to '{final_backend}')."
            )
    timings = {
        "fps": fps,
        "width": width,
        "height": height,
        "audio_backend": used_backend_name,
        "total_duration_sec": round(current_frame / float(fps), 3),
        "total_frames": max(1, current_frame),
        "intro_lead_in_sec": round(intro_lead_in_sec, 3),
        "intro_lead_in_frames": intro_lead_in_frames,
        "scenes": timed_scenes,
    }
    assert_valid_json(timings, cfg.resolve_path(cfg.schemas["timings"]))
    run_paths.timings_file.write_text(
        json.dumps(timings, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (run_paths.logs_dir / "voice_log.json").write_text(
        json.dumps(voice_logs, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    from src.stages.script_stage import measure_opening

    opening = measure_opening(timings, cfg.planning if isinstance(cfg.planning, dict) else {})
    for warning in opening.get("warnings") or []:
        print(f"[voice] opening: {warning}", flush=True)
    save_run_meta(
        run_paths,
        {
            **({"opening_timing": opening} if opening else {}),
            "last_completed_stage": "voice",
            "audio_backend": used_backend_name,
            "tts_primary_backend": configured_primary,
            "tts_fallback_used": fallback_used,
            "total_duration_sec": timings["total_duration_sec"],
            "pronunciation_entries": len(pron_dict) if pron_dict is not None else 0,
            "pronunciation_applied": sorted(
                {r["surface"] for log in voice_logs for r in (log.get("applied_readings") or [])}
            ),
        },
    )
    return timings
