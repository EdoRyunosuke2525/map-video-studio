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


def _build_subtitle_chunks(
    subtitle_lines: list[str],
    highlight_tokens: list[str],
    card_frames: int,
    audio_frames: int,
    fps: int = 30,
    segment_timings: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Split scene subtitle lines cleanly across the active audio frame window."""
    lines = [line.strip() for line in subtitle_lines if line.strip()]
    if not lines:
        return []

    if segment_timings and len(segment_timings) == len(lines):
        chunks: list[dict[str, Any]] = []
        cursor = card_frames
        max_end = card_frames + audio_frames
        for idx, (line, seg) in enumerate(zip(lines, segment_timings)):
            if idx == len(lines) - 1:
                end_frame = max(cursor + 1, max_end)
            else:
                seg_end = card_frames + round(float(seg.get("end_sec", 0.0)) * fps)
                end_frame = max(cursor + 1, min(max_end, seg_end))
            chunks.append(
                {
                    "text": line,
                    "start_frame": cursor,
                    "end_frame": end_frame,
                    "highlight_tokens": highlight_tokens,
                }
            )
            cursor = end_frame
        return chunks

    weights = [max(len(line), 1) for line in lines]
    total_weight = sum(weights)
    cursor = card_frames
    chunks = []
    for idx, (line, weight) in enumerate(zip(lines, weights)):
        if idx == len(lines) - 1:
            end_frame = max(cursor + 1, card_frames + audio_frames)
        else:
            span = max(1, round(audio_frames * (weight / total_weight)))
            end_frame = min(card_frames + audio_frames, cursor + span)
            if end_frame <= cursor:
                end_frame = cursor + 1
        chunks.append(
            {
                "text": line,
                "start_frame": cursor,
                "end_frame": end_frame,
                "highlight_tokens": highlight_tokens,
            }
        )
        cursor = end_frame
    return chunks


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
    ffmpeg_exe, ffprobe_exe = resolve_ffmpeg_executables(cfg)
    aivis_exe = resolve_aivisspeech_executable(cfg)

    tts_cfg = cfg.tts
    active_backend: TTSBackend = create_tts_backend(
        tts_cfg,
        backend_override=tts_backend_override,
        ffmpeg_executable=ffmpeg_exe,
        ffprobe_executable=ffprobe_exe,
        aivisspeech_executable=aivis_exe,
    )
    fallback_names = _build_fallback_chain(tts_cfg, active_backend.name)
    cached_backends: dict[str, TTSBackend] = {active_backend.name: active_backend}

    fps = int(cfg.video.get("fps", 30))
    width = int(cfg.video.get("width", 1920))
    height = int(cfg.video.get("height", 1080))
    padding_sec = float(tts_cfg.get("scene_padding_sec", 0.55))
    chapter_card_sec = float(tts_cfg.get("chapter_card_duration_sec", 2.8))
    end_credits_sec = float(tts_cfg.get("end_credits_sec", 0.0))

    voice_logs: list[dict[str, Any]] = []
    timed_scenes: list[dict[str, Any]] = []
    current_frame = 0
    backend_transitions: list[str] = [active_backend.name]
    scenes_list = script_data["scenes"]

    try:
        for idx, scene in enumerate(scenes_list):
            scene_id = scene["scene_id"]
            narration = scene["narration"]
            output_stem = run_paths.audio_dir / scene_id

            backend_used = active_backend
            try:
                tts_result = active_backend.synthesize(narration, output_stem)
            except TTSBackendError as exc:
                if not allow_fallback or not fallback_names:
                    raise
                sticky_promote = isinstance(
                    exc, (TTSAuthError, TTSQuotaExceededError, TTSUnavailableError)
                )
                tts_result = None
                last_fb_exc: Exception = exc
                for fb_name in list(fallback_names):
                    if fb_name not in cached_backends:
                        cached_backends[fb_name] = create_tts_backend(
                            tts_cfg,
                            backend_override=fb_name,
                            ffmpeg_executable=ffmpeg_exe,
                            ffprobe_executable=ffprobe_exe,
                            aivisspeech_executable=aivis_exe,
                        )
                    fb_backend = cached_backends[fb_name]
                    try:
                        tts_result = fb_backend.synthesize(narration, output_stem)
                        backend_used = fb_backend
                        voice_logs.append(
                            {
                                "scene_id": scene_id,
                                "warning": (
                                    f"Backend '{active_backend.name}' failed ({exc}); "
                                    f"fell back to '{fb_backend.name}'"
                                    f"{' (sticky for remaining scenes)' if sticky_promote else ''}"
                                ),
                            }
                        )
                        if fb_backend.name not in backend_transitions:
                            backend_transitions.append(fb_backend.name)
                        if sticky_promote:
                            active_backend = fb_backend
                            fallback_names = [n for n in fallback_names if n != fb_name]
                        break
                    except TTSBackendError as fb_exc:
                        last_fb_exc = fb_exc
                        continue
                if tts_result is None:
                    raise last_fb_exc

            measured_sec = measure_audio_duration(tts_result.audio_path, ffprobe_executable=ffprobe_exe)
            show_card = bool(scene.get("show_chapter_card", False))
            card_frames = round(chapter_card_sec * fps) if show_card else 0
            audio_frames = max(fps, math.ceil(measured_sec * fps))
            padding_frames = max(0, round(padding_sec * fps))
            is_last_scene = idx == len(scenes_list) - 1
            extra_credits_frames = round(end_credits_sec * fps) if (is_last_scene and end_credits_sec > 0) else 0
            duration_frames = card_frames + audio_frames + padding_frames + extra_credits_frames
            scene_duration_sec = round(duration_frames / float(fps), 3)

            chunks = _build_subtitle_chunks(
                subtitle_lines=scene.get("subtitle_lines", [narration]),
                highlight_tokens=scene.get("highlight_tokens", []),
                card_frames=card_frames,
                audio_frames=audio_frames,
                fps=fps,
                segment_timings=tts_result.extra.get("segment_timings"),
            )

            rel_audio = f"03_audio/{tts_result.audio_path.name}"
            timed_scenes.append(
                {
                    "scene_id": scene_id,
                    "chapter_no": int(scene.get("chapter_no", 0)),
                    "show_chapter_card": show_card,
                    "chapter_card_frames": card_frames,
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
                    "extra": tts_result.extra,
                }
            )
            current_frame += duration_frames
    finally:
        for backend in cached_backends.values():
            try:
                backend.close()
            except Exception:  # noqa: BLE001
                pass

    used_backend_name = "->".join(backend_transitions)
    timings = {
        "fps": fps,
        "width": width,
        "height": height,
        "audio_backend": used_backend_name,
        "total_duration_sec": round(current_frame / float(fps), 3),
        "total_frames": max(1, current_frame),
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
    save_run_meta(
        run_paths,
        {
            "last_completed_stage": "voice",
            "audio_backend": used_backend_name,
            "total_duration_sec": timings["total_duration_sec"],
        },
    )
    return timings
