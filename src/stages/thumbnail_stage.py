"""Thumbnail stage: generate high-CTR 1280x720 YouTube documentary thumbnail via Remotion Still."""

from __future__ import annotations

from collections import deque
import copy
import json
import math
import os
import re
import subprocess
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from src.agy_runner import AgyExecutionError, AgyRunner
from src.assets.gsi_tiles import _assemble_mosaic_rgba, fetch_gsi_tile_mosaic, get_layer_spec
from src.assets.japan_geo import (
    canvas_bbox_latlon,
    douglas_peucker_xy,
    get_prefecture_record,
    latlon_to_world_pixel,
    load_japan_prefectures,
    project_to_canvas,
)
from src.assets.night_lights import load_japan_cities, lookup_city
from src.assets.vector_fetcher import geocode_japan_place, resolve_region_polygons
from src.assets.youtube_metadata import write_youtube_metadata_outputs
from src.config import PipelineConfig, resolve_browser_executable, resolve_ffmpeg_executables
from src.prompt_loader import render_prompt_template
from src.run_manager import RunPaths, save_run_meta
from src.schema_validator import validate_json
from src.stages.render_stage import _resolve_remotion_cli, stage_assets_for_remotion

MAP_VISUAL_PRIORITY = {
    "map_elevation": 10,
    "map_route": 9,
    "map_hydrology": 9,
    "map_standard": 8,
    "map_choropleth": 8,
    "map_vector_compare": 7,
    "earth_3d": 6,
    "map_aerial": 5,
    "map_coastline_glow": 5,
    "terrain_profile": 5,
    "map_historical_compare": 4,
}

