"""Voice stage: synthesize per-scene narration and measure durations for 05_timings.json."""

from __future__ import annotations

import json
import math
from typing import Any

from src.config import PipelineConfig, resolve_ffmpeg_executables
from src.run_manager import RunPaths, save_run_meta
from src.schema_validator import assert_valid_json
from tts.audio_probe import measure_audio_duration
from tts.base import TTSBackendError
from tts.factory import create_tts_backend


def _build_subtitle_chunks(
    subtitle_lines: list[str],
    highlight_tokens: list[str],
    card_frames: int,
    audio_frames: int,
) -> list[dict[str, Any]]:
    """Split scene subtitle lines cleanly across the active audio frame window."""
    lines = [line.strip() for line in subtitle_lines if line.strip()]
    if not lines:
        return []
    weights = [max(len(line), 1) for line in lines]
    total_weight = sum(weights)
    cursor = card_frames
    chunks: list[dict[str, Any]] = []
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
    _, ffprobe_exe = resolve_ffmpeg_executables(cfg)

    tts_cfg = cfg.tts
    primary_backend = create_tts_backend(tts_cfg, backend_override=tts_backend_override)
    fallback_name = tts_cfg.get("fallback_backend")
    fps = int(cfg.video.get("fps", 30))
    width = int(cfg.video.get("width", 1920))
    height = int(cfg.video.get("height", 1080))
    padding_sec = float(tts_cfg.get("scene_padding_sec", 0.45))
    chapter_card_sec = float(tts_cfg.get("chapter_card_duration_sec", 2.6))

    voice_logs: list[dict[str, Any]] = []
    timed_scenes: list[dict[str, Any]] = []
    current_frame = 0
    used_backend_name = primary_backend.name

    for scene in script_data["scenes"]:
        scene_id = scene["scene_id"]
        narration = scene["narration"]
        output_stem = run_paths.audio_dir / scene_id

        backend_used = primary_backend
        try:
            tts_result = primary_backend.synthesize(narration, output_stem)
        except TTSBackendError as exc:
            if allow_fallback and fallback_name and fallback_name != primary_backend.name:
                fallback_backend = create_tts_backend(tts_cfg, backend_override=str(fallback_name))
                tts_result = fallback_backend.synthesize(narration, output_stem)
                backend_used = fallback_backend
                used_backend_name = f"{primary_backend.name}->{fallback_backend.name}"
                voice_logs.append(
                    {
                        "scene_id": scene_id,
                        "warning": f"Primary backend '{primary_backend.name}' failed ({exc}); used '{fallback_backend.name}'",
                    }
                )
            else:
                raise

        measured_sec = measure_audio_duration(tts_result.audio_path, ffprobe_executable=ffprobe_exe)
        show_card = bool(scene.get("show_chapter_card", False))
        card_frames = round(chapter_card_sec * fps) if show_card else 0
        audio_frames = max(fps, math.ceil(measured_sec * fps))
        padding_frames = max(0, round(padding_sec * fps))
        duration_frames = card_frames + audio_frames + padding_frames
        scene_duration_sec = round(duration_frames / float(fps), 3)

        chunks = _build_subtitle_chunks(
            subtitle_lines=scene.get("subtitle_lines", [narration]),
            highlight_tokens=scene.get("highlight_tokens", []),
            card_frames=card_frames,
            audio_frames=audio_frames,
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
                "audio_file": rel_audio,
                "audio_duration_sec": round(measured_sec, 3),
                "duration_frames": duration_frames,
            }
        )
        current_frame += duration_frames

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
