"""Thumbnail stage: generate high-CTR 1280x720 YouTube documentary thumbnail via Remotion Still."""

from __future__ import annotations

from collections import deque
import copy
import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter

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
from src.assets.thumbnail_backdrop import build_seamless_backdrop, detect_backdrop_defects
from src.assets.thumbnail_framing import (
    SPLIT_PANEL_H,
    SPLIT_PANEL_W,
    SPLIT_PANEL_X,
    SPLIT_SUBJECT_BOX,
    InsetPlan,
    plan_inset_framing,
    SafeBox,
    fit_split_panel,
    fit_viewport,
    split_panel_zoom,
    should_split_compare,
    points_inside,
    subject_points_from_rings,
    validate_thumbnail_geometry,
)
from src.assets.vector_fetcher import geocode_japan_place, resolve_region_polygons
from src.assets.youtube_metadata import write_youtube_metadata_outputs
from src.config import PipelineConfig, resolve_browser_executable, resolve_ffmpeg_executables
from src.llm_runner import BaseLLMRunner, LLMExecutionError, create_llm_runner
from src.llm_context import compact_json, summarize_plan_for_thumbnail, summarize_scenes_for_thumbnail
from src.prompt_loader import render_prompt_template
from src.assets.admin_boundaries import build_boundary_overlay, decide_boundary_overlay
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
    seen_nb = {_short_place_label(target_place).rstrip("市町村区")}
    for name_cand in [*featured, *(str(m.get("name") or "") for m in markers)]:
        short = _short_place_label(name_cand)
        if not short or short.rstrip("市町村区") in seen_nb:
            continue
        seen_nb.add(short.rstrip("市町村区"))
        neighbor_labels.append(short)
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
        primary_label = _short_place_label(featured[0] if featured else target_place or "中心地")
        secondary_label = _short_place_label(featured[1] if len(featured) > 1 else (neighbor_labels[0] if neighbor_labels else "周辺地域"))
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
    return summarize_scenes_for_thumbnail(script_data)


VARIANT_CONCEPTS: tuple[str, ...] = ("map_focus", "illustration_compare", "hook_banner")
CONCEPT_STYLE = {
    "map_focus": "illustrated_map",
    "illustration_compare": "illustrated_compare",
    "hook_banner": "banner_impact",
}

# Art direction per concept: the three variants must LOOK different at a glance (map / data / impact).
CONCEPT_ART = {
    "map_focus": {"visual_style": "illustrated_map", "text_layout": "outlined", "color_scheme": "yellow_red"},
    "illustration_compare": {"visual_style": "illustrated_compare", "text_layout": "outlined", "color_scheme": "cyan_yellow"},
    "hook_banner": {"visual_style": "banner_impact", "text_layout": "banner", "color_scheme": "gold_white"},
}
CONCEPT_ORDER = ("map_focus", "illustration_compare", "hook_banner")


