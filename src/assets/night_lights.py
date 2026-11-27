"""Night-light urban radiance texture generator and census-backed map data builder."""

from __future__ import annotations

import hashlib
import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageOps

from src.assets.japan_geo import (
    douglas_peucker_xy,
    get_prefecture_record,
    load_japan_prefectures,
    normalize_prefecture_name,
    project_to_canvas,
)

DEFAULT_NIGHT_LIGHT_DISCLAIMER = "※ 夜景の光は国勢調査等の人口・統計データに基づくイメージ表現です"
_CITIES_JSON_PATH = Path(__file__).resolve().parent / "data" / "japan_cities.json"


@lru_cache(maxsize=1)
def load_japan_cities() -> list[dict[str, Any]]:
    """Load bundled Japanese cities & 2020 Census population dataset."""
    if not _CITIES_JSON_PATH.is_file():
        return []
    raw = json.loads(_CITIES_JSON_PATH.read_text(encoding="utf-8"))
    cities = raw.get("cities", [])
    return cities if isinstance(cities, list) else []


def lookup_city(name: str) -> dict[str, Any] | None:
    """Resolve a city or urban hub by exact name, short_name, stripped suffix, or prefecture seat."""
    clean = (name or "").strip()
    if not clean:
        return None
    cities = load_japan_cities()

    def _norm(val: str) -> str:
        s = (val or "").strip()
        for suffix in ("特別区部", "都市圏", "市", "区", "圏"):
            if s.endswith(suffix) and len(s) > len(suffix):
                s = s[: -len(suffix)]
        return s

    target_norm = _norm(clean)
    for c in cities:
        if c.get("name") == clean or c.get("short_name") == clean:
            return c
    for c in cities:
        if _norm(str(c.get("name", ""))) == target_norm or _norm(str(c.get("short_name", ""))) == target_norm:
            return c

    # Fallback to prefecture capital / largest city in that prefecture
    pref_name = normalize_prefecture_name(clean)
    if pref_name:
        matches = [c for c in cities if c.get("prefecture") == pref_name]
        if matches:
            return max(matches, key=lambda item: int(item.get("pop", 0)))
    return None


def _city_population_weight(pop: int) -> float:
    """Log-scaled visual brightness weight in [0.10, 1.0] based on city population."""
    clamped = max(15_000, int(pop))
    return min(1.0, max(0.10, (math.log10(clamped) - 4.10) / 2.90))


def _deterministic_suburban_offsets(name: str, count: int, max_radius_px: float) -> list[tuple[float, float, float]]:
    """Generate stable deterministic offsets for realistic metropolitan glow clusters."""
    digest = hashlib.sha256(name.encode("utf-8")).digest()
    out: list[tuple[float, float, float]] = []
    for i in range(count):
        b0 = digest[(i * 3) % len(digest)]
        b1 = digest[(i * 3 + 1) % len(digest)]
        b2 = digest[(i * 3 + 2) % len(digest)]
        angle = (b0 / 255.0) * math.tau
        dist = max_radius_px * (0.28 + 0.72 * (b1 / 255.0))
        scale = 0.28 + 0.42 * (b2 / 255.0)
        out.append((math.cos(angle) * dist, math.sin(angle) * dist, scale))
    return out


