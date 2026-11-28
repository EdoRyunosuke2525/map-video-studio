"""Script stage: generate 02_script.json from 01_plan.json with duration & visual quality gates."""

from __future__ import annotations

import json
from typing import Any

from src.agy_runner import AgyRunner
from src.assets.earth_renderer import haversine_km
from src.assets.geo_verifier import is_in_japan_bounds
from src.config import PipelineConfig
from src.prompt_loader import render_prompt_template
from src.run_manager import RunPaths, save_run_meta


FORBIDDEN_CHANNEL_PHRASES: tuple[str, ...] = (
    "土地の理由",
    "とちのりゆう",
    "tochinoriyuu",
)


def find_forbidden_channel_phrases(text: str) -> list[str]:
    """Return any forbidden third-party channel names or catchphrases found in text."""
    raw = (text or "").strip()
    if not raw:
        return []
    lowered = raw.lower()
    return [phrase for phrase in FORBIDDEN_CHANNEL_PHRASES if phrase.lower() in lowered]


def validate_script_quality(
    script_data: dict[str, Any],
    cfg: PipelineConfig,
    target_minutes: float,
) -> list[str]:
    """Verify narration length, anti-slide limits, and map/document diversity."""
    errors: list[str] = []
    planning = cfg.planning
    scenes = script_data.get("scenes", [])
    if not scenes:
        return ["scenes list is empty"]

    chars_per_min = float(planning.get("estimated_chars_per_minute", 300))
    min_minutes = float(planning.get("min_duration_minutes", 8))
    configured_min_scenes = int(planning.get("min_scenes", 22))

    # Scale expectations down cleanly only when user explicitly asks for <8 min
    effective_min_minutes = min(min_minutes, target_minutes) if target_minutes < min_minutes else min_minutes
    min_chars = int(effective_min_minutes * chars_per_min * 0.85)
    min_scenes = configured_min_scenes if target_minutes >= 8 else max(4, int(target_minutes * 2.2))

    total_chars = sum(len((s.get("narration") or "").strip()) for s in scenes)
    if len(scenes) < min_scenes:
        errors.append(
            f"Scene count {len(scenes)} is below minimum {min_scenes} for {target_minutes} min target."
        )
    if total_chars < min_chars:
        errors.append(
            f"Total narration length {total_chars} chars is below {min_chars} chars needed for >={effective_min_minutes} min."
        )

    summary_count = sum(1 for s in scenes if s.get("visual_type") == "summary_card")
    if summary_count > 0:
        errors.append(
            f"Generic slide 'summary_card' is deprecated and disallowed (found {summary_count}); use an evidence-first visual_type such as 'illustration_diagram', 'earth_3d', or 'mesh_chart'."
        )

    for hit in find_forbidden_channel_phrases(str(script_data.get("video_title") or "")):
        errors.append(
            f"Forbidden third-party channel phrase '{hit}' in video_title; replace with a natural geography/history title."
        )

    for s in scenes:
        sid = s.get("scene_id")
        vtype = s.get("visual_type")
        vspec = s.get("visual_spec", {})

        text_checks: list[tuple[str, str]] = [
            ("narration", str(s.get("narration") or "")),
            ("chapter_title", str(s.get("chapter_title") or "")),
            ("visual_spec.headline", str(vspec.get("headline") or "")),
            ("visual_spec.callout_label", str(vspec.get("callout_label") or "")),
        ]
        for line in s.get("subtitle_lines") or []:
            text_checks.append(("subtitle_lines", str(line)))
        for tok in s.get("highlight_tokens") or []:
            text_checks.append(("highlight_tokens", str(tok)))
        for field_name, field_val in text_checks:
            for hit in find_forbidden_channel_phrases(field_val):
                errors.append(
                    f"Scene {sid} {field_name} contains forbidden channel phrase '{hit}'; use a natural, channel-neutral documentary closing instead."
                )
        map_ov = vspec.get("map_overlay") if isinstance(vspec.get("map_overlay"), dict) else {}
        show_coastline = bool(map_ov.get("show_coastline_highlight", False))
        for rt in vspec.get("routes") or []:
            if isinstance(rt, dict) and str(rt.get("kind") or "") == "coastline" and not show_coastline:
                errors.append(
                    f"Scene {sid} uses routes[].kind='coastline' without visual_spec.map_overlay.show_coastline_highlight=true; "
                    "remove the coastline route unless this scene specifically explains a coastline, port, or maritime topic."
                )
        mv = vspec.get("map_view")
        if isinstance(mv, dict) and "lat" in mv and "lon" in mv:
            mv_lat = float(mv["lat"])
            mv_lon = float(mv["lon"])
            if not is_in_japan_bounds(mv_lat, mv_lon):
                errors.append(
                    f"Scene {sid} map_view ({mv_lat}, {mv_lon}) is outside Japan coordinate bounds."
                )
            mv_zoom = int(mv.get("zoom", 9))
            for mk in vspec.get("markers") or []:
                mk_lat = float(mk["lat"])
                mk_lon = float(mk["lon"])
                if not is_in_japan_bounds(mk_lat, mk_lon):
                    errors.append(
                        f"Scene {sid} marker '{mk.get('name')}' ({mk_lat}, {mk_lon}) is outside Japan coordinate bounds."
                    )
                elif mv_zoom >= 11 and haversine_km(mv_lat, mv_lon, mk_lat, mk_lon) > 150.0:
                    errors.append(
                        f"Scene {sid} marker '{mk.get('name')}' is >150km from zoomed map_view center (zoom={mv_zoom})."
                    )
        if vtype == "literature_quote":
            lit = vspec.get("literature_card")
            if not isinstance(lit, dict):
                errors.append(f"Scene {s.get('scene_id')} has visual_type='literature_quote' without 'literature_card'.")
            else:
                for req_key in ("source_title", "author_or_institution", "excerpt_quote", "citation_text"):
                    if not (lit.get(req_key) or "").strip():
                        errors.append(
                            f"Scene {s.get('scene_id')} literature_card is missing non-empty '{req_key}'."
                        )
        elif vtype == "illustration_diagram":
            prompt_text = (vspec.get("illustration_prompt") or "").strip()
            query_text = (vspec.get("image_query") or "").strip()
            if not prompt_text and not query_text:
                errors.append(
                    f"Scene {s.get('scene_id')} has visual_type='illustration_diagram' without 'illustration_prompt' or 'image_query'."
                )
            callouts = vspec.get("diagram_callouts")
            if isinstance(callouts, list) and len(callouts) > 3:
                errors.append(
                    f"Scene {s.get('scene_id')} diagram_callouts has {len(callouts)} items; limit to at most 3."
                )

    if target_minutes >= 8:
        visual_types = {s.get("visual_type") for s in scenes}
        map_styles = {s.get("visual_spec", {}).get("map_style") for s in scenes}
        earth_count = sum(1 for s in scenes if s.get("visual_type") == "earth_3d")
        archive_photo_count = sum(
            1
            for s in scenes
            if s.get("visual_type")
            in {"photo_archive", "document_archive", "literature_quote", "illustration_diagram"}
        )
        lit_count = sum(
            1
            for s in scenes
            if s.get("visual_type") == "literature_quote"
            or isinstance(s.get("visual_spec", {}).get("literature_card"), dict)
        )

        if earth_count < 1:
            errors.append("Must include at least 1 'earth_3d' scene.")
        if archive_photo_count < 3:
            errors.append(
                f"Must include at least 3 'photo_archive'/'document_archive'/'literature_quote'/'illustration_diagram' scenes (got {archive_photo_count})."
            )
        if lit_count < 1:
            errors.append("Must include at least 1 'literature_quote' scene with 'literature_card'.")
        if len(map_styles) < 3:
            errors.append(
                f"Must use at least 3 distinct map_style values across scenes (got {sorted(map_styles)})."
            )
        if len(visual_types) < 5:
            errors.append(
                f"Must use at least 5 distinct visual_type values across scenes (got {sorted(visual_types)})."
            )

    return errors