def diversify_variants(variants: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Give every variant its own concept + art direction (style, text layout, colour scheme).

    LLM output and older 06_thumbnail.json files often repeated a concept or kept the same
    style/colours, so 3 "variants" looked like one picture three times.
    """
    out = [copy.deepcopy(v) for v in variants]
    used: list[str] = []
    for v in out:
        c = str(v.get("concept") or "")
        if c not in CONCEPT_ART or c in used:
            c = next((k for k in CONCEPT_ORDER if k not in used), "map_focus")
        v["concept"] = c
        used.append(c)
        v.update(CONCEPT_ART[c])
        ill = v.get("illustration_elements") if isinstance(v.get("illustration_elements"), dict) else {}
        if c == "illustration_compare" and ill.get("motif") not in {"compare_buildings", "bullseye_pins"}:
            ill = {**ill, "motif": "compare_buildings" if len(ill.get("compare_items") or []) >= 2 else ill.get("motif") or "bullseye_pins"}
            v["illustration_elements"] = ill
    return out


def concept_safe_box(safe: SafeBox, concept: str) -> SafeBox:
    """Map area per concept: the infographic variant keeps the left-bottom for its data cards."""
    if concept == "illustration_compare":
        return SafeBox(x0=max(safe.x0, 780.0), y0=safe.y0, x1=safe.x1, y1=safe.y1)
    return safe


def _fit_copy(top: str, bottom: str, max_total: int = 22) -> tuple[str, str]:
    top = _clean_ja_phrase(top, 11)
    bottom = _clean_ja_phrase(bottom, max(5, min(11, max_total - len(top))))
    return top, bottom


def build_fallback_thumbnail_variants(
    plan_data: dict[str, Any] | None,
    script_data: dict[str, Any],
    map_data: dict[str, Any] | None = None,
    count: int = 3,
) -> dict[str, Any]:
    """Deterministic 2-3 variant set (map focus / illustration compare / hook banner)."""
    base = build_fallback_thumbnail_spec(plan_data, script_data, map_data)
    theme = (plan_data or {}).get("theme", {})
    fmt = str(theme.get("format_type") or script_data.get("format_type") or "")
    featured = [str(p).strip() for p in (theme.get("featured_places") or script_data.get("featured_places") or []) if str(p).strip()]
    target_place = str(theme.get("target_place") or script_data.get("target_place") or "").strip()
    best_scene = _pick_best_map_scene(script_data, map_data)
    callout_val = str(best_scene.get("visual_spec", {}).get("callout_value") or "").strip()

    # 1) map_focus: accurate map; multi-city lists show every city as numbered pins.
    base["top_hook"], base["bottom_impact"] = _fit_copy(base["top_hook"], base["bottom_impact"])
    v_map = copy.deepcopy(base)
    v_map["visual_style"] = "illustrated_map"
    v_map["text_layout"] = "outlined"
    map_el = _build_illustration_elements(
        style="illustrated_map",
        theme=theme,
        script_data=script_data,
        best_scene=best_scene,
        target_place=target_place,
        callout_val=callout_val,
    )
    if fmt == "multi_city_list" and len(featured) >= 3:
        map_el["motif"] = "bullseye_pins"
        map_el["pointer_arrow"] = False
        map_el.pop("route_badge", None)
    v_map["illustration_elements"] = map_el

    # 2) illustration_compare: two concrete places with size-contrasting buildings + tags.
    v_cmp = copy.deepcopy(base)
    v_cmp["visual_style"] = "illustrated_compare"
    v_cmp["text_layout"] = "outlined"
    cmp_theme = dict(theme)
    if fmt == "multi_city_list" and len(featured) >= 2:
        cmp_theme["featured_places"] = [featured[0], featured[-1]]
    v_cmp["illustration_elements"] = _build_illustration_elements(
        style="illustrated_compare",
        theme=cmp_theme,
        script_data=script_data,
        best_scene=best_scene,
        target_place=target_place,
        callout_val=callout_val,
    )
    cmp_labels = [
        _short_place_label(str(it.get("label") or ""), 6)
        for it in v_cmp["illustration_elements"].get("compare_items") or []
    ]
    if len(cmp_labels) >= 2 and all(cmp_labels[:2]):
        top = f"{cmp_labels[0]}と{cmp_labels[1]}"
        v_cmp["top_hook"], v_cmp["bottom_impact"] = _fit_copy(
            top if len(top) <= 11 else f"{cmp_labels[0]}vs{cmp_labels[1]}", "明暗を分けたのは"
        )
        v_cmp["emphasis_word"] = "明暗"
        v_cmp["question_mark_accent"] = True

    # 3) hook_banner: blunt 2-tier banner with the core question and the gap number.
    v_ban = copy.deepcopy(base)
    v_ban["visual_style"] = "banner_impact"
    v_ban["text_layout"] = "banner"
    core_q = str(theme.get("hook_paradox") or theme.get("core_question") or "").strip()
    if core_q:
        top, bottom = _fit_copy(core_q.rstrip("？?"), base["bottom_impact"])
        if top == v_map["top_hook"]:
            top, bottom = _fit_copy(str(theme.get("core_question") or core_q).rstrip("？?"), base["bottom_impact"])
        v_ban["top_hook"], v_ban["bottom_impact"] = top, bottom
        v_ban["question_mark_accent"] = True
    v_ban["illustration_elements"] = {
        "motif": "bullseye_pins",
        "highlight_region_name": base.get("illustration_elements", {}).get("highlight_region_name", target_place),
        "pointer_arrow": False,
        "neighbor_labels": [],
    }

    variants = [v_map, v_cmp, v_ban]
    rationales = [
        "地図上の対象地域（赤塗り/ピン）で『どこの話か』を0.5秒で伝える",
        "建物サイズ差とタグで規模・格差のギャップを直感的に見せる",
        "問い＋数字の2段バナーで一覧画面でも最も目立たせる",
    ]
    for i, (v, concept) in enumerate(zip(variants, VARIANT_CONCEPTS)):
        v["variant_id"] = f"v{i + 1}"
        v["concept"] = concept
        v["rationale"] = rationales[i]
    count = max(1, min(3, int(count)))
    recommended = 1 if fmt == "versus_compare" else 0
    variants = variants[:count]
    return {"variants": variants, "recommended_index": min(recommended, len(variants) - 1)}


def validate_thumbnail_variants(payload: dict[str, Any], max_total_chars: int = 24) -> list[str]:
    """Per-variant copy checks plus diversity (distinct concepts/styles, no duplicated copy)."""
    errors: list[str] = []
    variants = [v for v in (payload.get("variants") or []) if isinstance(v, dict)]
    from src.stages.script_stage import find_forbidden_channel_phrases

    for i, opt in enumerate(payload.get("title_options") or []):
        title = str((opt or {}).get("title") or "")
        for hit in find_forbidden_channel_phrases(title):
            errors.append(f"title_options[{i}] contains forbidden channel phrase '{hit}'.")
        flat_title = title.replace("？", "").replace("?", "").replace(" ", "")
        for v in variants:
            copy_txt = f"{v.get('top_hook', '')}{v.get('bottom_impact', '')}".replace("？", "").replace("?", "")
            if len(copy_txt) >= 8 and copy_txt in flat_title:
                errors.append(
                    f"title_options[{i}] copies thumbnail text '{copy_txt}' verbatim; complement it with numbers/place names instead."
                )
                break
    for i, v in enumerate(variants):
        errors.extend(f"variants[{i}]: {e}" for e in validate_thumbnail_spec(v, max_total_chars=max_total_chars))
    concepts = [str(v.get("concept") or "") for v in variants]
    if len(set(concepts)) < len(concepts):
        errors.append("Each variant must use a different concept (map_focus / illustration_compare / hook_banner).")
    copies = [f"{v.get('top_hook')}|{v.get('bottom_impact')}" for v in variants]
    if len(set(copies)) < len(copies):
        errors.append("Variants must not reuse identical top_hook + bottom_impact copy; change the angle per variant.")
    rec = payload.get("recommended_index")
    if isinstance(rec, int) and not (0 <= rec < len(variants)):
        errors.append(f"recommended_index {rec} is out of range for {len(variants)} variants.")
    return errors


def normalize_thumbnail_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Return the stored 06_thumbnail.json shape: recommended variant mirrored at top level."""
    if isinstance(payload.get("variants"), list) and payload["variants"]:
        variants = [copy.deepcopy(v) for v in payload["variants"] if isinstance(v, dict)]
        rec = int(payload.get("recommended_index") or 0)
        rec = rec if 0 <= rec < len(variants) else 0
    else:
        single = {k: v for k, v in payload.items() if k not in {"variants", "recommended_index"}}
        single.setdefault("concept", "map_focus" if single.get("visual_style") != "banner_impact" else "hook_banner")
        single.setdefault("variant_id", "v1")
        variants, rec = [single], 0
    primary = copy.deepcopy(variants[rec])
    out = {**primary, "variants": variants, "recommended_index": rec}
    titles = payload.get("youtube_titles")
    if not titles and payload.get("title_options"):
        opts = [o for o in payload["title_options"] if isinstance(o, dict) and o.get("title")]
        tri = payload.get("recommended_title_index")
        titles = {"options": opts[:5], **({"recommended_index": int(tri)} if isinstance(tri, int) and 0 <= tri < len(opts) else {})}
    if titles and titles.get("options"):
        out["youtube_titles"] = titles
    return out


def _postprocess_variant(
    spec: dict[str, Any],
    *,
    script_data: dict[str, Any],
    plan_data: dict[str, Any] | None,
    map_data: dict[str, Any] | None,
    thumb_cfg: dict[str, Any],
) -> dict[str, Any]:
    spec = copy.deepcopy(spec)
    valid_ids = {sc.get("scene_id") for sc in script_data.get("scenes", [])}
    if spec.get("selected_scene_id") not in valid_ids and script_data.get("scenes"):
        spec["selected_scene_id"] = _pick_best_map_scene(script_data, map_data).get("scene_id", "s01")

    prefer_illustrated = bool(thumb_cfg.get("prefer_illustrated", True))
    allow_satellite = bool(thumb_cfg.get("allow_satellite_styles", False))
    concept_style = CONCEPT_STYLE.get(str(spec.get("concept") or ""))
    if concept_style and not allow_satellite and str(spec.get("visual_style") or "") not in CONCEPT_STYLE.values():
        # The concept decides the layout family; dark/satellite styles are mapped back to it.
        spec["visual_style"] = concept_style
        if concept_style == "banner_impact":
            spec["text_layout"] = "banner"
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
    concept = str(spec.get("concept") or "")
    if concept not in CONCEPT_STYLE:
        style = str(spec.get("visual_style") or "")
        spec["concept"] = {v: k for k, v in CONCEPT_STYLE.items()}.get(style, "map_focus")
    spec["boundary_overlay"] = decide_boundary_overlay(spec, plan_data=plan_data, script_data=script_data)
    return spec


def generate_thumbnail_spec(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    *,
    offline: bool = False,
    force: bool = False,
    agy_runner: BaseLLMRunner | None = None,
) -> dict[str, Any]:
    """Generate (or reuse) 06_thumbnail.json with 2-3 design variants.

    Top-level fields mirror the recommended variant for backwards compatibility
    (youtube_metadata, older tooling); `variants` holds every design.
    """
    if not run_paths.script_file.exists():
        raise FileNotFoundError(f"02_script.json not found in {run_paths.root}. Run 'script' stage first.")

    schema_path = cfg.resolve_path(cfg.schemas.get("thumbnail", "schemas/thumbnail.schema.json"))
    variants_schema_path = cfg.resolve_path(
        cfg.schemas.get("thumbnail_variants", "schemas/thumbnail_variants.schema.json")
    )

    if run_paths.thumbnail_spec_file.exists() and not force:
        existing = json.loads(run_paths.thumbnail_spec_file.read_text(encoding="utf-8"))
        if not validate_json(existing, schema_path):
            stored = normalize_thumbnail_payload(existing)
            if any("boundary_overlay" not in v for v in stored.get("variants") or []):
                # Specs written before boundary overlays existed: decide per variant (no LLM call).
                plan_prev = json.loads(run_paths.plan_file.read_text(encoding="utf-8")) if run_paths.plan_file.exists() else None
                script_prev = json.loads(run_paths.script_file.read_text(encoding="utf-8"))
                for v in stored["variants"]:
                    if "boundary_overlay" not in v:
                        v["boundary_overlay"] = decide_boundary_overlay(v, plan_data=plan_prev, script_data=script_prev)
                stored = normalize_thumbnail_payload(stored)
            return stored

    plan_data = json.loads(run_paths.plan_file.read_text(encoding="utf-8")) if run_paths.plan_file.exists() else None
    script_data = json.loads(run_paths.script_file.read_text(encoding="utf-8"))
    map_data = json.loads(run_paths.map_data_file.read_text(encoding="utf-8")) if run_paths.map_data_file.exists() else None

    thumb_cfg = cfg.raw.get("thumbnail", {}) if isinstance(cfg.raw, dict) else {}
    max_chars = int(thumb_cfg.get("max_total_chars", 22))
    variant_count = max(1, min(3, int(thumb_cfg.get("variant_count", 3))))
    prompt_path = cfg.resolve_path(cfg.prompts.get("thumbnail", "prompts/thumbnail.md"))

    payload: dict[str, Any] | None = None
    if not offline and prompt_path.exists():
        prompt_text = render_prompt_template(
            prompt_path,
            {
                # Digest instead of the full pretty-printed plan (~60-70% fewer prompt chars).
                "plan_json": compact_json(summarize_plan_for_thumbnail(plan_data)),
                "scenes_summary": _summarize_scenes_for_prompt(script_data),
                "variant_count": variant_count,
                "genre_title_rule": _genre_title_rule(run_paths, plan_data),
            },
        )
        runner = agy_runner or create_llm_runner(cfg)
        try:
            payload = runner.run_json_prompt(
                stage="thumbnail",
                prompt_text=prompt_text,
                schema_path=variants_schema_path,
                logs_dir=run_paths.logs_dir,
                extra_validator=lambda d: validate_thumbnail_variants(d, max_total_chars=max_chars + 2),
            )
        except (LLMExecutionError, FileNotFoundError):
            payload = None

    if payload is None:
        payload = build_fallback_thumbnail_variants(plan_data, script_data, map_data, count=variant_count)

    variants = [
        _postprocess_variant(v, script_data=script_data, plan_data=plan_data, map_data=map_data, thumb_cfg=thumb_cfg)
        for v in (payload.get("variants") or [])[:variant_count]
        if isinstance(v, dict)
    ]
    stored = normalize_thumbnail_payload(
        {
            "variants": variants,
            "recommended_index": int(payload.get("recommended_index") or 0),
            **{k: payload[k] for k in ("title_options", "recommended_title_index") if k in payload},
        }
    )
    run_paths.thumbnail_spec_file.write_text(json.dumps(stored, ensure_ascii=False, indent=2), encoding="utf-8")
    return stored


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


def _project(lat: float, lon: float, view_lat: float, view_lon: float, zoom: float) -> tuple[float, float]:
    return project_to_canvas(lat, lon, view_lat, view_lon, zoom, 1920, 1080)


_REGION_BY_PREF_CODE = (
    [(1, 1, "北海道"), (2, 7, "東北"), (8, 14, "関東"), (15, 23, "中部"), (24, 30, "近畿"),
     (31, 35, "中国"), (36, 39, "四国"), (40, 46, "九州"), (47, 47, "沖縄")]
)


def _nearest_prefecture(lat: float, lon: float) -> dict[str, Any] | None:
    best, best_d = None, float("inf")
    for pref in load_japan_prefectures():
        c = pref.get("centroid") or []
        if len(c) >= 2:
            d = (float(c[0]) - lat) ** 2 + (float(c[1]) - lon) ** 2
            if d < best_d:
                best, best_d = pref, d
    return best


def _inset_label(points: list[tuple[float, float]]) -> str:
    """「沖縄」 for one prefecture, the region (「関東」) when the inset spans several prefectures."""
    prefs = [p for p in (_nearest_prefecture(a, b) for a, b in points) if p]
    if not prefs:
        return ""
    codes = {int(str(p.get("code") or "0")) for p in prefs}
    if len(codes) == 1:
        name = str(prefs[0].get("short_name") or prefs[0].get("name") or "")
        return name if name == "北海道" else re.sub(r"[都府県]$", "", name)
    regions = {r for c in codes for lo, hi, r in _REGION_BY_PREF_CODE if lo <= c <= hi}
    return regions.pop() if len(regions) == 1 else ""


def _short_place_label(name: str, max_len: int = 8) -> str:
    raw = str(name or "").strip()
    paren = re.search(r"[（(]([^）)]+)[）)]", raw)
    if paren and paren.group(1).strip().endswith("駅"):
        return paren.group(1).strip()[:max_len]
    base = re.split(r"[（(・\s/]", raw, maxsplit=1)[0].strip()
    # Drop prefecture prefix for compact labels: 「三重県津市」→「津市」
    m = re.match(r"^(?:.{2,3}?[都道府県])(.+[市区町村])$", base)
    if m:
        base = m.group(1)
    return base[:max_len]


def build_thumbnail_props(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    thumbnail_spec: dict[str, Any],
    *,
    enable_network: bool = True,
) -> dict[str, Any]:
    """Assemble pixel-aligned ThumbnailProps framed from the thumbnail's own subjects.

    The viewport is derived from what the thumbnail draws (red region, compare cities, pins,
    arrow target) via `fit_viewport`, so the backdrop map, highlight overlay, illustrations and
    labels always describe the same place. Unresolvable subjects are dropped rather than being
    replaced with unrelated scene markers.
    """
    script_data = json.loads(run_paths.script_file.read_text(encoding="utf-8"))
    map_data = json.loads(run_paths.map_data_file.read_text(encoding="utf-8"))
    plan_data = (
        json.loads(run_paths.plan_file.read_text(encoding="utf-8")) if run_paths.plan_file.exists() else {}
    )
    theme = (plan_data or {}).get("theme") or {}
    scenes_by_id = {sc.get("scene_id"): sc for sc in script_data.get("scenes", [])}
    sel_id = thumbnail_spec.get("selected_scene_id", "")
    sel_scene = scenes_by_id.get(sel_id) or _pick_best_map_scene(script_data, map_data)
    sel_geo = map_data.get("scenes", {}).get(sel_scene.get("scene_id", ""))

    thumb_cfg = cfg.raw.get("thumbnail", {}) if isinstance(cfg.raw, dict) else {}
    safe = concept_safe_box(SafeBox.from_config(thumb_cfg), str(thumbnail_spec.get("concept") or ""))
    framing_notes: list[str] = []

    style = str(thumbnail_spec.get("visual_style") or "illustrated_map")
    is_illustrated = style in {"illustrated_map", "illustrated_compare"}
    uses_bright_map = is_illustrated or style == "banner_impact"
    ill_spec = dict(thumbnail_spec.get("illustration_elements") or {}) if isinstance(
        thumbnail_spec.get("illustration_elements"), dict
    ) else {}
    motif = str(
        ill_spec.get("motif")
        or ("compare_buildings" if style == "illustrated_compare" else "region_highlight" if style == "illustrated_map" else "bullseye_pins" if style == "banner_impact" else "none")
    )

    gsi_cfg = cfg.assets.get("gsi", {}) if isinstance(cfg.assets, dict) else {}
    geocoding_url = str(gsi_cfg.get("geocoding_url") or "https://msearch.gsi.go.jp/address-search/AddressSearch")
    tile_url_tpl = str(gsi_cfg.get("tile_url_template") or "https://cyberjapandata.gsi.go.jp/xyz/{layer}/{z}/{x}/{y}.{ext}")
    tile_cache_dir = Path(gsi_cfg["tile_cache_dir"]) if gsi_cfg.get("tile_cache_dir") else None
    vector_cache_dir = Path(gsi_cfg["vector_cache_dir"]) if gsi_cfg.get("vector_cache_dir") else Path("runs/.vector_cache")
    n03_dir = Path(gsi_cfg["municipality_geojson_dir"]) if gsi_cfg.get("municipality_geojson_dir") else (vector_cache_dir / "n03")
    n03_url_tpl = str(gsi_cfg.get("municipality_geojson_url_template") or "")
    timeout_sec = int(cfg.assets.get("request_timeout_sec", 20))

    def _resolve(name: str) -> tuple[float, float] | None:
        return _resolve_place_latlon(
            name,
            script_data=script_data,
            geocoding_url=geocoding_url,
            cache_dir=vector_cache_dir,
            enable_network=enable_network,
        )

    target_place = str(script_data.get("target_place") or theme.get("target_place") or "").strip()
    format_type = str(theme.get("format_type") or script_data.get("format_type") or "")
    featured = [
        str(p).strip()
        for p in (theme.get("featured_places") or script_data.get("featured_places") or [])
        if str(p).strip()
    ]
    region_name = str(
        ill_spec.get("highlight_region_name")
        or target_place
        or sel_scene.get("visual_spec", {}).get("highlight_region_name")
        or ""
    ).strip()

    # ---- 1. Resolve subjects in lat/lon (never invent coordinates) -------------------------
    raw_reg_tokens = [tok.strip() for tok in re.split(r"(?:[・、,/]|vs|VS)", region_name) if tok.strip()]
    primary_reg_name = raw_reg_tokens[0] if raw_reg_tokens else region_name
    secondary_reg_name = raw_reg_tokens[1] if len(raw_reg_tokens) >= 2 else ""

    focus_ll = _resolve(primary_reg_name) or (_resolve(target_place) if target_place else None)

    resolved_compare: list[tuple[dict[str, Any], float, float]] = []
    dropped_compare: list[str] = []
    for item in [c for c in (ill_spec.get("compare_items") or []) if isinstance(c, dict)]:
        c_lat, c_lon = item.get("lat"), item.get("lon")
        if c_lat is None or c_lon is None:
            ll = _resolve(str(item.get("label") or ""))
            if ll is None:
                dropped_compare.append(str(item.get("label") or ""))
                continue
            c_lat, c_lon = ll
        resolved_compare.append((item, float(c_lat), float(c_lon)))
    if dropped_compare:
        framing_notes.append(f"dropped unresolvable compare items: {', '.join(dropped_compare)}")

    if motif == "compare_buildings" and len(resolved_compare) < 2:
        framing_notes.append("compare_buildings needs 2 resolvable places; switched to region_highlight")
        motif = "region_highlight"
        ill_spec["motif"] = motif
        ill_spec["pointer_arrow"] = True
        if resolved_compare and focus_ll is None:
            focus_ll = (resolved_compare[0][1], resolved_compare[0][2])
    if motif == "compare_buildings":
        cmp_names = [str(it.get("label") or "").strip() for it, _, _ in resolved_compare[:2]]
        if cmp_names and cmp_names[0]:
            primary_reg_name = cmp_names[0]
            secondary_reg_name = cmp_names[1] if len(cmp_names) > 1 and cmp_names[1] != cmp_names[0] else ""
            focus_ll = (resolved_compare[0][1], resolved_compare[0][2])

    # Distant pairs (Osaka vs Yokohama, 360 km) become a split screen: one city-zoom panel each.
    split_cfg = thumb_cfg.get("split_compare") if isinstance(thumb_cfg.get("split_compare"), dict) else {}
    split_mode = bool(
        uses_bright_map
        and motif == "compare_buildings"
        and split_cfg.get("enabled", True)
        and should_split_compare(
            [(lat, lon) for _, lat, lon in resolved_compare[:2]],
            min_distance_km=float(split_cfg.get("min_distance_km", 200)),
        )
    )
    if split_mode:
        framing_notes.append("compare subjects are far apart: split-screen panels")

    # Pins: multi-city list videos show every featured city (or the explicit neighbor list).
    pin_names: list[str] = []
    if motif == "bullseye_pins" or style == "banner_impact":
        pin_names = featured[:7] if featured else []
    resolved_pins: list[tuple[str, float, float]] = []
    for nm in pin_names:
        ll = _resolve(nm)
        if ll is not None:
            resolved_pins.append((_short_place_label(nm), ll[0], ll[1]))
    if motif == "bullseye_pins" and not resolved_pins and focus_ll is not None:
        resolved_pins.append((_short_place_label(primary_reg_name or target_place), focus_ll[0], focus_ll[1]))

    if focus_ll is None and resolved_pins:
        focus_ll = (resolved_pins[0][1], resolved_pins[0][2])
    if focus_ll is None and sel_geo and sel_geo.get("markers"):
        m0 = sel_geo["markers"][0]
        focus_ll = (float(m0["lat"]), float(m0["lon"]))
        framing_notes.append("focus fell back to selected scene marker")
    if focus_ll is None:
        mc = map_data.get("map_center", {"lat": 35.68, "lon": 139.69})
        focus_ll = (float(mc["lat"]), float(mc["lon"]))
        framing_notes.append("focus fell back to map_center")

    # Region polygons in lat/lon BEFORE framing so the red fill drives the viewport.
    search_bbox = canvas_bbox_latlon(focus_ll[0], focus_ll[1], 8, 1920, 1080, pad_px=0.0)

    def _region_rings(label: str) -> tuple[list[list[tuple[float, float]]], str]:
        if not label:
            return [], "none"
        try:
            return resolve_region_polygons(
                label,
                search_bbox,
                enable_network=enable_network,
                cache_dir=vector_cache_dir,
                timeout_sec=timeout_sec,
                n03_dir=n03_dir,
                n03_url_template=n03_url_tpl,
            )
        except Exception:  # noqa: BLE001 - region lookup is best effort
            return [], "none"

    draws_region = uses_bright_map and motif in {"region_highlight", "transit_arrow", "city_skyscrapers", "compare_buildings"}
    primary_rings, reg_src = _region_rings(primary_reg_name) if (draws_region or not uses_bright_map) else ([], "none")
    secondary_rings, _ = _region_rings(secondary_reg_name) if (draws_region and secondary_reg_name) else ([], "none")

    raw_neighbors = [str(n).strip() for n in (ill_spec.get("neighbor_labels") or []) if str(n).strip()]
    resolved_neighbors: list[tuple[str, float, float, int | None]] = []
    for nb_name in raw_neighbors[:4]:
        nb_ll = _resolve(nb_name)
        if nb_ll is not None:
            hit_c = lookup_city(nb_name)
            pop_val = int(hit_c["pop"]) if hit_c and "pop" in hit_c else None
            resolved_neighbors.append((nb_name, nb_ll[0], nb_ll[1], pop_val))

    # ---- 2. Subject-driven framing -----------------------------------------------------------
    subjects: list[tuple[float, float]] = []
    if motif == "compare_buildings":
        subjects = [(lat, lon) for _, lat, lon in resolved_compare[:3]]
    elif motif == "bullseye_pins" or (style == "banner_impact" and resolved_pins):
        subjects = [(lat, lon) for _, lat, lon in resolved_pins] or [focus_ll]
    else:
        subjects = [focus_ll] + subject_points_from_rings(primary_rings)
        if secondary_rings:
            subjects += subject_points_from_rings(secondary_rings)

    inset_plan: InsetPlan | None = None
    if uses_bright_map:
        is_muni = primary_reg_name.endswith(("市", "区", "町", "村"))
        framing = fit_viewport(
            subjects,
            safe=safe,
            min_zoom=5,
            max_zoom=11 if motif in {"region_highlight", "transit_arrow"} else 10,
            single_point_zoom=10 if is_muni else 9,
        )
        # Remote clusters (Okinawa, Ogasawara, …) go into an inset instead of shrinking the main map.
        if len(subjects) >= 2 and (motif in {"bullseye_pins", "compare_buildings"} or style == "banner_impact"):
            inset_plan = plan_inset_framing(subjects, safe=safe, min_zoom=5, max_zoom=10, single_point_zoom=9)
            if inset_plan.inset_box is not None:
                framing = inset_plan.main
                framing_notes.extend(inset_plan.notes)
            else:
                inset_plan = None
        view_lat, view_lon, view_zoom = framing.lat, framing.lon, framing.zoom
        framing_notes.extend(framing.notes)
    else:
        orig_view = (sel_geo or {}).get("map_view") or map_data.get("map_center") or {"lat": focus_ll[0], "lon": focus_ll[1], "zoom": 10}
        view_lat = float(orig_view.get("lat", focus_ll[0]))
        view_lon = float(orig_view.get("lon", focus_ll[1]))
        view_zoom = int((sel_geo or {}).get("effective_zoom") or orig_view.get("zoom", 10))

    # ---- 3. Backdrop aligned to the computed viewport ---------------------------------------
    fallback_relief = ""
    backdrop_credit = ""
    backdrop_report: dict[str, Any] = {}
    if uses_bright_map:
        # Seamless backdrop: continuous sea + Japan land mask + relief tiles (never a tile-gap band).
        safe_lat = f"{view_lat:.3f}".replace("-", "m").replace(".", "_")
        safe_lon = f"{view_lon:.3f}".replace("-", "m").replace(".", "_")
        rel_name = f"thumb_seamless_z{view_zoom}_{safe_lat}_{safe_lon}.png"
        out_tex = run_paths.maps_dir / rel_name
        spec_rel = get_layer_spec(gsi_cfg, "relief")
        backdrop_report = build_seamless_backdrop(
            view_lat=view_lat,
            view_lon=view_lon,
            zoom=int(view_zoom),
            output_path=out_tex,
            tile_url_template=tile_url_tpl,
            tile_cache_dir=tile_cache_dir,
            timeout_sec=timeout_sec,
            ext=str(spec_rel.get("ext", "png")),
            enable_network=enable_network,
        )
        fallback_relief = f"04_assets/maps/{rel_name}"
        backdrop_credit = (
            "地図: 国土地理院 地理院タイル（色別標高図）を加工"
            if backdrop_report.get("mode") != "offline_land_mask"
            else "地図: Natural Earth 都道府県境界をもとに独自制作"
        )
        framing_notes.append(f"backdrop: seamless ({backdrop_report.get('mode')}, tile coverage {backdrop_report.get('coverage')})")

    aligned_geo = _reproject_scene_geo(sel_geo, view_lat, view_lon, view_zoom)
    if uses_bright_map and aligned_geo:
        aligned_geo = copy.deepcopy(aligned_geo)
        if aligned_geo.get("map_style") in {"satellite_dark", "night_lights", "earth_3d"}:
            aligned_geo["backdrop_path"] = ""
            aligned_geo["earth_texture_path"] = ""
        # Scene markers/regions belong to another framing; never draw them on the thumbnail.
        aligned_geo["markers"] = []
        aligned_geo["regions"] = []
        if motif != "transit_arrow":
            aligned_geo["routes"] = []
        else:
            kept = []
            for r in aligned_geo.get("routes") or []:
                if r.get("kind") == "coastline":
                    continue
                pts = r.get("points") or []
                if pts and any(safe.contains(float(p.get("x", -1)), float(p.get("y", -1)), margin=200) for p in pts):
                    kept.append(r)
            aligned_geo["routes"] = kept[:1]
    if aligned_geo and not uses_bright_map and not aligned_geo.get("backdrop_path") and aligned_geo.get("earth_texture_path"):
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
                timeout_sec=timeout_sec,
                ext=str(spec_photo.get("ext", "jpg")),
                tile_cache_dir=tile_cache_dir,
                min_coverage_ratio=0.05,
            )
            if ok_bg:
                aligned_geo = _reproject_scene_geo(sel_geo, view_lat, view_lon, photo_z) or copy.deepcopy(aligned_geo)
                aligned_geo["backdrop_path"] = f"04_assets/maps/{thumb_bg_name}"
                view_zoom = photo_z

    # ---- 4. Project subjects onto the final viewport ------------------------------------------
    fx, fy = _project(focus_ll[0], focus_ll[1], view_lat, view_lon, view_zoom)
    if inset_plan is not None and any(
        abs(subjects[i][0] - focus_ll[0]) < 1e-6 and abs(subjects[i][1] - focus_ll[1]) < 1e-6 for i in inset_plan.inset_indices
    ):
        # The focus subject lives in the inset: no arrow / spotlight on the main map for it.
        fx, fy = safe.cx, safe.cy
        eff_ill = ill_spec
        eff_ill["pointer_arrow"] = False
        framing_notes.append("focus subject is shown in the inset")
    target_focus_point = {"x": fx, "y": fy, "lat": focus_ll[0], "lon": focus_ll[1]}

    def _project_rings(rings: list[list[tuple[float, float]]]) -> list[list[list[float]]]:
        out: list[list[list[float]]] = []
        for ring in rings:
            xy_ring = [_project(float(lat), float(lon), view_lat, view_lon, view_zoom) for lat, lon in ring]
            simp = douglas_peucker_xy(xy_ring, epsilon_px=1.2)
            if len(simp) >= 4:
                out.append([[round(x, 2), round(y, 2)] for x, y in simp])
        return out

    target_region_polys = _project_rings(primary_rings)
    secondary_region_polys = _project_rings(secondary_rings)
    if not target_region_polys and not uses_bright_map and aligned_geo and aligned_geo.get("regions"):
        target_region_polys = aligned_geo["regions"][0].get("polygons", [])

    target_centroid: dict[str, float] | None = None
    target_region_overlay_rel = ""
    safe_tag = f"{view_lat:.3f}_{view_lon:.3f}".replace("-", "m").replace(".", "_")
    if target_region_polys:
        largest = max(target_region_polys, key=len)
        target_centroid = {
            "x": round(sum(pt[0] for pt in largest) / len(largest), 2),
            "y": round(sum(pt[1] for pt in largest) / len(largest), 2),
        }
        if reg_src in {"osm_overpass", "osm_nominatim"} and backdrop_credit:
            backdrop_credit = f"{backdrop_credit} / 境界: OpenStreetMap"
        elif reg_src == "mlit_n03" and backdrop_credit and "国土数値情報" not in backdrop_credit:
            backdrop_credit = f"{backdrop_credit} / 行政区域: 国土数値情報"
        if is_illustrated and enable_network:
            ov_name = f"thumb_region_p_{_slug_ascii(primary_reg_name)}_z{view_zoom}_{safe_tag}.png"
            ov_path = run_paths.maps_dir / ov_name
            if _build_land_clipped_region_overlay(
                polygons_px=target_region_polys,
                view_lat=view_lat,
                view_lon=view_lon,
                view_zoom=view_zoom,
                gsi_cfg=gsi_cfg,
                tile_cache_dir=tile_cache_dir,
                output_path=ov_path,
                timeout_sec=timeout_sec,
                fill_rgba=(235, 24, 48, 234),
            ):
                target_region_overlay_rel = f"04_assets/maps/{ov_name}"
                with Image.open(ov_path) as ov_img:
                    bbox = ov_img.getchannel("A").getbbox()
                    if bbox:
                        target_centroid = {
                            "x": round((bbox[0] + bbox[2]) / 2.0, 2),
                            "y": round((bbox[1] + bbox[3]) / 2.0, 2),
                        }

    secondary_centroid: dict[str, float] | None = None
    secondary_region_overlay_rel = ""
    if secondary_region_polys:
        largest_s = max(secondary_region_polys, key=len)
        secondary_centroid = {
            "x": round(sum(pt[0] for pt in largest_s) / len(largest_s), 2),
            "y": round(sum(pt[1] for pt in largest_s) / len(largest_s), 2),
        }
        if is_illustrated and enable_network:
            ov2_name = f"thumb_region_s_{_slug_ascii(secondary_reg_name)}_z{view_zoom}_{safe_tag}.png"
            ov2_path = run_paths.maps_dir / ov2_name
            if _build_land_clipped_region_overlay(
                polygons_px=secondary_region_polys,
                view_lat=view_lat,
                view_lon=view_lon,
                view_zoom=view_zoom,
                gsi_cfg=gsi_cfg,
                tile_cache_dir=tile_cache_dir,
                output_path=ov2_path,
                timeout_sec=timeout_sec,
                fill_rgba=(37, 99, 235, 198),
            ):
                secondary_region_overlay_rel = f"04_assets/maps/{ov2_name}"

    projected_neighbors: list[dict[str, Any]] = []
    for nb_name, nb_lat, nb_lon, pop_val in resolved_neighbors:
        nx, ny = _project(nb_lat, nb_lon, view_lat, view_lon, view_zoom)
        if 80.0 <= nx <= 1840.0 and safe.y0 - 20 <= ny <= 1020.0:
            projected_neighbors.append(
                {
                    "name": _short_place_label(nb_name),
                    "lat": nb_lat,
                    "lon": nb_lon,
                    "x": nx,
                    "y": ny,
                    **({"pop": pop_val} if pop_val is not None else {}),
                }
            )
        else:
            framing_notes.append(f"neighbor '{nb_name}' outside frame; label omitted")
    if motif == "city_skyscrapers" and not projected_neighbors:
        for city in sorted(load_japan_cities(), key=lambda c: int(c.get("pop", 0)), reverse=True):
            cname = str(city.get("short_name") or city.get("name") or "")
            if cname in (target_place or region_name) or (target_place and target_place.rstrip("市町村区") == cname):
                continue
            cx, cy = _project(float(city["lat"]), float(city["lon"]), view_lat, view_lon, view_zoom)
            if 180.0 <= cx <= 1760.0 and 440.0 <= cy <= 920.0 and math.hypot(cx - fx, cy - fy) >= 130.0:
                projected_neighbors.append(
                    {"name": cname, "lat": float(city["lat"]), "lon": float(city["lon"]), "x": cx, "y": cy, "pop": int(city.get("pop", 0))}
                )
            if len(projected_neighbors) >= 3:
                break

    projected_compare_items: list[dict[str, Any]] = []
    for item, c_lat, c_lon in resolved_compare:
        px, py = _project(c_lat, c_lon, view_lat, view_lon, view_zoom)
        projected_compare_items.append({**item, "lat": c_lat, "lon": c_lon, "x": px, "y": py})

    # ---- 4a. Inset window for remote subjects (own seamless backdrop, own zoom) -----------------
    inset_props: dict[str, Any] | None = None
    inset_subject_idx: set[int] = set(inset_plan.inset_indices) if inset_plan else set()
    if inset_plan is not None and inset_plan.inset_box and inset_plan.inset_framing:
        ib_x, ib_y, ib_w, ib_h = inset_plan.inset_box
        inf = inset_plan.inset_framing
        in_name = f"thumb_inset_z{inf.zoom}_{inf.lat:.3f}_{inf.lon:.3f}.png".replace("-", "m")
        in_name = in_name.replace(".png", "").replace(".", "_") + ".png"
        spec_rel = get_layer_spec(gsi_cfg, "relief")
        build_seamless_backdrop(
            view_lat=inf.lat,
            view_lon=inf.lon,
            zoom=int(inf.zoom),
            output_path=run_paths.maps_dir / in_name,
            width=int(ib_w),
            height=int(ib_h),
            tile_url_template=tile_url_tpl,
            tile_cache_dir=tile_cache_dir,
            timeout_sec=timeout_sec,
            ext=str(spec_rel.get("ext", "png")),
            enable_network=enable_network,
        )
        inset_props = {
            "imagePath": f"04_assets/maps/{in_name}",
            "x": ib_x,
            "y": ib_y,
            "w": ib_w,
            "h": ib_h,
            "label": _inset_label([subjects[i] for i in inset_plan.inset_indices]),
            "zoom": int(inf.zoom),
        }

    def _project_inset(lat: float, lon: float) -> tuple[float, float] | None:
        if inset_props is None or inset_plan is None or inset_plan.inset_framing is None:
            return None
        inf = inset_plan.inset_framing
        ix, iy = project_to_canvas(lat, lon, inf.lat, inf.lon, inf.zoom, int(inset_props["w"]), int(inset_props["h"]))
        if not (0 <= ix <= inset_props["w"] and 0 <= iy <= inset_props["h"]):
            return None
        return inset_props["x"] + ix, inset_props["y"] + iy

    if inset_props is not None:
        for item in projected_compare_items:
            idx = next((k for k, (it, _a, _b) in enumerate(resolved_compare[:3]) if it is item or it.get("label") == item.get("label")), None)
            if idx is not None and idx in inset_subject_idx:
                pt = _project_inset(float(item["lat"]), float(item["lon"]))
                if pt is not None:
                    item["x"], item["y"] = pt
                    item["in_inset"] = True
        for nb in list(projected_neighbors):
            pt = _project_inset(float(nb["lat"]), float(nb["lon"]))
            if pt is not None:
                nb["x"], nb["y"] = pt
                nb["in_inset"] = True
        # neighbor labels that were dropped as off-frame may belong in the inset
        for nb_name, nb_lat, nb_lon, pop_val in resolved_neighbors:
            if any(n.get("lat") == nb_lat and n.get("lon") == nb_lon for n in projected_neighbors):
                continue
            pt = _project_inset(nb_lat, nb_lon)
            if pt is not None:
                projected_neighbors.append(
                    {"name": _short_place_label(nb_name), "lat": nb_lat, "lon": nb_lon, "x": pt[0], "y": pt[1], "in_inset": True,
                     **({"pop": pop_val} if pop_val is not None else {})}
                )

    projected_pins: list[dict[str, Any]] = []
    for idx, (pname, plat, plon) in enumerate(resolved_pins):
        if idx in inset_subject_idx:
            pt = _project_inset(plat, plon)
            if pt is not None:
                projected_pins.append({"name": pname, "lat": plat, "lon": plon, "x": pt[0], "y": pt[1], "rank": idx + 1, "in_inset": True})
                continue
        px, py = _project(plat, plon, view_lat, view_lon, view_zoom)
        if safe.contains(px, py, margin=40):
            projected_pins.append({"name": pname, "lat": plat, "lon": plon, "x": px, "y": py, "rank": idx + 1})
        else:
            framing_notes.append(f"pin '{pname}' outside frame; omitted")

    # ---- 4b. Administrative boundary lines (drawn between backdrop and red highlight) -------
    boundary_overlay: dict[str, Any] | None = None
    boundary_spec = thumbnail_spec.get("boundary_overlay")
    if uses_bright_map and not split_mode and isinstance(boundary_spec, dict) and boundary_spec.get("mode", "auto") != "off":
        blocked: list[tuple[float, float, float, float]] = [(0.0, 0.0, 1920.0, safe.y0 - 20.0)]  # headline band
        if inset_props is not None:
            blocked.append((inset_props["x"] - 20, inset_props["y"] - 20, inset_props["x"] + inset_props["w"] + 20, inset_props["y"] + inset_props["h"] + 20))
        for poly in target_region_polys + secondary_region_polys:
            if poly:
                xs = [pt[0] for pt in poly]
                ys = [pt[1] for pt in poly]
                blocked.append((min(xs) - 30, min(ys) - 30, max(xs) + 30, max(ys) + 30))
        for nb in projected_neighbors:
            blocked.append((nb["x"] - 130, nb["y"] - 60, nb["x"] + 130, nb["y"] + 60))
        for it in projected_compare_items:
            blocked.append((it["x"] - 170, it["y"] - 220, it["x"] + 170, it["y"] + 80))
        for pin in projected_pins:
            blocked.append((pin["x"] - 110, pin["y"] - 60, pin["x"] + 110, pin["y"] + 60))
        if target_centroid:
            # callout box under the focus marker
            blocked.append((target_centroid["x"] - 230, target_centroid["y"], target_centroid["x"] + 230, target_centroid["y"] + 260))
        try:
            boundary_overlay = build_boundary_overlay(
                boundary_spec,
                view_lat=view_lat,
                view_lon=view_lon,
                view_zoom=view_zoom,
                n03_dir=n03_dir,
                n03_url_template=n03_url_tpl,
                enable_network=enable_network,
                timeout_sec=timeout_sec,
                blocked_boxes=blocked,
            )
        except Exception as exc:  # noqa: BLE001 - decorative layer; never fail the thumbnail
            framing_notes.append(f"boundary overlay skipped: {type(exc).__name__}: {exc}")
            boundary_overlay = None
        if boundary_overlay:
            framing_notes.append(
                f"boundary overlay: {len(boundary_overlay['lines'])} line(s), "
                f"{len(boundary_overlay['labels'])} label(s) via {boundary_overlay['source']}"
            )
            credit = boundary_overlay.get("credit") or ""
            if credit and credit.split(":")[0] not in backdrop_credit and "国土数値情報" not in backdrop_credit:
                backdrop_credit = f"{backdrop_credit} / {credit}" if backdrop_credit else credit

    eff_spec = copy.deepcopy(thumbnail_spec)
    eff_spec["illustration_elements"] = ill_spec
    if motif == "compare_buildings":
        eff_spec["illustration_elements"]["pointer_arrow"] = False

    props: dict[str, Any] = {
        "spec": eff_spec,
        "scene": sel_scene,
        "sceneGeo": aligned_geo,
        "backdropFallback": "" if uses_bright_map else map_data.get("gsi_backdrop", ""),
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
        "projectedPins": projected_pins,
        **({"insetMap": inset_props} if inset_props else {}),
        **({"boundaryOverlay": boundary_overlay} if boundary_overlay else {}),
        "videoTitle": script_data.get("video_title", ""),
        "targetPlace": target_place,
        "assetBase": "run_assets",
        "mapView": {"lat": round(view_lat, 6), "lon": round(view_lon, 6), "zoom": view_zoom},
    }

    if split_mode:
        panels = _build_split_panels(
            resolved_compare[:2],
            run_paths=run_paths,
            gsi_cfg=gsi_cfg,
            tile_url_tpl=tile_url_tpl,
            tile_cache_dir=tile_cache_dir,
            vector_cache_dir=vector_cache_dir,
            n03_dir=n03_dir,
            n03_url_tpl=n03_url_tpl,
            timeout_sec=timeout_sec,
            enable_network=enable_network,
            notes=framing_notes,
        )
        if len(panels) == 2:
            props["splitPanels"] = panels
            # The panels replace the shared map: nothing may be drawn on the (unused) wide map.
            props["targetRegionOverlayPath"] = ""
            props["targetRegionPolygons"] = []
            props.pop("targetRegionCentroid", None)
            props["secondaryRegionOverlayPath"] = ""
            props["secondaryRegionPolygons"] = []
            props.pop("secondaryRegionCentroid", None)
            props.pop("insetMap", None)
            props.pop("boundaryOverlay", None)
            props["projectedNeighborCities"] = []
            props["projectedPins"] = []
            props["projectedCompareItems"] = [
                {**it, "x": pn["centroid"]["x"], "y": pn["centroid"]["y"], "in_inset": False}
                for pn in panels
                for it in projected_compare_items
                if it.get("label") == pn["label"]
            ]
            winner = next(pn for pn in panels if pn["winner"])
            props["targetFocusPoint"] = {**winner["centroid"], "lat": winner["lat"], "lon": winner["lon"]}
            props["mapView"] = {"lat": winner["view"]["lat"], "lon": winner["view"]["lon"], "zoom": winner["view"]["zoom"]}
            credit = "地図: 国土地理院 地理院タイル（色別標高図）を加工"
            if any(pn.get("geometry_source") == "mlit_n03" for pn in panels):
                credit += " / 行政区域: 国土数値情報"
            props["resolvedBackdropCredit"] = credit
        else:
            framing_notes.append("split-screen panels unavailable; kept the shared map")

    # ---- 5. Consistency gate: never point at something that is not on the map ---------------
    issues = validate_thumbnail_geometry(props, safe) if uses_bright_map else []
    if issues:
        if any("highlight region" in i or "centroid" in i for i in issues):
            props["targetRegionOverlayPath"] = ""
            props["targetRegionPolygons"] = []
            props.pop("targetRegionCentroid", None)
        if any("focus point" in i or "centroid" in i or "highlight region" in i for i in issues):
            eff_spec["illustration_elements"]["pointer_arrow"] = False
        props["projectedCompareItems"] = [
            it
            for it in props["projectedCompareItems"]
            if it.get("in_inset") or safe.contains(float(it["x"]), float(it["y"]), margin=60)
        ]
    props["framingReport"] = {
        "subjects": len(subjects),
        "motif": motif,
        "issues": issues,
        "remaining_issues": validate_thumbnail_geometry(props, safe) if uses_bright_map else [],
        "notes": framing_notes,
    }
    return props