DARK_SATELLITE_STYLES = {
    "satellite_hook",
    "satellite_callout",
    "coastline_glow",
    "vector_arrow",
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


def _is_compare_theme(
    scene: dict[str, Any],
    theme: dict[str, Any] | None = None,
    plan_data: dict[str, Any] | None = None,
    script_data: dict[str, Any] | None = None,
) -> bool:
    vtype = scene.get("visual_type", "")
    theme_obj = theme if theme is not None else ((plan_data or {}).get("theme") or {})
    fmt = str(theme_obj.get("format_type") or (script_data or {}).get("format_type") or "")
    if fmt in {"multi_city_list", "versus_compare"}:
        return True
    blob = " ".join(
        [
            str(theme_obj.get("title") or ""),
            str(theme_obj.get("core_question") or ""),
            str((script_data or {}).get("video_title") or ""),
        ]
    )
    if vtype == "map_choropleth" or re.search(r"([0-9０-９]+選|ランキング|比較|対決|格差|家賃|vs|VS|一番|なぜ.*より)", blob):
        return True
    return False


def _infer_visual_style(
    scene: dict[str, Any],
    theme: dict[str, Any] | None = None,
    plan_data: dict[str, Any] | None = None,
    script_data: dict[str, Any] | None = None,
    default_style: str = "illustrated_map",
) -> str:
    if _is_compare_theme(scene, theme, plan_data, script_data):
        return "illustrated_compare"
    if default_style in {"illustrated_map", "illustrated_compare", "banner_impact"}:
        return default_style
    return "illustrated_map"


def _build_illustration_elements(
    *,
    style: str,
    theme: dict[str, Any],
    script_data: dict[str, Any],
    best_scene: dict[str, Any],
    target_place: str,
    callout_val: str,
) -> dict[str, Any]:
    vspec = best_scene.get("visual_spec", {})
    routes = vspec.get("routes") or []
    markers = vspec.get("markers") or []
    featured = [str(p).strip() for p in (theme.get("featured_places") or script_data.get("featured_places") or []) if str(p).strip()]
    title_blob = str(theme.get("title") or script_data.get("video_title") or "")
    region_hl = str(vspec.get("highlight_region_name") or target_place or (featured[0] if featured else "")).strip()

    has_rail_or_route = any(r.get("kind") in {"rail", "river", "diversion", "road", "sea"} for r in routes)
    is_urban_pop = any(k in title_blob for k in ("万人", "大都市", "集中", "一極", "人口"))

    if style == "illustrated_compare":
        motif = "compare_buildings"
    elif has_rail_or_route:
        motif = "transit_arrow"
    elif is_urban_pop:
        motif = "city_skyscrapers"
    else:
        motif = "region_highlight"

    neighbor_labels: list[str] = []
    seen_nb = {target_place.rstrip("市町村区")}
    for name_cand in [*featured, *(str(m.get("name") or "") for m in markers)]:
        short = re.split(r"[（(・\s]", name_cand, maxsplit=1)[0].strip()
        if not short or short.rstrip("市町村区") in seen_nb:
            continue
        seen_nb.add(short.rstrip("市町村区"))
        neighbor_labels.append(short[:8])
        if len(neighbor_labels) >= 3:
            break

    route_badge = ""
    for r in routes:
        lbl = str(r.get("label") or "").strip()
        if lbl and r.get("kind") != "coastline":
            route_badge = lbl[:10]
            break

    compare_items: list[dict[str, Any]] = []
    if motif == "compare_buildings":
        primary_label = (featured[0] if featured else target_place or "中心地")[:8]
        secondary_label = (featured[1] if len(featured) > 1 else (neighbor_labels[0] if neighbor_labels else "周辺地域"))[:8]
        compare_items = [
            {
                "label": primary_label,
                "tag_text": callout_val[:6] if callout_val else "¥？",
                "scale": "large",
                "icon": "port" if "港" in title_blob else ("train" if has_rail_or_route else "skyscraper"),
                "position": "left",
                "highlight": True,
            },
            {
                "label": secondary_label,
                "tag_text": "比較",
                "scale": "small",
                "icon": "house" if "家賃" in title_blob else "building",
                "position": "right",
                "highlight": False,
            },
        ]

    out: dict[str, Any] = {
        "motif": motif,
        "highlight_region_name": region_hl,
        "pointer_arrow": motif not in {"compare_buildings", "bullseye_pins"},
        "neighbor_labels": neighbor_labels,
    }
    if route_badge:
        out["route_badge"] = route_badge
    if compare_items:
        out["compare_items"] = compare_items
    return out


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
    title = str(theme.get("title") or script_data.get("video_title") or "日本の地理と歴史").strip()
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
    list_badge_match = re.search(r"([0-9０-９]+選)", title)
    badge = (
        list_badge_match.group(1)
        if list_badge_match
        else (callout_val[:8] if callout_val else (target_place[:6] or "図解"))
    )
    inferred_style = _infer_visual_style(best_scene, theme, plan_data, script_data)
    ill_elements = _build_illustration_elements(
        style=inferred_style,
        theme=theme,
        script_data=script_data,
        best_scene=best_scene,
        target_place=target_place,
        callout_val=callout_val,
    )

    return {
        "top_hook": top_hook,
        "bottom_impact": bottom_impact,
        "emphasis_word": emphasis,
        "badge_text": badge,
        "question_mark_accent": has_q,
        "selected_scene_id": str(best_scene.get("scene_id") or "s01"),
        "visual_style": inferred_style,
        "color_scheme": "yellow_red",
        "map_callout": str(vspec.get("highlight_region_name") or target_place or "")[:10],
        "text_layout": "outlined",
        "illustration_elements": ill_elements,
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

    prefer_illustrated = bool(thumb_cfg.get("prefer_illustrated", True))
    allow_satellite = bool(thumb_cfg.get("allow_satellite_styles", False))
    if prefer_illustrated and not allow_satellite:
        scenes_by_id = {sc.get("scene_id"): sc for sc in script_data.get("scenes", [])}
        sel_sc = scenes_by_id.get(spec.get("selected_scene_id", "")) or _pick_best_map_scene(script_data, map_data)
        theme_obj = (plan_data or {}).get("theme", {})
        cur_style = str(spec.get("visual_style") or "")
        if cur_style in DARK_SATELLITE_STYLES or cur_style not in {"illustrated_map", "illustrated_compare", "banner_impact"}:
            has_cmp = bool((spec.get("illustration_elements") or {}).get("compare_items"))
            spec["visual_style"] = (
                "illustrated_compare"
                if (has_cmp or _is_compare_theme(sel_sc, theme_obj, plan_data, script_data))
                else str(thumb_cfg.get("default_style") or "illustrated_map")
            )
        if spec.get("visual_style") in {"illustrated_map", "illustrated_compare"} and not spec.get("illustration_elements"):
            spec["illustration_elements"] = _build_illustration_elements(
                style=spec["visual_style"],
                theme=theme_obj,
                script_data=script_data,
                best_scene=sel_sc,
                target_place=str(theme_obj.get("target_place") or script_data.get("target_place") or ""),
                callout_val=str(sel_sc.get("visual_spec", {}).get("callout_value") or ""),
            )

    run_paths.thumbnail_spec_file.write_text(
        json.dumps(spec, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return spec


def _resolve_place_latlon(
    name: str,
    *,
    script_data: dict[str, Any],
    geocoding_url: str,
    cache_dir: Path | None,
    enable_network: bool,
) -> tuple[float, float] | None:
    """Resolve a place, city, or local landmark to (lat, lon) using markers, city DB, pref DB, and GSI."""
    clean = " ".join((name or "").split()).strip()
    if not clean:
        return None
    base_clean = re.split(r"[（(\[【・\s]", clean, maxsplit=1)[0].strip()

    # 1. Scene markers across script (most accurate for sub-city landmarks)
    for sc in script_data.get("scenes", []):
        for mk in sc.get("visual_spec", {}).get("markers") or []:
            mname = str(mk.get("name") or "").strip()
            if not mname:
                continue
            if clean == mname or (base_clean and (base_clean == mname or base_clean in mname or mname in base_clean)):
                if "lat" in mk and "lon" in mk:
                    return float(mk["lat"]), float(mk["lon"])

    # 2. Bundled 2020 Census cities dataset
    for q in (clean, base_clean):
        hit = lookup_city(q)
        if hit is not None:
            return float(hit["lat"]), float(hit["lon"])

    # 3. Prefecture centroids (skip when clean explicitly names a ward/town/city unless prefecture)
    is_muni = (base_clean or clean).endswith(("市", "区", "町", "村")) and (base_clean or clean) not in {
        "東京都",
        "北海道",
        "京都府",
        "大阪府",
    }
    if not is_muni:
        pref = get_prefecture_record(base_clean or clean)
        if pref and pref.get("centroid"):
            return float(pref["centroid"][0]), float(pref["centroid"][1])

    # 4. Cached GSI AddressSearch geocoder
    if enable_network:
        for q in (clean, base_clean):
            hit_ll = geocode_japan_place(q, geocoding_url=geocoding_url, cache_dir=cache_dir)
            if hit_ll is not None:
                return hit_ll
    return None


def _reproject_scene_geo(
    sel_geo: dict[str, Any] | None,
    view_lat: float,
    view_lon: float,
    view_zoom: float,
    width: int = 1920,
    height: int = 1080,
) -> dict[str, Any] | None:
    """Re-project markers, routes, and regions onto the unified thumbnail map viewport."""
    if not sel_geo:
        return None
    orig_view = sel_geo.get("map_view") or {}
    orig_z = sel_geo.get("effective_zoom") or orig_view.get("zoom")
    if (
        orig_view
        and abs(float(orig_view.get("lat", view_lat)) - view_lat) < 1e-4
        and abs(float(orig_view.get("lon", view_lon)) - view_lon) < 1e-4
        and orig_z is not None
        and abs(float(orig_z) - float(view_zoom)) < 1e-4
    ):
        return sel_geo

    out = copy.deepcopy(sel_geo)
    out["map_view"] = {**(orig_view or {}), "lat": view_lat, "lon": view_lon, "zoom": int(round(view_zoom))}
    out["effective_zoom"] = view_zoom

    for mk in out.get("markers", []):
        if "lat" in mk and "lon" in mk:
            px, py = project_to_canvas(float(mk["lat"]), float(mk["lon"]), view_lat, view_lon, view_zoom, width, height)
            mk["x"] = px
            mk["y"] = py

    for rt in out.get("routes", []):
        for pt in rt.get("points", []):
            if "lat" in pt and "lon" in pt:
                px, py = project_to_canvas(float(pt["lat"]), float(pt["lon"]), view_lat, view_lon, view_zoom, width, height)
                pt["x"] = px
                pt["y"] = py
        for sub in rt.get("sub_paths", []):
            for pt in sub:
                if "lat" in pt and "lon" in pt:
                    px, py = project_to_canvas(float(pt["lat"]), float(pt["lon"]), view_lat, view_lon, view_zoom, width, height)
                    pt["x"] = px
                    pt["y"] = py

    return out


def build_thumbnail_props(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    thumbnail_spec: dict[str, Any],
    *,
    enable_network: bool = True,
) -> dict[str, Any]:
    """Assemble pixel-aligned ThumbnailProps so backdrop, region polygons, buildings, and labels share one projection."""
    script_data = json.loads(run_paths.script_file.read_text(encoding="utf-8"))
    map_data = json.loads(run_paths.map_data_file.read_text(encoding="utf-8"))
    scenes_by_id = {sc.get("scene_id"): sc for sc in script_data.get("scenes", [])}
    sel_id = thumbnail_spec.get("selected_scene_id", "")
    sel_scene = scenes_by_id.get(sel_id) or _pick_best_map_scene(script_data, map_data)
    sel_geo = map_data.get("scenes", {}).get(sel_scene.get("scene_id", ""))

    style = str(thumbnail_spec.get("visual_style") or "illustrated_map")
    is_illustrated = style in {"illustrated_map", "illustrated_compare"}
    ill_spec = thumbnail_spec.get("illustration_elements") if isinstance(thumbnail_spec.get("illustration_elements"), dict) else {}
    motif = str(
        ill_spec.get("motif")
        or ("compare_buildings" if style == "illustrated_compare" else "region_highlight" if style == "illustrated_map" else "none")
    )

    gsi_cfg = cfg.assets.get("gsi", {}) if isinstance(cfg.assets, dict) else {}
    geocoding_url = str(gsi_cfg.get("geocoding_url") or "https://msearch.gsi.go.jp/address-search/AddressSearch")
    tile_url_tpl = str(gsi_cfg.get("tile_url_template") or "https://cyberjapandata.gsi.go.jp/xyz/{layer}/{z}/{x}/{y}.{ext}")
    tile_cache_dir = Path(gsi_cfg["tile_cache_dir"]) if gsi_cfg.get("tile_cache_dir") else None
    vector_cache_dir = Path(gsi_cfg["vector_cache_dir"]) if gsi_cfg.get("vector_cache_dir") else Path("runs/.vector_cache")

    target_place = str(script_data.get("target_place") or "").strip()
    region_name = str(
        ill_spec.get("highlight_region_name")
        or target_place
        or sel_scene.get("visual_spec", {}).get("highlight_region_name")
        or ""
    ).strip()

    # Resolve primary focus coordinates (real city / landmark)
    focus_ll = _resolve_place_latlon(
        target_place or region_name,
        script_data=script_data,
        geocoding_url=geocoding_url,
        cache_dir=vector_cache_dir,
        enable_network=enable_network,
    )
    if focus_ll is None and sel_geo and sel_geo.get("markers"):
        m0 = sel_geo["markers"][0]
        focus_ll = (float(m0["lat"]), float(m0["lon"]))
    if focus_ll is None:
        mc = map_data.get("map_center", {"lat": 35.68, "lon": 139.69})
        focus_ll = (float(mc["lat"]), float(mc["lon"]))

    # Pre-resolve neighbor labels so regional framing covers target + neighbors cleanly
    raw_neighbors = [str(n).strip() for n in (ill_spec.get("neighbor_labels") or []) if str(n).strip()]
    resolved_neighbors: list[tuple[str, float, float, int | None]] = []
    for nb_name in raw_neighbors[:4]:
        nb_ll = _resolve_place_latlon(
            nb_name,
            script_data=script_data,
            geocoding_url=geocoding_url,
            cache_dir=vector_cache_dir,
            enable_network=enable_network,
        )
        if nb_ll is not None:
            hit_c = lookup_city(nb_name)
            pop_val = int(hit_c["pop"]) if hit_c and "pop" in hit_c else None
            resolved_neighbors.append((nb_name, nb_ll[0], nb_ll[1], pop_val))

    # Pre-resolve explicit compare_items locations too BEFORE framing viewport
    raw_compare = [c for c in (ill_spec.get("compare_items") or []) if isinstance(c, dict)]
    resolved_compare_coords: list[tuple[dict[str, Any], float, float]] = []
    markers_pool = (sel_geo or {}).get("markers") or []
    for idx, item in enumerate(raw_compare):
        c_lat = item.get("lat")
        c_lon = item.get("lon")
        if c_lat is None or c_lon is None:
            resolved_ll = _resolve_place_latlon(
                str(item.get("label") or ""),
                script_data=script_data,
                geocoding_url=geocoding_url,
                cache_dir=vector_cache_dir,
                enable_network=enable_network,
            )
            if resolved_ll is not None:
                c_lat, c_lon = resolved_ll
            elif idx < len(markers_pool):
                c_lat = float(markers_pool[idx]["lat"])
                c_lon = float(markers_pool[idx]["lon"])
            else:
                c_lat = focus_ll[0] + (0.008 if idx == 1 else -0.008)
                c_lon = focus_ll[1] + (0.012 if idx == 1 else -0.012)
        resolved_compare_coords.append((item, float(c_lat), float(c_lon)))

    # Determine authoritative thumbnail viewport (lat, lon, zoom)
    orig_view = (sel_geo or {}).get("map_view") or map_data.get("map_center") or {"lat": focus_ll[0], "lon": focus_ll[1], "zoom": 10}
    view_lat = float(orig_view.get("lat", focus_ll[0]))
    view_lon = float(orig_view.get("lon", focus_ll[1]))
    view_zoom = int((sel_geo or {}).get("effective_zoom") or orig_view.get("zoom", 10))

    # Smart framing for compare_buildings: center both cities in lower-center zone with wide left/right margins
    if is_illustrated and motif == "compare_buildings" and len(resolved_compare_coords) >= 2:
        pts_cmp = [(lat, lon) for _, lat, lon in resolved_compare_coords[:2]]
        min_lat = min(p[0] for p in pts_cmp)
        max_lat = max(p[0] for p in pts_cmp)
        min_lon = min(p[1] for p in pts_cmp)
        max_lon = max(p[1] for p in pts_cmp)
        c_lon = (min_lon + max_lon) / 2.0
        c_lat = (min_lat + max_lat) / 2.0
        fit_z = 9
        for z_try in range(10, 5, -1):
            wx1, wy1 = latlon_to_world_pixel(max_lat, min_lon, z_try)
            wx2, wy2 = latlon_to_world_pixel(min_lat, max_lon, z_try)
            if (wx2 - wx1) <= 680 and (wy2 - wy1) <= 280:
                fit_z = z_try
                break
        view_zoom = fit_z
        view_lon = c_lon
        view_lat = _shift_center_lat_for_target_y(c_lat, view_zoom, desired_y=690.0)
    elif is_illustrated and motif == "city_skyscrapers" and (resolved_neighbors or view_zoom > 10):
        pts_for_frame = [focus_ll] + [(lat, lon) for _, lat, lon, _ in resolved_neighbors]
        if len(pts_for_frame) >= 2:
            min_lat = min(p[0] for p in pts_for_frame)
            max_lat = max(p[0] for p in pts_for_frame)
            min_lon = min(p[1] for p in pts_for_frame)
            max_lon = max(p[1] for p in pts_for_frame)
            c_lon = (min_lon + max_lon) / 2.0
            c_lat = (min_lat + max_lat) / 2.0
            fit_z = 10
            for z_try in range(11, 5, -1):
                wx1, wy1 = latlon_to_world_pixel(max_lat, min_lon, z_try)
                wx2, wy2 = latlon_to_world_pixel(min_lat, max_lon, z_try)
                if (wx2 - wx1) <= 1120 and (wy2 - wy1) <= 460:
                    fit_z = z_try
                    break
            view_zoom = min(10, fit_z)
            view_lon = c_lon
            view_lat = _shift_center_lat_for_target_y(c_lat, view_zoom, desired_y=640.0)
        elif view_zoom > 10:
            view_zoom = 10
            view_lat = _shift_center_lat_for_target_y(focus_ll[0], view_zoom, desired_y=660.0)
            view_lon = focus_ll[1]
    elif is_illustrated and motif in {"region_highlight", "transit_arrow"}:
        if view_zoom > 10:
            view_zoom = 10
        is_muni_target = bool(primary_reg_name_hint := (ill_spec.get("highlight_region_name") or target_place or "").strip()) and primary_reg_name_hint.endswith(("市", "区", "町", "村"))
        if motif == "region_highlight" and is_muni_target and view_zoom < 10:
            view_zoom = min(10, view_zoom + 1)
            view_lat = _shift_center_lat_for_target_y(focus_ll[0], view_zoom, desired_y=670.0)
            view_lon = focus_ll[1]
        else:
            _, cur_fy = project_to_canvas(focus_ll[0], focus_ll[1], view_lat, view_lon, view_zoom, 1920, 1080)
            if cur_fy < 540.0 or cur_fy > 840.0:
                view_lat = _shift_center_lat_for_target_y(focus_ll[0], view_zoom, desired_y=665.0)
                view_lon = focus_ll[1]

    # Resolve relief backdrop aligned to (view_lat, view_lon, view_zoom) for illustrated modes
    fallback_relief = ""
    backdrop_credit = ""
    if is_illustrated:
        # 1. Exact existing scene relief/shaded backdrop?
        for sc_geo in map_data.get("scenes", {}).values():
            if not isinstance(sc_geo, dict):
                continue
            sv = sc_geo.get("map_view") or {}
            sz = sc_geo.get("effective_zoom") or sv.get("zoom")
            if (
                sc_geo.get("map_style") in {"relief", "shaded_relief_hydro"}
                and sc_geo.get("backdrop_path")
                and abs(float(sv.get("lat", 0)) - view_lat) < 0.005
                and abs(float(sv.get("lon", 0)) - view_lon) < 0.005
                and sz == view_zoom
            ):
                fallback_relief = str(sc_geo["backdrop_path"])
                backdrop_credit = "地図: 国土地理院 地理院タイル（色別標高図）"
                break

        # 2. Fetch aligned relief mosaic if online
        if not fallback_relief and enable_network:
            safe_lat = f"{view_lat:.3f}".replace("-", "m").replace(".", "_")
            safe_lon = f"{view_lon:.3f}".replace("-", "m").replace(".", "_")
            rel_name = f"thumb_relief_z{view_zoom}_{safe_lat}_{safe_lon}.png"
            out_tex = run_paths.maps_dir / rel_name
            if out_tex.is_file() and out_tex.stat().st_size > 0:
                fallback_relief = f"04_assets/maps/{rel_name}"
                backdrop_credit = "地図: 国土地理院 地理院タイル（色別標高図）"
            else:
                spec_rel = get_layer_spec(gsi_cfg, "relief")
                ok, _ = fetch_gsi_tile_mosaic(
                    center_lat=view_lat,
                    center_lon=view_lon,
                    zoom=view_zoom,
                    layer="relief",
                    tile_url_template=tile_url_tpl,
                    output_path=out_tex,
                    width=1920,
                    height=1080,
                    timeout_sec=int(cfg.assets.get("request_timeout_sec", 20)),
                    ext=str(spec_rel.get("ext", "png")),
                    tile_cache_dir=tile_cache_dir,
                    min_coverage_ratio=0.05,
                )
                if ok:
                    fallback_relief = f"04_assets/maps/{rel_name}"
                    backdrop_credit = "地図: 国土地理院 地理院タイル（色別標高図）"

        # 3. Offline fallback: snap viewport AND backdrop together to existing BRIGHT relief/pale scene only
        if not fallback_relief:
            for pref_style in ("relief", "shaded_relief_hydro", "pale", "std"):
                for sc_geo in map_data.get("scenes", {}).values():
                    if isinstance(sc_geo, dict) and sc_geo.get("map_style") == pref_style and sc_geo.get("backdrop_path"):
                        fallback_relief = str(sc_geo["backdrop_path"])
                        sv = sc_geo.get("map_view") or {}
                        if "lat" in sv and "lon" in sv:
                            view_lat = float(sv["lat"])
                            view_lon = float(sv["lon"])
                            view_zoom = int(sc_geo.get("effective_zoom") or sv.get("zoom", view_zoom))
                        backdrop_credit = f"地図: 国土地理院 地理院タイル（{get_layer_spec(gsi_cfg, pref_style).get('label', pref_style)}）"
                        break
                if fallback_relief:
                    break

        # 4. Synthesize a vivid bright illustrated Japan map PNG when offline with no relief/pale tiles
        if not fallback_relief:
            safe_lat = f"{view_lat:.3f}".replace("-", "m").replace(".", "_")
            safe_lon = f"{view_lon:.3f}".replace("-", "m").replace(".", "_")
            bright_name = f"thumb_bright_fallback_z{view_zoom}_{safe_lat}_{safe_lon}.png"
            bright_path = run_paths.maps_dir / bright_name
            if _build_bright_illustrated_fallback_map(
                view_lat=view_lat,
                view_lon=view_lon,
                view_zoom=view_zoom,
                output_path=bright_path,
            ):
                fallback_relief = f"04_assets/maps/{bright_name}"
                backdrop_credit = "地図: Natural Earth 都道府県境界をもとに独自制作"

    aligned_geo = _reproject_scene_geo(sel_geo, view_lat, view_lon, view_zoom)
    if is_illustrated and aligned_geo:
        aligned_geo = copy.deepcopy(aligned_geo)
        # Never leak dark satellite / night-lights texture into bright illustrated thumbnails
        if aligned_geo.get("map_style") in {"satellite_dark", "night_lights", "earth_3d"}:
            aligned_geo["backdrop_path"] = ""
            aligned_geo["earth_texture_path"] = ""
        # Strip stray routes unless the thumbnail specifically depicts a transit/river route
        if motif != "transit_arrow":
            aligned_geo["routes"] = []
        else:
            aligned_geo["routes"] = [
                r for r in (aligned_geo.get("routes") or []) if r.get("kind") != "coastline"
            ][:1]
    if aligned_geo and not is_illustrated and not aligned_geo.get("backdrop_path") and aligned_geo.get("earth_texture_path"):
        safe_lat = f"{view_lat:.5f}".replace("-", "m").replace(".", "_")
        safe_lon = f"{view_lon:.5f}".replace("-", "m").replace(".", "_")
        thumb_bg_name = f"thumb_aerial_z{view_zoom}_{safe_lat}_{safe_lon}.png"
        thumb_bg_path = run_paths.maps_dir / thumb_bg_name
        if thumb_bg_path.is_file() and thumb_bg_path.stat().st_size > 0:
            aligned_geo = copy.deepcopy(aligned_geo)
            aligned_geo["backdrop_path"] = f"04_assets/maps/{thumb_bg_name}"
        elif enable_network:
            spec_photo = get_layer_spec(gsi_cfg, "seamlessphoto")
            photo_z = min(max(int(view_zoom), int(spec_photo.get("min_zoom", 8))), int(spec_photo.get("max_zoom", 17)))
            ok_bg, _ = fetch_gsi_tile_mosaic(
                center_lat=view_lat,
                center_lon=view_lon,
                zoom=photo_z,
                layer="seamlessphoto",
                tile_url_template=tile_url_tpl,
                output_path=thumb_bg_path,
                width=1920,
                height=1080,
                timeout_sec=int(cfg.assets.get("request_timeout_sec", 20)),
                ext=str(spec_photo.get("ext", "jpg")),
                tile_cache_dir=tile_cache_dir,
                min_coverage_ratio=0.05,
            )
            if ok_bg:
                aligned_geo = _reproject_scene_geo(sel_geo, view_lat, view_lon, photo_z) or copy.deepcopy(aligned_geo)
                aligned_geo["backdrop_path"] = f"04_assets/maps/{thumb_bg_name}"
                view_zoom = photo_z

    view_bbox = canvas_bbox_latlon(view_lat, view_lon, view_zoom, 1920, 1080, pad_px=120.0)

    # Project focus point
    fx, fy = project_to_canvas(focus_ll[0], focus_ll[1], view_lat, view_lon, view_zoom, 1920, 1080)
    target_focus_point = {"x": fx, "y": fy, "lat": focus_ll[0], "lon": focus_ll[1]}

    # Resolve & project primary + optional secondary municipality/region polygons (dissolved outer borders)
    raw_reg_tokens = [
        tok.strip()
        for tok in re.split(r"(?:[・、,/]|vs|VS)", region_name)
        if tok.strip()
    ]
    primary_reg_name = raw_reg_tokens[0] if raw_reg_tokens else region_name
    secondary_reg_name = raw_reg_tokens[1] if len(raw_reg_tokens) >= 2 else ""

    if motif == "compare_buildings" and resolved_compare_coords:
        cmp_names = [
            str(item.get("label") or "").strip()
            for item, _, _ in resolved_compare_coords[:2]
            if str(item.get("label") or "").strip()
        ]
        if cmp_names:
            primary_reg_name = cmp_names[0]
            if len(cmp_names) >= 2 and cmp_names[1] != primary_reg_name:
                secondary_reg_name = cmp_names[1]

    n03_dir = Path(gsi_cfg["municipality_geojson_dir"]) if gsi_cfg.get("municipality_geojson_dir") else (vector_cache_dir / "n03")
    n03_url_tpl = str(gsi_cfg.get("municipality_geojson_url_template") or "")

    def _resolve_projected_region(reg_label: str) -> tuple[list[list[list[float]]], str]:
        if not reg_label:
            return [], "none"
        rings_ll, src_tag = resolve_region_polygons(
            reg_label,
            view_bbox,
            enable_network=enable_network,
            cache_dir=vector_cache_dir,
            timeout_sec=int(cfg.assets.get("request_timeout_sec", 20)),
            n03_dir=n03_dir,
            n03_url_template=n03_url_tpl,
        )
        proj_polys: list[list[list[float]]] = []
        for ring in rings_ll:
            xy_ring = [
                project_to_canvas(float(lat), float(lon), view_lat, view_lon, view_zoom, 1920, 1080)
                for lat, lon in ring
            ]
            simp = douglas_peucker_xy(xy_ring, epsilon_px=1.2)
            if len(simp) >= 4:
                proj_polys.append([[round(x, 2), round(y, 2)] for x, y in simp])
        return proj_polys, src_tag

    target_region_polys: list[list[list[float]]] = []
    target_centroid: dict[str, float] | None = None
    reg_src = "none"

    if primary_reg_name:
        target_region_polys, reg_src = _resolve_projected_region(primary_reg_name)
    if not target_region_polys and aligned_geo and aligned_geo.get("regions"):
        target_region_polys = aligned_geo["regions"][0].get("polygons", [])

    secondary_region_polys: list[list[list[float]]] = []
    secondary_centroid: dict[str, float] | None = None
    if secondary_reg_name and secondary_reg_name != primary_reg_name:
        secondary_region_polys, _ = _resolve_projected_region(secondary_reg_name)

    target_region_overlay_rel = ""
    if target_region_polys:
        largest = max(target_region_polys, key=len)
        cx = round(sum(pt[0] for pt in largest) / len(largest), 2)
        cy = round(sum(pt[1] for pt in largest) / len(largest), 2)
        target_centroid = {"x": cx, "y": cy}
        if reg_src in {"osm_overpass", "osm_nominatim"} and backdrop_credit:
            backdrop_credit = f"{backdrop_credit} / 境界: OpenStreetMap"
        elif reg_src == "mlit_n03" and backdrop_credit and "国土数値情報" not in backdrop_credit:
            backdrop_credit = f"{backdrop_credit} / 行政区域: 国土数値情報"

        if is_illustrated and enable_network:
            safe_reg = re.sub(r"[^a-zA-Z0-9_-]+", "", sel_scene.get("scene_id", "s")) or "s"
            safe_lat = f"{view_lat:.3f}".replace("-", "m").replace(".", "_")
            safe_lon = f"{view_lon:.3f}".replace("-", "m").replace(".", "_")
            ov_name = f"thumb_region_p_{safe_reg}_z{view_zoom}_{safe_lat}_{safe_lon}.png"
            ov_path = run_paths.maps_dir / ov_name
            ok_ov = _build_land_clipped_region_overlay(
                polygons_px=target_region_polys,
                view_lat=view_lat,
                view_lon=view_lon,
                view_zoom=view_zoom,
                gsi_cfg=gsi_cfg,
                tile_cache_dir=tile_cache_dir,
                output_path=ov_path,
                timeout_sec=int(cfg.assets.get("request_timeout_sec", 20)),
                fill_rgba=(235, 24, 48, 234),
            )
            if ok_ov:
                target_region_overlay_rel = f"04_assets/maps/{ov_name}"
                with Image.open(ov_path) as ov_img:
                    alpha = ov_img.getchannel("A")
                    bbox = alpha.getbbox()
                    if bbox:
                        target_centroid = {
                            "x": round((bbox[0] + bbox[2]) / 2.0, 2),
                            "y": round((bbox[1] + bbox[3]) / 2.0, 2),
                        }

    secondary_region_overlay_rel = ""
    if secondary_region_polys:
        largest_s = max(secondary_region_polys, key=len)
        scx = round(sum(pt[0] for pt in largest_s) / len(largest_s), 2)
        scy = round(sum(pt[1] for pt in largest_s) / len(largest_s), 2)
        secondary_centroid = {"x": scx, "y": scy}
        if is_illustrated and enable_network:
            safe_reg = re.sub(r"[^a-zA-Z0-9_-]+", "", sel_scene.get("scene_id", "s")) or "s"
            safe_lat = f"{view_lat:.3f}".replace("-", "m").replace(".", "_")
            safe_lon = f"{view_lon:.3f}".replace("-", "m").replace(".", "_")
            ov2_name = f"thumb_region_s_{safe_reg}_z{view_zoom}_{safe_lat}_{safe_lon}.png"
            ov2_path = run_paths.maps_dir / ov2_name
            ok_ov2 = _build_land_clipped_region_overlay(
                polygons_px=secondary_region_polys,
                view_lat=view_lat,
                view_lon=view_lon,
                view_zoom=view_zoom,
                gsi_cfg=gsi_cfg,
                tile_cache_dir=tile_cache_dir,
                output_path=ov2_path,
                timeout_sec=int(cfg.assets.get("request_timeout_sec", 20)),
                fill_rgba=(37, 99, 235, 198),
            )
            if ok_ov2:
                secondary_region_overlay_rel = f"04_assets/maps/{ov2_name}"

    # Project neighbor cities (for city_skyscrapers / illustrated_map)
    projected_neighbors: list[dict[str, Any]] = []
    for nb_name, nb_lat, nb_lon, pop_val in resolved_neighbors:
        nx, ny = project_to_canvas(nb_lat, nb_lon, view_lat, view_lon, view_zoom, 1920, 1080)
        if 80.0 <= nx <= 1840.0 and 160.0 <= ny <= 1020.0:
            projected_neighbors.append(
                {
                    "name": nb_name,
                    "lat": nb_lat,
                    "lon": nb_lon,
                    "x": nx,
                    "y": ny,
                    **({"pop": pop_val} if pop_val is not None else {}),
                }
            )
    if motif == "city_skyscrapers" and not projected_neighbors:
        # Auto-pick up to 3 real cities in viewport from bundled census dataset
        for city in sorted(load_japan_cities(), key=lambda c: int(c.get("pop", 0)), reverse=True):
            cname = str(city.get("short_name") or city.get("name") or "")
            if cname in (target_place or region_name) or (target_place and target_place.rstrip("市町村区") == cname):
                continue
            cx, cy = project_to_canvas(float(city["lat"]), float(city["lon"]), view_lat, view_lon, view_zoom, 1920, 1080)
            if 180.0 <= cx <= 1760.0 and 440.0 <= cy <= 920.0 and math.hypot(cx - fx, cy - fy) >= 130.0:
                projected_neighbors.append(
                    {
                        "name": cname,
                        "lat": float(city["lat"]),
                        "lon": float(city["lon"]),
                        "x": cx,
                        "y": cy,
                        "pop": int(city.get("pop", 0)),
                    }
                )
            if len(projected_neighbors) >= 3:
                break

    # Project compare_items accurately onto the same viewport
    projected_compare_items: list[dict[str, Any]] = []
    for item, c_lat, c_lon in resolved_compare_coords:
        px, py = project_to_canvas(float(c_lat), float(c_lon), view_lat, view_lon, view_zoom, 1920, 1080)
        projected_compare_items.append(
            {
                **item,
                "lat": float(c_lat),
                "lon": float(c_lon),
                "x": px,
                "y": py,
            }
        )

    eff_spec = copy.deepcopy(thumbnail_spec)
    if motif == "compare_buildings" and isinstance(eff_spec.get("illustration_elements"), dict):
        eff_spec["illustration_elements"]["pointer_arrow"] = False

    return {
        "spec": eff_spec,
        "scene": sel_scene,
        "sceneGeo": aligned_geo,
        "backdropFallback": map_data.get("gsi_backdrop", ""),
        "fallbackReliefBackdrop": fallback_relief,
        "resolvedBackdropCredit": backdrop_credit,
        "targetRegionOverlayPath": target_region_overlay_rel,
        "targetRegionPolygons": target_region_polys,
        **({"targetRegionCentroid": target_centroid} if target_centroid else {}),
        "secondaryRegionOverlayPath": secondary_region_overlay_rel,
        "secondaryRegionPolygons": secondary_region_polys,
        **({"secondaryRegionCentroid": secondary_centroid} if secondary_centroid else {}),
        "targetFocusPoint": target_focus_point,
        "projectedCompareItems": projected_compare_items,
        "projectedNeighborCities": projected_neighbors,
        "videoTitle": script_data.get("video_title", ""),
        "targetPlace": target_place,
        "assetBase": "run_assets",
    }


def _extract_exterior_sea_mask(
    raw_sea: Image.Image,
    admin_mask: Image.Image,
) -> Image.Image:
    """Identify only exterior coastal sea pixels touching outside admin_mask, preserving inland rivers/ponds."""
    w, h = admin_mask.size
    bbox = admin_mask.getbbox()
    if bbox is None:
        return Image.new("L", (w, h), 0)

    # Remove narrow inland river lines (< 7px wide) before finding sea bodies connected to outside ocean
    wide_sea = raw_sea.filter(ImageFilter.MinFilter(7)).filter(ImageFilter.MaxFilter(7))
    coastal_sea = ImageChops.darker(wide_sea.filter(ImageFilter.MaxFilter(5)), raw_sea)

    x0 = max(0, bbox[0] - 8)
    y0 = max(0, bbox[1] - 8)
    x1 = min(w, bbox[2] + 8)
    y1 = min(h, bbox[3] + 8)
    cw = x1 - x0
    ch = y1 - y0
    if cw <= 0 or ch <= 0:
        return Image.new("L", (w, h), 0)

    sea_bytes = coastal_sea.crop((x0, y0, x1, y1)).tobytes()
    adm_bytes = admin_mask.crop((x0, y0, x1, y1)).tobytes()
    ext = bytearray(cw * ch)
    q: deque[int] = deque()

    for idx in range(cw * ch):
        if sea_bytes[idx] > 127 and adm_bytes[idx] <= 127:
            ext[idx] = 255
            q.append(idx)

    while q:
        cur = q.popleft()
        cx = cur % cw
        cy = cur // cw
        if cx > 0:
            n = cur - 1
            if ext[n] == 0 and sea_bytes[n] > 127:
                ext[n] = 255
                q.append(n)
        if cx + 1 < cw:
            n = cur + 1
            if ext[n] == 0 and sea_bytes[n] > 127:
                ext[n] = 255
                q.append(n)
        if cy > 0:
            n = cur - cw
            if ext[n] == 0 and sea_bytes[n] > 127:
                ext[n] = 255
                q.append(n)
        if cy + 1 < ch:
            n = cur + cw
            if ext[n] == 0 and sea_bytes[n] > 127:
                ext[n] = 255
                q.append(n)

    out = Image.new("L", (w, h), 0)
    out.paste(Image.frombytes("L", (cw, ch), bytes(ext)), (x0, y0))
    return out


def _build_land_clipped_region_overlay(
    *,
    polygons_px: list[list[list[float]]],
    view_lat: float,
    view_lon: float,
    view_zoom: int,
    gsi_cfg: dict[str, Any],
    tile_cache_dir: Path | None,
    output_path: Path,
    timeout_sec: int = 20,
    width: int = 1920,
    height: int = 1080,
    fill_rgba: tuple[int, int, int, int] = (225, 29, 46, 212),
) -> bool:
    """Intersect municipal polygons with exterior coastal sea mask so inland rivers never punch holes."""
    pale_spec = get_layer_spec(gsi_cfg, "pale")
    tile_tpl = str(gsi_cfg.get("tile_url_template") or "https://cyberjapandata.gsi.go.jp/xyz/{layer}/{z}/{x}/{y}.{ext}")
    pale_z = min(max(int(view_zoom), int(pale_spec.get("min_zoom", 5))), int(pale_spec.get("max_zoom", 16)))
    if pale_z != view_zoom:
        return False

    pale_img, _ = _assemble_mosaic_rgba(
        center_lat=view_lat,
        center_lon=view_lon,
        zoom=view_zoom,
        layer="pale",
        tile_url_template=tile_tpl,
        width=width,
        height=height,
        timeout_sec=timeout_sec,
        ext=str(pale_spec.get("ext", "png")),
        tile_cache_dir=tile_cache_dir,
        min_coverage_ratio=0.05,
    )
    if pale_img is None:
        return False

    r, _g, b, a = pale_img.split()
    blue_excess = ImageChops.subtract(b, r)
    # In GSI pale tiles, ocean & harbor water have noticeably higher blue than red (B - R >= 16)
    raw_sea = ImageChops.darker(
        blue_excess.point(lambda v: 255 if v >= 16 else 0),
        a.point(lambda v: 255 if v > 16 else 0),
    )

    admin_mask = Image.new("L", (width, height), 0)
    draw_admin = ImageDraw.Draw(admin_mask)
    for ring in polygons_px:
        if len(ring) >= 3:
            draw_admin.polygon([(float(p[0]), float(p[1])) for p in ring], fill=255)
    # Seal any sub-pixel polygon edge seams
    admin_mask = admin_mask.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.MinFilter(3))

    exterior_sea = _extract_exterior_sea_mask(raw_sea, admin_mask)
    region_land = ImageChops.darker(admin_mask, ImageChops.invert(exterior_sea))
    # Smooth 1px coastline speckles cleanly
    region_land = region_land.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.MinFilter(3))
    if region_land.getbbox() is None:
        return False

    outer_gold = region_land.filter(ImageFilter.MaxFilter(21))
    outer_black = region_land.filter(ImageFilter.MaxFilter(13))
    mid_white = region_land.filter(ImageFilter.MaxFilter(7))

    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    gold_layer = Image.new("RGBA", (width, height), (250, 204, 21, 195))
    black_layer = Image.new("RGBA", (width, height), (6, 10, 18, 250))
    white_layer = Image.new("RGBA", (width, height), (255, 255, 255, 255))
    fill_layer = Image.new("RGBA", (width, height), fill_rgba)

    overlay = Image.composite(gold_layer, overlay, outer_gold)
    overlay = Image.composite(black_layer, overlay, outer_black)
    overlay = Image.composite(white_layer, overlay, mid_white)
    overlay = Image.composite(fill_layer, overlay, region_land)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    overlay.save(output_path, format="PNG")
    return True


def _build_bright_illustrated_fallback_map(
    *,
    view_lat: float,
    view_lon: float,
    view_zoom: int,
    output_path: Path,
    width: int = 1920,
    height: int = 1080,
) -> bool:
    """Render a vivid bright cobalt-ocean & warm-terrain Japan map PNG for offline illustrated thumbnails."""
    img = Image.new("RGB", (width, height), (20, 120, 232))
    draw = ImageDraw.Draw(img)

    # Subtle bathymetry highlight toward center & clean cartographic grid lines
    for y in range(0, height, 120):
        draw.line([(0, y), (width, y)], fill=(36, 136, 240), width=2)
    for x in range(0, width, 160):
        draw.line([(x, 0), (x, height)], fill=(36, 136, 240), width=2)

    prefs = load_japan_prefectures()
    if not prefs:
        return False

    for pref in prefs:
        for ring in pref.get("polygons") or []:
            pts = [
                project_to_canvas(float(pt[0]), float(pt[1]), view_lat, view_lon, view_zoom, width, height)
                for pt in ring
            ]
            if len(pts) < 3:
                continue
            if not any(-240 <= px <= width + 240 and -240 <= py <= height + 240 for px, py in pts):
                continue
            draw.polygon(pts, fill=(238, 235, 206), outline=(52, 108, 160))

    output_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(output_path, format="PNG")
    return True


def _shift_center_lat_for_target_y(target_lat: float, zoom: float, desired_y: float = 640.0) -> float:
    """Adjust center latitude so `target_lat` lands around `desired_y` on 1080px canvas."""
    _, target_wy = latlon_to_world_pixel(target_lat, 139.0, zoom)
    center_wy = target_wy + (540.0 - desired_y)
    scale = 256.0 * (2**zoom)
    n = math.pi - 2.0 * math.pi * (center_wy / scale)
    return max(-82.0, min(82.0, math.degrees(math.atan(math.sinh(n)))))


def render_thumbnail_still(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    thumbnail_spec: dict[str, Any],
    *,
    use_managed_browser: bool | None = None,
    enable_network: bool = True,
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

    props_payload = build_thumbnail_props(
        cfg,
        run_paths,
        thumbnail_spec,
        enable_network=enable_network,
    )
    shared_audio_rel = str(cfg.assets.get("audio", {}).get("shared_dir") or "assets/audio")
    stage_assets_for_remotion(run_paths, remotion_dir, shared_audio_dir=cfg.resolve_path(shared_audio_rel))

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
        enable_network=not offline,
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
