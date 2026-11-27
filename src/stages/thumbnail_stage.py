"""Thumbnail stage: generate high-CTR 1280x720 YouTube documentary thumbnail via Remotion Still."""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from src.agy_runner import AgyExecutionError, AgyRunner
from src.assets.japan_geo import get_prefecture_record, project_to_canvas
from src.assets.youtube_metadata import write_youtube_metadata_outputs
from src.config import PipelineConfig, resolve_browser_executable, resolve_ffmpeg_executables
from src.prompt_loader import render_prompt_template
from src.run_manager import RunPaths, save_run_meta
from src.schema_validator import validate_json
from src.stages.render_stage import _resolve_remotion_cli, stage_assets_for_remotion

MAP_VISUAL_PRIORITY = {
    "map_hydrology": 10,
    "map_vector_compare": 9,
    "map_coastline_glow": 9,
    "earth_3d": 8,
    "map_elevation": 7,
    "map_route": 6,
    "map_aerial": 6,
    "map_historical_compare": 5,
    "terrain_profile": 5,
    "map_standard": 4,
    "map_choropleth": 4,
}


def validate_thumbnail_spec(spec: dict[str, Any], max_total_chars: int = 24) -> list[str]:
    """Verify thumbnail copy length and non-empty fields for mobile-first legibility."""
    errors: list[str] = []
    top_hook = (spec.get("top_hook") or "").strip()
    bottom_impact = (spec.get("bottom_impact") or "").strip()
    if not top_hook:
        errors.append("top_hook must be non-empty.")
    if not bottom_impact:
        errors.append("bottom_impact must be non-empty.")
    total = len(top_hook) + len(bottom_impact)
    if total > max_total_chars:
        errors.append(
            f"Combined length of top_hook + bottom_impact is {total} chars (> {max_total_chars}); shorten for thumbnail legibility."
        )
    if not (spec.get("selected_scene_id") or "").strip():
        errors.append("selected_scene_id must be non-empty.")
    return errors