def _split_winner_index(items: list[dict[str, Any]]) -> int:
    """Which compare item gets the red/yellow emphasis: explicit `highlight`, else the larger number."""
    flagged = [i for i, it in enumerate(items) if it.get("highlight")]
    if len(flagged) == 1:
        return flagged[0]
    from src.assets.title_optimizer import parse_jp_quantities

    vals = [max(parse_jp_quantities(str(it.get("tag_text") or "")) or [float("-inf")]) for it in items]
    return max(range(len(items)), key=lambda i: vals[i]) if any(v != float("-inf") for v in vals) else 0


def _build_split_panels(
    resolved: list[tuple[dict[str, Any], float, float]],
    *,
    run_paths: RunPaths,
    gsi_cfg: dict[str, Any],
    tile_url_tpl: str,
    tile_cache_dir: Path | None,
    vector_cache_dir: Path,
    n03_dir: Path,
    n03_url_tpl: str,
    timeout_sec: int,
    enable_network: bool,
    notes: list[str],
) -> list[dict[str, Any]]:
    """Two city-zoom panels (west on the left) with outline polygons on the 1920x1080 canvas."""
    ordered = sorted(resolved, key=lambda r: r[2])  # west → east reads like the map
    winner_idx = _split_winner_index([it for it, _, _ in ordered])
    spec_rel = get_layer_spec(gsi_cfg, "relief")
    resolved_rings: list[tuple[list[list[tuple[float, float]]], str]] = []
    for item, lat, lon in ordered:
        label = str(item.get("label") or "").strip()
        hit = lookup_city(label) if label else None
        rings: list[list[tuple[float, float]]] = []
        geom_src = "none"
        if label:
            try:
                rings, geom_src = resolve_region_polygons(
                    label,
                    canvas_bbox_latlon(lat, lon, 9, 1920, 1080, pad_px=0.0),
                    enable_network=enable_network,
                    cache_dir=vector_cache_dir,
                    timeout_sec=timeout_sec,
                    prefecture_hint=str((hit or {}).get("prefecture") or ""),
                    n03_dir=n03_dir,
                    n03_url_template=n03_url_tpl,
                )
            except Exception as exc:  # noqa: BLE001 - outline is best effort; the pin still shows
                notes.append(f"split panel '{label}': outline lookup failed ({type(exc).__name__})")
        # Keep only rings near the city (N03 name clashes, exclaves far away).
        rings = [r for r in rings if r and min(abs(p[0] - lat) + abs(p[1] - lon) for p in r) < 0.6]
        resolved_rings.append((rings, geom_src))

    # One shared scale: the bigger city fills its box, the smaller one shows how much smaller it is.
    zooms = [
        split_panel_zoom(subject_points_from_rings(rings) or [(lat, lon)], SPLIT_SUBJECT_BOX[side])
        for side, ((rings, _), (_, lat, lon)) in enumerate(zip(resolved_rings, ordered))
    ]
    shared_zoom = min(zooms)
    panels: list[dict[str, Any]] = []
    for side, (item, lat, lon) in enumerate(ordered):
        label = str(item.get("label") or "").strip()
        rings, geom_src = resolved_rings[side]
        pts = subject_points_from_rings(rings) or [(lat, lon)]
        fr = fit_split_panel(pts, SPLIT_SUBJECT_BOX[side], zoom=shared_zoom)
        notes.extend(fr.notes)
        name = (
            f"thumb_split_{side}_z{fr.zoom}_{fr.image_w}_{fr.lat:.3f}_{fr.lon:.3f}".replace("-", "m").replace(".", "_")
            + ".png"
        )
        rep = build_seamless_backdrop(
            view_lat=fr.lat,
            view_lon=fr.lon,
            zoom=int(fr.zoom),
            output_path=run_paths.maps_dir / name,
            width=fr.image_w,
            height=fr.image_h,
            tile_url_template=tile_url_tpl,
            tile_cache_dir=tile_cache_dir,
            timeout_sec=timeout_sec,
            ext=str(spec_rel.get("ext", "png")),
            enable_network=enable_network,
        )
        off_x = float(SPLIT_PANEL_X[side])
        polys: list[list[list[float]]] = []
        for ring in rings:
            xy = [fr.project(a, b) for a, b in ring]
            simp = douglas_peucker_xy(xy, epsilon_px=1.0)
            if len(simp) >= 4:
                polys.append([[round(x + off_x, 2), round(y, 2)] for x, y in simp])
        px, py = fr.project(lat, lon)
        centroid = {"x": round(px + off_x, 2), "y": round(py, 2)}
        if polys:
            big = max(polys, key=len)
            xs = [q[0] for q in big]
            ys = [q[1] for q in big]
            centroid = {"x": round((min(xs) + max(xs)) / 2, 2), "y": round((min(ys) + max(ys)) / 2, 2)}
        panels.append(
            {
                "side": "left" if side == 0 else "right",
                "x": off_x,
                "w": SPLIT_PANEL_W,
                "h": SPLIT_PANEL_H,
                "imagePath": f"04_assets/maps/{name}",
                "label": label,
                "tagText": str(item.get("tag_text") or ""),
                "winner": side == winner_idx,
                "polygons": polys,
                "centroid": centroid,
                "lat": lat,
                "lon": lon,
                "view": {"lat": round(fr.lat, 6), "lon": round(fr.lon, 6), "zoom": int(fr.zoom), "scale": round(fr.scale, 4)},
                "geometry_source": geom_src,
            }
        )
        notes.append(f"split panel {side + 1}: {label} z{fr.zoom} ({geom_src}, backdrop {rep.get('mode')})")
    return panels