def build_night_light_texture(
    *,
    center_lat: float,
    center_lon: float,
    zoom: float,
    width: int = 1920,
    height: int = 1080,
    output_path: Path,
    viirs_backdrop_path: Path | None = None,
    highlight_prefectures: list[str] | None = None,
    dim_non_highlighted: bool = False,
) -> Path:
    """Render a deep dark ocean/land backdrop with optional VIIRS Black Marble and Census-weighted urban radiance."""
    hl_set = {normalize_prefecture_name(p) for p in (highlight_prefectures or []) if normalize_prefecture_name(p)}
    prefs = load_japan_prefectures()
    cities = load_japan_cities()

    # 1. Deep night ocean base & subtle landmass relief mask
    base = Image.new("RGB", (width, height), (4, 7, 14))
    land_mask = Image.new("L", (width, height), 0)
    base_draw = ImageDraw.Draw(base)
    mask_draw = ImageDraw.Draw(land_mask)

    for pref in prefs:
        is_hl = pref.get("name") in hl_set
        land_fill = (16, 23, 39) if is_hl else (9, 15, 29)
        for ring in pref.get("polygons", []):
            pts = [
                project_to_canvas(float(lat), float(lon), center_lat, center_lon, zoom, width, height)
                for lat, lon in ring
            ]
            if len(pts) < 3:
                continue
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            if max(xs) < -180 or min(xs) > width + 180 or max(ys) < -180 or min(ys) > height + 180:
                continue
            base_draw.polygon(pts, fill=land_fill)
            mask_draw.polygon(pts, fill=255)

    # 2. Optional NASA GIBS VIIRS Black Marble satellite night-lights blend
    if viirs_backdrop_path is not None and viirs_backdrop_path.is_file():
        try:
            with Image.open(viirs_backdrop_path) as raw_viirs:
                viirs_rgb = raw_viirs.convert("RGB")
            if viirs_rgb.size != (width, height):
                viirs_rgb = viirs_rgb.resize((width, height), Image.Resampling.BILINEAR)
            lum = viirs_rgb.convert("L")
            # Suppress dark sensor noise over ocean while boosting warm golden radiance
            cleaned = lum.point(lambda v: 0 if v < 18 else min(255, int(((v - 18) / 237.0) ** 0.82 * 255)))
            colored_viirs = ImageOps.colorize(
                cleaned,
                black="#000000",
                mid="#C97318",
                white="#FFF5CC",
            ).convert("RGB")
            # Dampen sea reflection heavily via blurred land mask
            coastal_mask = land_mask.filter(ImageFilter.GaussianBlur(radius=6))
            coastal_weight = coastal_mask.point(lambda v: 58 if v < 12 else int(58 + 162 * (v / 255.0)))
            black_layer = Image.new("RGB", (width, height), (0, 0, 0))
            masked_viirs = Image.composite(colored_viirs, black_layer, coastal_weight)
            base = ImageChops.screen(base, masked_viirs)
        except Exception:  # noqa: BLE001
            pass

    # 3. Population-weighted multi-scale urban radiance layers
    wide_halo = Image.new("RGB", (width, height), (0, 0, 0))
    mid_glow = Image.new("RGB", (width, height), (0, 0, 0))
    bright_core = Image.new("RGB", (width, height), (0, 0, 0))
    draw_wide = ImageDraw.Draw(wide_halo)
    draw_mid = ImageDraw.Draw(mid_glow)
    draw_core = ImageDraw.Draw(bright_core)

    zoom_scale = max(0.60, min(2.1, 2.0 ** ((zoom - 6.0) * 0.40)))

    for city in cities:
        px, py = project_to_canvas(
            float(city["lat"]),
            float(city["lon"]),
            center_lat,
            center_lon,
            zoom,
            width,
            height,
        )
        if px < -140 or px > width + 140 or py < -140 or py > height + 140:
            continue

        pop = int(city.get("pop", 50_000))
        w = _city_population_weight(pop)
        is_hl = city.get("prefecture") in hl_set
        atten = 0.46 if (dim_non_highlighted and hl_set and not is_hl) else 1.0
        ew = w * atten

        r_wide = max(7.0, (9.0 + 30.0 * (w ** 1.35)) * zoom_scale)
        r_mid = max(3.5, (4.2 + 13.5 * (w ** 1.25)) * zoom_scale)
        r_core = max(1.8, (1.8 + 4.8 * (w ** 1.15)) * zoom_scale)

        wide_col = (
            min(255, int(198 * ew)),
            min(255, int(96 * ew)),
            min(255, int(16 * ew)),
        )
        mid_col = (
            min(255, int(255 * ew)),
            min(255, int(176 * ew)),
            min(255, int(58 * ew)),
        )
        core_col = (
            min(255, int(255 * max(0.35, ew))),
            min(255, int((236 + 19 * w) * max(0.35, ew))),
            min(255, int((185 + 68 * w) * max(0.35, ew))),
        )

        draw_wide.ellipse((px - r_wide, py - r_wide, px + r_wide, py + r_wide), fill=wide_col)
        draw_mid.ellipse((px - r_mid, py - r_mid, px + r_mid, py + r_mid), fill=mid_col)
        draw_core.ellipse((px - r_core, py - r_core, px + r_core, py + r_core), fill=core_col)

        # Organic metropolitan belt micro-clusters strictly within land mask
        tier = str(city.get("tier", "regional"))
        sub_count = 7 if tier == "metro" else (4 if tier == "major" else 0)
        if sub_count > 0:
            spread = (26.0 if tier == "metro" else 16.0) * zoom_scale
            for dx, dy, sub_s in _deterministic_suburban_offsets(str(city["name"]), sub_count, spread):
                sx = px + dx
                sy = py + dy
                ix = int(round(sx))
                iy = int(round(sy))
                if 0 <= ix < width and 0 <= iy < height and land_mask.getpixel((ix, iy)) == 0:
                    continue
                sw = ew * sub_s
                sr_mid = max(2.2, r_mid * 0.55 * sub_s)
                sr_core = max(1.2, r_core * 0.60 * sub_s)
                draw_mid.ellipse(
                    (sx - sr_mid, sy - sr_mid, sx + sr_mid, sy + sr_mid),
                    fill=(min(255, int(235 * sw)), min(255, int(146 * sw)), min(255, int(44 * sw))),
                )
                draw_core.ellipse(
                    (sx - sr_core, sy - sr_core, sx + sr_core, sy + sr_core),
                    fill=(min(255, int(255 * sw)), min(255, int(224 * sw)), min(255, int(156 * sw))),
                )

    wide_blurred = wide_halo.filter(ImageFilter.GaussianBlur(radius=max(8.0, 15.0 * zoom_scale)))
    mid_blurred = mid_glow.filter(ImageFilter.GaussianBlur(radius=max(3.5, 6.5 * zoom_scale)))
    core_blurred = bright_core.filter(ImageFilter.GaussianBlur(radius=1.3))

    composited = ImageChops.screen(base, wide_blurred)
    composited = ImageChops.screen(composited, mid_blurred)
    composited = ImageChops.screen(composited, core_blurred)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    composited.save(output_path, format="PNG")
    return output_path