def run_script_stage(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    duration_minutes: float | None = None,
    agy_runner: AgyRunner | None = None,
) -> dict[str, Any]:
    """Generate and validate 02_script.json from 01_plan.json."""
    if not run_paths.plan_file.exists():
        raise FileNotFoundError(f"01_plan.json not found in {run_paths.root}. Run 'plan' stage first.")

    plan_text = run_paths.plan_file.read_text(encoding="utf-8")
    style_ref = cfg.resolve_path(cfg.prompts["style_reference"]).read_text(encoding="utf-8")
    planning = cfg.planning

    target_minutes = float(duration_minutes or planning.get("target_duration_minutes", 12))
    min_minutes = float(planning.get("min_duration_minutes", 8))
    max_minutes = float(planning.get("max_duration_minutes", 19.5))
    if target_minutes < min_minutes:
        min_minutes = max(1.0, target_minutes * 0.8)

    chars_per_min = float(planning.get("estimated_chars_per_minute", 300))
    min_narration_chars = int(min_minutes * chars_per_min)
    target_narration_chars = int(target_minutes * chars_per_min)
    max_narration_chars = int(max_minutes * chars_per_min)

    min_scenes = int(planning.get("min_scenes", 22)) if target_minutes >= 8 else max(4, int(target_minutes * 2.2))
    max_scenes = int(planning.get("max_scenes", 36))

    prompt_text = render_prompt_template(
        cfg.resolve_path(cfg.prompts["script"]),
        {
            "style_reference": style_ref,
            "plan_json": plan_text,
            "target_duration_minutes": target_minutes,
            "min_duration_minutes": min_minutes,
            "max_duration_minutes": max_minutes,
            "chapter_count": int(planning.get("chapter_count", 5)),
            "min_scenes": min_scenes,
            "max_scenes": max_scenes,
            "min_narration_chars": min_narration_chars,
            "target_narration_chars": target_narration_chars,
            "max_narration_chars": max_narration_chars,
        },
    )

    enforce_gates = bool(planning.get("enforce_quality_gates", True))
    validator = (
        (lambda data: validate_script_quality(data, cfg, target_minutes))
        if enforce_gates
        else None
    )

    runner = agy_runner or AgyRunner(cfg)
    script_data = runner.run_json_prompt(
        stage="script",
        prompt_text=prompt_text,
        schema_path=cfg.resolve_path(cfg.schemas["script"]),
        logs_dir=run_paths.logs_dir,
        extra_validator=validator,
    )
    run_paths.script_file.write_text(
        json.dumps(script_data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    total_chars = sum(len((s.get("narration") or "").strip()) for s in script_data["scenes"])
    save_run_meta(
        run_paths,
        {
            "last_completed_stage": "script",
            "scene_count": len(script_data["scenes"]),
            "narration_chars": total_chars,
        },
    )
    return script_data