def _slug_ascii(text: str) -> str:
    raw = re.sub(r"[^a-zA-Z0-9_-]+", "", text or "")
    if raw:
        return raw[:24]
    import hashlib

    return hashlib.sha1((text or "x").encode("utf-8")).hexdigest()[:10]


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
    output_path: Path | None = None,
    props_name: str = "thumbnail_props.json",
    stage_assets: bool = True,
    props_payload: dict[str, Any] | None = None,
) -> Path:
    """Render one 1280x720 PNG thumbnail via `remotion still ThumbnailComposition`."""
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

    out_file = output_path or run_paths.thumbnail_file
    if props_payload is None:
        props_payload = build_thumbnail_props(
            cfg,
            run_paths,
            thumbnail_spec,
            enable_network=enable_network,
        )
    if stage_assets:
        shared_audio_rel = str(cfg.assets.get("audio", {}).get("shared_dir") or "assets/audio")
        stage_assets_for_remotion(run_paths, remotion_dir, shared_audio_dir=cfg.resolve_path(shared_audio_rel))

    props_file = run_paths.logs_dir / props_name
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
        str(out_file),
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
    log_name = props_name.replace("_props", "_render").replace(".json", ".log")
    (run_paths.logs_dir / log_name).write_text(
        f"CMD: {' '.join(cmd)}\nRETURN: {proc.returncode}\n\n=== STDOUT ===\n{proc.stdout}\n\n=== STDERR ===\n{proc.stderr}\n",
        encoding="utf-8",
    )

    if proc.returncode != 0 or not out_file.exists():
        raise RuntimeError(
            f"Remotion thumbnail still failed (code={proc.returncode}). Check {run_paths.logs_dir / log_name}"
        )
    return out_file


