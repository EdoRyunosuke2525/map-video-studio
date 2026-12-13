"""Render stage: stage run assets for Remotion, refresh description, and render video.mp4."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

from src.assets.youtube_metadata import write_youtube_metadata_outputs
from src.config import PipelineConfig, resolve_browser_executable, resolve_ffmpeg_executables
from src.duration_profile import render_timeout_seconds
from src.run_manager import RunPaths, save_run_meta


def _link_or_copy(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        dest.unlink()
    try:
        os.link(src, dest)
    except OSError:
        shutil.copy2(src, dest)


def stage_assets_for_remotion(
    run_paths: RunPaths,
    remotion_dir: Path,
    shared_audio_dir: Path | None = None,
) -> Path:
    """Stage isolated run inputs & referenced shared audio into remotion/public/run_assets/."""
    staging_dir = remotion_dir / "public" / "run_assets"
    if staging_dir.exists():
        shutil.rmtree(staging_dir)
    staging_dir.mkdir(parents=True, exist_ok=True)

    shutil.copy2(run_paths.script_file, staging_dir / "02_script.json")
    shutil.copy2(run_paths.timings_file, staging_dir / "05_timings.json")
    if run_paths.plan_file.exists():
        shutil.copy2(run_paths.plan_file, staging_dir / "01_plan.json")

    if run_paths.audio_dir.exists():
        shutil.copytree(run_paths.audio_dir, staging_dir / "03_audio", dirs_exist_ok=True)
    if run_paths.assets_dir.exists():
        shutil.copytree(run_paths.assets_dir, staging_dir / "04_assets", dirs_exist_ok=True)

    # Stage only the shared BGM/SE files referenced by credits.json (hardlinked when possible)
    repo_root = remotion_dir.parent
    eff_shared_audio = shared_audio_dir or (repo_root / "assets" / "audio")
    if run_paths.credits_file.is_file():
        try:
            credits_obj = json.loads(run_paths.credits_file.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            credits_obj = {}
        for aud in credits_obj.get("audio") or []:
            if not isinstance(aud, dict):
                continue
            loc = str(aud.get("local_path") or "").replace("\\", "/").lstrip("/")
            if not loc.startswith("shared_audio/"):
                continue
            rel_sub = loc[len("shared_audio/") :]
            candidates = [eff_shared_audio / rel_sub]
            if aud.get("source_file"):
                sf = Path(str(aud["source_file"]))
                candidates.append(sf if sf.is_absolute() else (repo_root / sf))
            src_file = next((c for c in candidates if c.is_file()), None)
            if src_file is not None:
                _link_or_copy(src_file, staging_dir / "shared_audio" / rel_sub)

    return staging_dir


def _resolve_remotion_cli(remotion_dir: Path) -> list[str]:
    win_cmd = remotion_dir / "node_modules" / ".bin" / "remotion.cmd"
    if win_cmd.exists():
        return [str(win_cmd)]
    posix_bin = remotion_dir / "node_modules" / ".bin" / "remotion"
    if posix_bin.exists():
        return [str(posix_bin)]
    npx_exe = shutil.which("npx.cmd") or shutil.which("npx") or "npx"
    return [npx_exe, "remotion"]


def end_card_props(cfg: PipelineConfig) -> dict[str, str]:
    """Camel-case text props for remotion/src/components/EndCard.tsx from `video.end_card`."""
    ec = dict(cfg.video.get("end_card") or {})
    keys = {
        "headline": "headline",
        "tagline": "tagline",
        "subscribe_label": "subscribeLabel",
        "like_label": "likeLabel",
        "subscribe_hint": "subscribeHint",
        "like_hint": "likeHint",
        "left_slot_label": "leftSlotLabel",
        "right_slot_label": "rightSlotLabel",
    }
    out = {camel: str(ec[snake]) for snake, camel in keys.items() if ec.get(snake)}
    yt_cfg = cfg.raw.get("youtube", {}) if isinstance(cfg.raw, dict) else {}
    channel = str(yt_cfg.get("channel_name") or "").strip()
    if channel:
        out["channelName"] = channel
    return out


def run_render_stage(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    crf_override: int | None = None,
    concurrency_override: int | None = None,
    use_managed_browser: bool | None = None,
) -> Path:
    """Render final MP4 video via Remotion into runs/<run_id>/out/video.mp4."""
    for required in (run_paths.script_file, run_paths.timings_file, run_paths.map_data_file):
        if not required.exists():
            raise FileNotFoundError(
                f"Required input '{required.name}' missing in {run_paths.root}. Run earlier stages first."
            )

    remotion_dir = cfg.resolve_path(cfg.video.get("remotion_dir", "remotion"))
    if not (remotion_dir / "node_modules").exists():
        raise RuntimeError(
            f"Remotion dependencies are not installed in {remotion_dir}. Run `npm install` in {remotion_dir}."
        )

    shared_audio_rel = str(cfg.assets.get("audio", {}).get("shared_dir") or "assets/audio")
    stage_assets_for_remotion(run_paths, remotion_dir, shared_audio_dir=cfg.resolve_path(shared_audio_rel))

    plan_data = (
        json.loads(run_paths.plan_file.read_text(encoding="utf-8"))
        if run_paths.plan_file.exists()
        else None
    )
    script_data = json.loads(run_paths.script_file.read_text(encoding="utf-8"))
    timings_data = json.loads(run_paths.timings_file.read_text(encoding="utf-8"))
    map_data = json.loads(run_paths.map_data_file.read_text(encoding="utf-8"))
    credits_data = (
        json.loads(run_paths.credits_file.read_text(encoding="utf-8"))
        if run_paths.credits_file.exists()
        else {"generated_at": "", "images": [], "geo_sources": []}
    )
    sources_data = (
        json.loads(run_paths.sources_file.read_text(encoding="utf-8"))
        if run_paths.sources_file.exists()
        else {"generated_at": "", "video_title": script_data.get("video_title", ""), "target_place": script_data.get("target_place", ""), "sources": []}
    )

    run_paths.out_dir.mkdir(parents=True, exist_ok=True)
    write_youtube_metadata_outputs(
        cfg,
        run_paths,
        plan_data=plan_data,
        script_data=script_data,
        timings_data=timings_data,
        sources_data=sources_data,
        credits_data=credits_data,
    )

    audio_mix = cfg.assets.get("audio", {}).get("mix", {})
    props_payload = {
        "script": script_data,
        "timings": timings_data,
        "mapData": map_data,
        "credits": credits_data,
        "sources": sources_data,
        "audioMix": audio_mix,
        "assetBase": "run_assets",
        # Thin per-chapter progress bar along the top edge (video.show_chapter_progress).
        "showChapterProgress": bool(cfg.video.get("show_chapter_progress", True)),
        # Channel end card texts (video.end_card); the card shows only if timings carry end_card_frames.
        "endCard": end_card_props(cfg),
    }
    props_file = run_paths.logs_dir / "remotion_props.json"
    props_file.write_text(json.dumps(props_payload, ensure_ascii=False), encoding="utf-8")

    composition_id = str(cfg.video.get("composition_id", "TochiDocumentary"))
    crf = int(crf_override if crf_override is not None else cfg.video.get("crf", 20))
    concurrency = int(concurrency_override if concurrency_override is not None else (cfg.video.get("concurrency", 0) or 0))
    total_duration_sec: float | None = None
    try:
        total_duration_sec = float(
            json.loads(run_paths.timings_file.read_text(encoding="utf-8")).get("total_duration_sec") or 0
        ) or None
    except (OSError, ValueError):
        total_duration_sec = None
    render_timeout_sec = render_timeout_seconds(cfg.video, total_duration_sec)
    managed_browser = (
        use_managed_browser
        if use_managed_browser is not None
        else (os.environ.get("REMOTION_USE_MANAGED_BROWSER", "") == "1")
    )

    cmd = [
        *_resolve_remotion_cli(remotion_dir),
        "render",
        "src/index.ts",
        composition_id,
        str(run_paths.video_file),
        f"--props={props_file}",
        f"--crf={crf}",
        "--log=info",
    ]
    if concurrency > 0:
        cmd.append(f"--concurrency={concurrency}")
    if not managed_browser:
        browser_exe = resolve_browser_executable(cfg)
        if browser_exe:
            cmd.append(f"--browser-executable={browser_exe}")
            if "headless-shell" not in browser_exe.lower():
                cmd.append("--chrome-mode=chrome-for-testing")

    env = os.environ.copy()
    ffmpeg_exe, ffprobe_exe = resolve_ffmpeg_executables(cfg)
    extra_bins: list[str] = []
    if ffmpeg_exe:
        extra_bins.append(str(Path(ffmpeg_exe).parent))
    if ffprobe_exe and str(Path(ffprobe_exe).parent) not in extra_bins:
        extra_bins.append(str(Path(ffprobe_exe).parent))
    if extra_bins:
        env["PATH"] = os.pathsep.join(extra_bins) + os.pathsep + env.get("PATH", "")

    proc = subprocess.run(
        cmd,
        cwd=str(remotion_dir),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=render_timeout_sec,
        check=False,
    )
    (run_paths.logs_dir / "render.log").write_text(
        f"CMD: {' '.join(cmd)}\nRETURN: {proc.returncode}\n\n=== STDOUT ===\n{proc.stdout}\n\n=== STDERR ===\n{proc.stderr}\n",
        encoding="utf-8",
    )

    if os.environ.get("CI") == "true" or proc.returncode != 0:
        tail_out = (proc.stdout or "")[-2500:]
        tail_err = (proc.stderr or "")[-2500:]
        if tail_out:
            print(f"[render stdout tail]\n{tail_out}", flush=True)
        if tail_err:
            print(f"[render stderr tail]\n{tail_err}", flush=True)

    if proc.returncode != 0 or not run_paths.video_file.exists():
        raise RuntimeError(
            f"Remotion render failed (code={proc.returncode}). Check {run_paths.logs_dir / 'render.log'}"
        )

    from src.loudness import normalize_loudness

    loudness = normalize_loudness(run_paths.video_file, ffmpeg_exe, cfg)
    print(f"[render] loudness: {loudness}", flush=True)

    save_run_meta(
        run_paths,
        {
            "last_completed_stage": "render",
            "loudness": loudness,
            "video_file": str(run_paths.video_file),
            "video_size_bytes": run_paths.video_file.stat().st_size,
            "description_file": str(run_paths.description_file),
        },
    )
    return run_paths.video_file