def build_night_light_scene_data(
    *,
    night_spec: dict[str, Any],
    center_lat: float,
    center_lon: float,
    zoom: float,
    width: int = 1920,
    height: int = 1080,
    texture_rel_path: str = "",
    used_viirs: bool = False,
) -> dict[str, Any]:
    """Project boundaries, animated city dots, featured hub callouts, stats, and disclaimers."""
    raw_hl = [str(p) for p in (night_spec.get("highlight_prefectures") or []) if str(p).strip()]
    hl_set = {normalize_prefecture_name(p) for p in raw_hl if normalize_prefecture_name(p)}
    dim_non_highlighted = bool(night_spec.get("dim_non_highlighted", False))

    prefecture_outlines: list[dict[str, Any]] = []
    for pref in load_japan_prefectures():
        proj_polys: list[list[list[float]]] = []
        any_in_frame = False
        for ring in pref.get("polygons", []):
            xy_ring = [
                project_to_canvas(float(lat), float(lon), center_lat, center_lon, zoom, width, height)
                for lat, lon in ring
            ]
            simp = douglas_peucker_xy(xy_ring, epsilon_px=1.6)
            if len(simp) < 4:
                continue
            if any(-120.0 <= px <= width + 120.0 and -120.0 <= py <= height + 120.0 for px, py in simp):
                any_in_frame = True
            proj_polys.append([[round(px, 2), round(py, 2)] for px, py in simp])
        if not any_in_frame or not proj_polys:
            continue
        c_lat, c_lon = pref.get("centroid", [36.0, 138.0])
        cx, cy = project_to_canvas(float(c_lat), float(c_lon), center_lat, center_lon, zoom, width, height)
        prefecture_outlines.append(
            {
                "name": pref["name"],
                "short_name": pref["short_name"],
                "is_highlighted": pref["name"] in hl_set,
                "centroid_x": cx,
                "centroid_y": cy,
                "polygons": proj_polys,
            }
        )

    city_lights: list[dict[str, Any]] = []
    for city in sorted(load_japan_cities(), key=lambda c: int(c.get("pop", 0)), reverse=True):
        px, py = project_to_canvas(
            float(city["lat"]),
            float(city["lon"]),
            center_lat,
            center_lon,
            zoom,
            width,
            height,
        )
        if not (-20.0 <= px <= width + 20.0 and -20.0 <= py <= height + 20.0):
            continue
        pop = int(city.get("pop", 50_000))
        is_hl = city.get("prefecture") in hl_set
        city_lights.append(
            {
                "name": city["short_name"],
                "x": px,
                "y": py,
                "pop": pop,
                "intensity": round(_city_population_weight(pop), 3),
                "is_highlighted": is_hl,
            }
        )
        if len(city_lights) >= 150:
            break

    featured_cities: list[dict[str, Any]] = []
    for idx, fc in enumerate(night_spec.get("featured_cities") or []):
        name = str(fc.get("name") or "").strip()
        if not name:
            continue
        lat = fc.get("lat")
        lon = fc.get("lon")
        matched_city = lookup_city(name)
        if lat is None or lon is None:
            if matched_city is not None:
                lat = float(matched_city["lat"])
                lon = float(matched_city["lon"])
            else:
                pref_rec = get_prefecture_record(name)
                if pref_rec is None:
                    continue
                lat, lon = float(pref_rec["centroid"][0]), float(pref_rec["centroid"][1])
        fx, fy = project_to_canvas(float(lat), float(lon), center_lat, center_lon, zoom, width, height)
        pop_label = str(fc.get("population_label") or "").strip()
        if not pop_label and matched_city is not None:
            pop_val = int(matched_city["pop"])
            if pop_val >= 10_000:
                pop_label = f"約{round(pop_val / 10_000):,}万人"
        featured_cities.append(
            {
                "name": name,
                "lat": float(lat),
                "lon": float(lon),
                "x": fx,
                "y": fy,
                "population_label": pop_label,
                "note": str(fc.get("note") or "").strip(),
                "highlight": bool(fc.get("highlight", idx == 0)),
                "reveal_order": int(fc.get("reveal_order", idx)),
                "side": str(fc.get("side") or "auto"),
            }
        )

    comparison_stats: list[dict[str, Any]] = []
    for st in night_spec.get("comparison_stats") or []:
        comparison_stats.append(
            {
                "label": str(st.get("label") or ""),
                "value": str(st.get("value") or ""),
                "subtext": str(st.get("subtext") or ""),
                "accent_color": str(st.get("accent_color") or "amber"),
                "highlight": bool(st.get("highlight", False)),
                "side": str(st.get("side") or "right"),
            }
        )

    disclaimer = str(night_spec.get("imagery_disclaimer") or "").strip() or DEFAULT_NIGHT_LIGHT_DISCLAIMER

    return {
        "eyebrow": str(night_spec.get("eyebrow") or "NIGHT LIGHTS & URBAN DISTRIBUTION").strip(),
        "highlight_region_label": str(night_spec.get("highlight_region_label") or "").strip(),
        "highlight_prefectures": sorted(hl_set),
        "dim_non_highlighted": dim_non_highlighted,
        "definition_note": str(night_spec.get("definition_note") or "").strip(),
        "imagery_disclaimer": disclaimer,
        "texture_path": texture_rel_path,
        "used_viirs": bool(used_viirs),
        "prefecture_outlines": prefecture_outlines,
        "city_lights": city_lights,
        "featured_cities": featured_cities,
        "comparison_stats": comparison_stats,
    }