def run_thumbnail_stage(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    *,
    offline: bool = False,
    force_spec: bool = False,
    use_managed_browser: bool | None = None,
    agy_runner: BaseLLMRunner | None = None,
    render_only: bool = False,
) -> Path:
    """Generate 06_thumbnail.json (2-3 variants), render out/thumbnail_<n>.png, pick the best CTR one.

    ``force_spec`` (``--regenerate``) always asks the LLM for fresh variants + titles;
    ``render_only`` re-renders an existing 06_thumbnail.json with the current layout rules (no LLM).
    Every variant gets its own art direction (``diversify_variants``) and a CTR score
    (``src/assets/thumbnail_ctr.py``: copy rules + rendered-image QA + the LLM estimate); the winner
    becomes ``recommended_index`` and ``out/thumbnail.png`` -- the file the YouTube upload sends.
    """
    from src.assets.thumbnail_ctr import pick_best, score_variant

    if render_only and not run_paths.thumbnail_spec_file.exists():
        raise FileNotFoundError(
            f"--render-only needs {run_paths.thumbnail_spec_file}; run 'thumbnail' (or --regenerate) first."
        )
    spec = generate_thumbnail_spec(
        cfg,
        run_paths,
        offline=offline or render_only,
        force=force_spec and not render_only,
        agy_runner=agy_runner,
    )
    variants = diversify_variants([v for v in (spec.get("variants") or [spec]) if isinstance(v, dict)])
    llm_rec = int(spec.get("recommended_index") or 0)
    rendered: dict[int, Path] = {}
    errors: dict[int, str] = {}
    framing: list[dict[str, Any]] = []

    # Phase 1: build every variant's props first (they write new backdrop/overlay PNGs into
    # 04_assets/maps), then stage assets for Remotion once so every file is reachable.
    prepared: dict[int, dict[str, Any]] = {}
    for idx, variant in enumerate(variants):
        try:
            prepared[idx] = build_thumbnail_props(cfg, run_paths, variant, enable_network=not offline)
            framing.append(
                {"index": idx + 1, "concept": variant.get("concept"), **(prepared[idx].get("framingReport") or {})}
            )
        except Exception as exc:  # noqa: BLE001 - keep the remaining variants
            errors[idx] = f"{type(exc).__name__}: {exc}"
    if prepared:
        remotion_dir = cfg.resolve_path(cfg.video.get("remotion_dir", "remotion"))
        shared_audio_rel = str(cfg.assets.get("audio", {}).get("shared_dir") or "assets/audio")
        stage_assets_for_remotion(run_paths, remotion_dir, shared_audio_dir=cfg.resolve_path(shared_audio_rel))

    # Phase 2: render each variant still.
    for idx, props in prepared.items():
        try:
            rendered[idx] = render_thumbnail_still(
                cfg,
                run_paths,
                variants[idx],
                use_managed_browser=use_managed_browser,
                enable_network=not offline,
                output_path=run_paths.out_dir / f"thumbnail_{idx + 1}.png",
                props_name=f"thumbnail_props_{idx + 1}.json",
                stage_assets=False,
                props_payload=props,
            )
        except Exception as exc:  # noqa: BLE001 - keep rendering the remaining variants
            errors[idx] = f"{type(exc).__name__}: {exc}"

    if not rendered:
        raise RuntimeError(f"All thumbnail variants failed to render: {errors}")

    # Phase 3: CTR scoring on the rendered frames and selection of out/thumbnail.png.
    plan_data = json.loads(run_paths.plan_file.read_text(encoding="utf-8")) if run_paths.plan_file.exists() else {}
    theme = (plan_data or {}).get("theme") or {}
    places = [str(theme.get("target_place") or "")] + [str(x) for x in theme.get("featured_places") or []]
    opening_text = _opening_narration(run_paths)
    scores: dict[int, dict[str, Any]] = {}
    for idx in rendered:
        scores[idx] = score_variant(
            variants[idx],
            prepared.get(idx),
            rendered[idx],
            genre=_run_genre(run_paths),
            places=places,
            video_title=str(theme.get("title") or ""),
            opening_text=opening_text,
        )
        variants[idx]["ctr"] = scores[idx]
    best_idx = pick_best(scores, llm_recommended=llm_rec)
    shutil.copy2(rendered[best_idx], run_paths.thumbnail_file)
    bd = scores[best_idx]["breakdown"]
    reason = (
        f"variant {best_idx + 1} ({variants[best_idx].get('concept')}) scored {scores[best_idx]['score']} "
        f"(rules {bd.get('rules')}, render {bd.get('render')}"
        + (f", llm {bd['llm']}" if "llm" in bd else "")
        + ")"
    )
    stored = normalize_thumbnail_payload({**spec, "variants": variants, "recommended_index": best_idx})
    stored["ctr_selection"] = {
        "method": "rules45+render40+llm15",
        "selected_index": best_idx,
        "scores": [scores[i]["score"] if i in scores else 0.0 for i in range(len(variants))],
        "reason": reason,
    }
    run_paths.thumbnail_spec_file.write_text(json.dumps(stored, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[thumbnail] CTR pick: {reason}", flush=True)

    report = {
        "variants": framing,
        "render_errors": errors,
        "ctr": {str(i + 1): scores[i] for i in scores},
        "selected": best_idx + 1,
    }
    (run_paths.logs_dir / "thumbnail_framing_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    write_youtube_metadata_outputs(cfg, run_paths, thumbnail_spec=stored)
    _append_thumbnail_selection(run_paths, variants, scores, best_idx)
    save_run_meta(
        run_paths,
        {
            "thumbnail_spec_file": str(run_paths.thumbnail_spec_file),
            "thumbnail_file": str(run_paths.thumbnail_file),
            "thumbnail_variants": [str(rendered[i]) for i in sorted(rendered)],
            "thumbnail_recommended_index": best_idx,
            "thumbnail_ctr_scores": {str(i + 1): scores[i]["score"] for i in scores},
            "thumbnail_size_bytes": run_paths.thumbnail_file.stat().st_size,
            "youtube_metadata_file": str(run_paths.youtube_metadata_file),
        },
    )
    return run_paths.thumbnail_file


def _genre_title_rule(run_paths: RunPaths, plan_data: dict[str, Any] | None) -> str:
    from src.assets.title_optimizer import GENRE_HEAD_RULES, infer_genre

    genre = _run_genre(run_paths) or infer_genre(plan_data)
    rule = GENRE_HEAD_RULES.get(genre)
    return f"`{genre}` = 冒頭に「{rule['label']}」" if rule else "冒頭に地名＋数字＋問い／逆説"


def _run_genre(run_paths: RunPaths) -> str:
    for path in (run_paths.logs_dir / "theme_selection.json", run_paths.meta_file):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        g = (data.get("selected_theme") or {}).get("genre") or data.get("genre")
        if g:
            return str(g)
    # Older runs (and --theme runs) have no genre: fall back to the plan's format_type.
    try:
        from src.assets.title_optimizer import infer_genre

        return infer_genre(json.loads(run_paths.plan_file.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        return ""


def _opening_narration(run_paths: RunPaths, scenes: int = 2) -> str:
    """Narration of the first scenes (≈ first 30 s) — where the thumbnail's number must be paid off."""
    try:
        script = json.loads(run_paths.script_file.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return ""
    return "".join(str(s.get("narration") or "") for s in (script.get("scenes") or [])[:scenes] if isinstance(s, dict))


THUMB_SELECTION_MARKER = "■ サムネイル（CTRスコアで自動選定"


def _append_thumbnail_selection(
    run_paths: RunPaths, variants: list[dict[str, Any]], scores: dict[int, dict[str, Any]], best_idx: int
) -> None:
    """Add (or replace) the CTR comparison of the variants in out/youtube_post.txt."""
    post = run_paths.youtube_post_file
    lines = [THUMB_SELECTION_MARKER + "。アップロードされるのは ★ の案）"]
    for i, v in enumerate(variants):
        if i not in scores:
            continue
        mark = "★" if i == best_idx else "・"
        notes = "、".join(scores[i]["notes"][:3]) or "問題なし"
        lines.append(
            f"{mark} 案{i + 1} [{v.get('concept')}] {v.get('top_hook', '')}／{v.get('bottom_impact', '')}"
            f" → {scores[i]['score']}点（{notes}） thumbnail_{i + 1}.png"
        )
    try:
        existing = post.read_text(encoding="utf-8") if post.is_file() else ""
        if THUMB_SELECTION_MARKER in existing:
            existing = existing[: existing.index(THUMB_SELECTION_MARKER)]
        post.write_text(existing.rstrip() + "\n\n" + "\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        pass