def _pick_best_map_scene(
    script_data: dict[str, Any],
    map_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    scenes = script_data.get("scenes", [])
    if not scenes:
        return {}
    geo_scenes = (map_data or {}).get("scenes", {})

    def _score(sc: dict[str, Any]) -> tuple[int, int]:
        sid = sc.get("scene_id", "")
        vtype = sc.get("visual_type", "")
        base = MAP_VISUAL_PRIORITY.get(vtype, 1)
        g = geo_scenes.get(sid, {})
        has_backdrop = 1 if (g.get("backdrop_path") or g.get("earth_texture_path")) else 0
        has_vec = 1 if (g.get("routes") or g.get("regions")) else 0
        return (base + has_backdrop * 2 + has_vec, 1 if sc.get("chapter_no") == 0 else 0)

    return max(scenes, key=_score)


def _infer_visual_style(scene: dict[str, Any], theme: dict[str, Any] | None = None) -> str:
    vtype = scene.get("visual_type", "")
    core_q = str((theme or {}).get("core_question") or "")
    title = str((theme or {}).get("title") or "")
    if vtype == "map_hydrology":
        return "hydrology"
    if vtype == "map_vector_compare":
        return "vector_arrow"
    if vtype == "map_coastline_glow":
        return "coastline_glow"
    if vtype == "map_choropleth" or "比較" in core_q or "家賃" in title or "格差" in title:
        return "illustrated_compare"
    if vtype in {"map_elevation", "map_route", "map_standard"}:
        return "illustrated_map"
    routes = scene.get("visual_spec", {}).get("routes") or []
    if any(r.get("kind") in {"river", "diversion"} for r in routes):
        return "hydrology"
    if any(r.get("kind") == "vector_arrow" for r in routes):
        return "vector_arrow"
    if any(r.get("kind") == "coastline" for r in routes):
        return "coastline_glow"
    return "satellite_hook"


def _clean_ja_phrase(text: str, max_len: int) -> str:
    clean = (text or "").strip()
    if len(clean) <= max_len:
        return clean
    # Prefer breaking cleanly at a Japanese particle or separator instead of mid-word
    for sep in ("・", "、", " "):
        if sep in clean:
            head = clean.split(sep, 1)[0].strip()
            if 3 <= len(head) <= max_len:
                return head
    for idx in range(max_len, max(3, max_len // 2) - 1, -1):
        if clean[idx - 1] in {"に", "で", "の", "が", "は", "を", "と", "へ", "た"}:
            return clean[:idx]
    return clean[:max_len]


def build_fallback_thumbnail_spec(
    plan_data: dict[str, Any] | None,
    script_data: dict[str, Any],
    map_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a crisp deterministic high-CTR thumbnail spec without external LLM calls."""
    theme = (plan_data or {}).get("theme", {})
    title = str(theme.get("title") or script_data.get("video_title") or "土地の理由").strip()
    target_place = str(theme.get("target_place") or script_data.get("target_place") or "").strip()

    best_scene = _pick_best_map_scene(script_data, map_data)
    vspec = best_scene.get("visual_spec", {})
    callout_val = str(vspec.get("callout_value") or "").strip()

    # Split title cleanly around '？' / '?' / space when possible
    parts = [p.strip() for p in re.split(r"[？?\s]+", title) if p.strip()]
    has_q = "？" in title or "?" in title or title.startswith("なぜ")
    if len(parts) >= 2:
        q_part = parts[0]
        sub_part = parts[1]
        # Check if question ends with a big stat/number (e.g. "なぜ海面より低い湿地に77万人")
        num_tail = re.search(r"([0-9０-９.,]+(?:万人|億人|千人|人|km²|km|m|年|%|倍))$", q_part)
        if num_tail and len(q_part) > 11:
            premise = q_part[: num_tail.start()].strip()
            top_hook = _clean_ja_phrase(premise, 11)
            stat = num_tail.group(1)
            short_place = target_place.rstrip("市町村区")
            candidate_bottom = f"{stat}の{short_place}" if short_place else f"{stat}の理由"
            bottom_impact = candidate_bottom if len(candidate_bottom) <= 11 else stat
        elif len(sub_part) <= 12 and len(_clean_ja_phrase(q_part, 10)) + len(sub_part) <= 22:
            top_hook = _clean_ja_phrase(q_part, 10)
            bottom_impact = sub_part
            has_q = False
        else:
            top_hook = _clean_ja_phrase(q_part, 11)
            bottom_impact = _clean_ja_phrase(sub_part, 22 - len(top_hook))
            has_q = False
    else:
        top_hook = _clean_ja_phrase(f"なぜ{target_place or 'この土地'}に", 11)
        bottom_impact = _clean_ja_phrase(callout_val or title, 22 - len(top_hook))

    num_match = re.search(r"[0-9０-９.,万億千百kmｍ%％\-－]+", bottom_impact)
    emphasis = num_match.group(0) if num_match else ""
    badge = callout_val[:8] if callout_val else (target_place[:6] or "徹底解説")

    return {
        "top_hook": top_hook,
        "bottom_impact": bottom_impact,
        "emphasis_word": emphasis,
        "badge_text": badge,
        "question_mark_accent": has_q,
        "selected_scene_id": str(best_scene.get("scene_id") or "s01"),
        "visual_style": _infer_visual_style(best_scene, theme),
        "color_scheme": "yellow_red",
        "map_callout": str(vspec.get("highlight_region_name") or target_place or "")[:10],
        "text_layout": "auto",
    }


def _summarize_scenes_for_prompt(script_data: dict[str, Any]) -> str:
    rows: list[str] = []
    for sc in script_data.get("scenes", []):
        vspec = sc.get("visual_spec", {})
        rows.append(
            f"- {sc.get('scene_id')} [{sc.get('visual_type')}, map_style={vspec.get('map_style')}]: "
            f"headline={vspec.get('headline', '')} / callout={vspec.get('callout_value', '')} / region={vspec.get('highlight_region_name', '')}"
        )
    return "\n".join(rows[:36])


def generate_thumbnail_spec(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    *,
    offline: bool = False,
    force: bool = False,
    agy_runner: AgyRunner | None = None,
) -> dict[str, Any]:
    """Generate (or reuse) 06_thumbnail.json using agy, with deterministic offline fallback."""
    if not run_paths.script_file.exists():
        raise FileNotFoundError(f"02_script.json not found in {run_paths.root}. Run 'script' stage first.")

    schema_rel = cfg.schemas.get("thumbnail", "schemas/thumbnail.schema.json")
    schema_path = cfg.resolve_path(schema_rel)

    if run_paths.thumbnail_spec_file.exists() and not force:
        existing = json.loads(run_paths.thumbnail_spec_file.read_text(encoding="utf-8"))
        if not validate_json(existing, schema_path):
            return existing

    plan_data = (
        json.loads(run_paths.plan_file.read_text(encoding="utf-8"))
        if run_paths.plan_file.exists()
        else None
    )
    script_data = json.loads(run_paths.script_file.read_text(encoding="utf-8"))
    map_data = (
        json.loads(run_paths.map_data_file.read_text(encoding="utf-8"))
        if run_paths.map_data_file.exists()
        else None
    )

    thumb_cfg = cfg.raw.get("thumbnail", {}) if isinstance(cfg.raw, dict) else {}
    max_chars = int(thumb_cfg.get("max_total_chars", 22))
    prompt_rel = cfg.prompts.get("thumbnail", "prompts/thumbnail.md")
    prompt_path = cfg.resolve_path(prompt_rel)

    spec: dict[str, Any] | None = None
    if not offline and prompt_path.exists():
        plan_json_text = json.dumps(plan_data or {}, ensure_ascii=False, indent=2)
        scenes_summary = _summarize_scenes_for_prompt(script_data)
        prompt_text = render_prompt_template(
            prompt_path,
            {
                "plan_json": plan_json_text,
                "scenes_summary": scenes_summary,
            },
        )
        runner = agy_runner or AgyRunner(cfg)
        try:
            spec = runner.run_json_prompt(
                stage="thumbnail",
                prompt_text=prompt_text,
                schema_path=schema_path,
                logs_dir=run_paths.logs_dir,
                extra_validator=lambda d: validate_thumbnail_spec(d, max_total_chars=max_chars + 2),
            )
        except (AgyExecutionError, FileNotFoundError):
            spec = None

    if spec is None:
        spec = build_fallback_thumbnail_spec(plan_data, script_data, map_data)

    # Ensure selected_scene_id actually exists in script scenes
    valid_ids = {sc.get("scene_id") for sc in script_data.get("scenes", [])}
    if spec.get("selected_scene_id") not in valid_ids and script_data.get("scenes"):
        spec["selected_scene_id"] = _pick_best_map_scene(script_data, map_data).get("scene_id", "s01")

    run_paths.thumbnail_spec_file.write_text(
        json.dumps(spec, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return spec


def render_thumbnail_still(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    thumbnail_spec: dict[str, Any],
    *,
    use_managed_browser: bool | None = None,
) -> Path:
    """Render 1280x720 PNG thumbnail via `remotion still ThumbnailComposition`."""
    for required in (run_paths.script_file, run_paths.map_data_file):
        if not required.exists():
            raise FileNotFoundError(
                f"Required input '{required.name}' missing in {run_paths.root}. Run earlier stages first."
            )

    remotion_dir = cfg.resolve_path(cfg.video.get("remotion_dir", "remotion"))
    if not (remotion_dir / "node_modules").exists():
        raise RuntimeError(
            f"Remotion dependencies are not installed in {remotion_dir}. Run `npm install` in {remotion_dir}."
        )

    # Ensure assets are staged for staticFile()
    staging_dir = remotion_dir / "public" / "run_assets"
    if not (staging_dir / "04_assets" / "map_data.json").exists():
        stage_assets_for_remotion(run_paths, remotion_dir)

    script_data = json.loads(run_paths.script_file.read_text(encoding="utf-8"))
    map_data = json.loads(run_paths.map_data_file.read_text(encoding="utf-8"))
    scenes_by_id = {sc.get("scene_id"): sc for sc in script_data.get("scenes", [])}
    sel_id = thumbnail_spec.get("selected_scene_id", "")
    sel_scene = scenes_by_id.get(sel_id) or _pick_best_map_scene(script_data, map_data)
    sel_geo = map_data.get("scenes", {}).get(sel_scene.get("scene_id", ""))

    # Resolve a bright relief backdrop (strictly prefer relief > shaded_relief_hydro > pale) & region polygon fallback
    fallback_relief = ""
    for pref_style in ("relief", "shaded_relief_hydro", "hillshade", "pale"):
        for sc_geo in map_data.get("scenes", {}).values():
            if isinstance(sc_geo, dict) and sc_geo.get("map_style") == pref_style and sc_geo.get("backdrop_path"):
                fallback_relief = str(sc_geo["backdrop_path"])
                break
        if fallback_relief:
            break

    target_region_polys: list[list[list[float]]] = []
    if sel_geo and not sel_geo.get("regions"):
        view = sel_geo.get("map_view") or {}
        eff_z = sel_geo.get("effective_zoom") or view.get("zoom")
        if eff_z and "lat" in view and "lon" in view:
            candidates = [
                script_data.get("target_place", ""),
                sel_scene.get("visual_spec", {}).get("highlight_region_name", ""),
            ]
            for cand in candidates:
                pref = get_prefecture_record(str(cand))
                if pref:
                    for ring in pref.get("polygons", []):
                        xy_ring = [
                            list(project_to_canvas(float(lat), float(lon), float(view["lat"]), float(view["lon"]), float(eff_z), 1920, 1080))
                            for lat, lon in ring
                        ]
                        if len(xy_ring) >= 4:
                            target_region_polys.append(xy_ring)
                    break

    props_payload = {
        "spec": thumbnail_spec,
        "scene": sel_scene,
        "sceneGeo": sel_geo,
        "backdropFallback": map_data.get("gsi_backdrop", ""),
        "fallbackReliefBackdrop": fallback_relief,
        "targetRegionPolygons": target_region_polys,
        "videoTitle": script_data.get("video_title", ""),
        "targetPlace": script_data.get("target_place", ""),
        "assetBase": "run_assets",
    }
    props_file = run_paths.logs_dir / "thumbnail_props.json"
    props_file.write_text(json.dumps(props_payload, ensure_ascii=False), encoding="utf-8")

    run_paths.out_dir.mkdir(parents=True, exist_ok=True)
    thumb_cfg = cfg.raw.get("thumbnail", {}) if isinstance(cfg.raw, dict) else {}
    comp_id = str(thumb_cfg.get("composition_id", "ThumbnailComposition"))
    managed_browser = (
        use_managed_browser
        if use_managed_browser is not None
        else (os.environ.get("REMOTION_USE_MANAGED_BROWSER", "") == "1")
    )

    cmd = [
        *_resolve_remotion_cli(remotion_dir),
        "still",
        "src/index.ts",
        comp_id,
        str(run_paths.thumbnail_file),
        f"--props={props_file}",
        "--log=info",
    ]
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
        timeout=300,
        check=False,
    )
    (run_paths.logs_dir / "thumbnail_render.log").write_text(
        f"CMD: {' '.join(cmd)}\nRETURN: {proc.returncode}\n\n=== STDOUT ===\n{proc.stdout}\n\n=== STDERR ===\n{proc.stderr}\n",
        encoding="utf-8",
    )

    if proc.returncode != 0 or not run_paths.thumbnail_file.exists():
        raise RuntimeError(
            f"Remotion thumbnail still failed (code={proc.returncode}). Check {run_paths.logs_dir / 'thumbnail_render.log'}"
        )
    return run_paths.thumbnail_file


def run_thumbnail_stage(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    *,
    offline: bool = False,
    force_spec: bool = False,
    use_managed_browser: bool | None = None,
    agy_runner: AgyRunner | None = None,
) -> Path:
    """Generate thumbnail spec (06_thumbnail.json) and render out/thumbnail.png."""
    spec = generate_thumbnail_spec(
        cfg,
        run_paths,
        offline=offline,
        force=force_spec,
        agy_runner=agy_runner,
    )
    out_path = render_thumbnail_still(
        cfg,
        run_paths,
        spec,
        use_managed_browser=use_managed_browser,
    )
    write_youtube_metadata_outputs(cfg, run_paths, thumbnail_spec=spec)
    save_run_meta(
        run_paths,
        {
            "thumbnail_spec_file": str(run_paths.thumbnail_spec_file),
            "thumbnail_file": str(out_path),
            "thumbnail_size_bytes": out_path.stat().st_size,
            "youtube_metadata_file": str(run_paths.youtube_metadata_file),
        },
    )
    return out_path
