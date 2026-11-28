"""Japan archipelago geometry, 47-prefecture data, Douglas-Peucker simplification, and Web Mercator helpers."""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Any

# Simplified real-world coastline polygons (lat, lon) for major Japanese islands
# Used as vector base layer and crisp overlay aligned with Web Mercator GSI tiles.
JAPAN_ISLANDS: list[dict[str, object]] = [
    {
        "name": "Hokkaido",
        "points": [
            (45.52, 141.94), (45.25, 142.30), (44.80, 142.65), (44.35, 143.35),
            (44.02, 144.27), (44.34, 145.33), (43.38, 145.82), (43.00, 144.38),
            (42.75, 143.65), (41.93, 143.24), (42.16, 142.77), (42.62, 141.60),
            (42.32, 140.98), (41.77, 140.73), (41.42, 140.09), (42.10, 139.88),
            (42.78, 140.23), (43.20, 140.48), (43.32, 141.00), (43.92, 141.65),
            (44.95, 141.72), (45.52, 141.94),
        ],
    },
    {
        "name": "Honshu",
        "points": [
            (41.54, 140.91), (41.25, 141.40), (40.51, 141.50), (39.64, 141.95),
            (38.90, 141.65), (38.27, 141.02), (37.82, 140.95), (36.98, 140.92),
            (36.32, 140.60), (35.73, 140.87), (35.15, 140.32), (34.92, 139.82),
            (35.30, 139.75), (35.63, 139.78), (35.44, 139.65), (35.12, 139.13),
            (34.68, 138.95), (35.02, 138.51), (34.62, 138.23), (34.68, 137.60),
            (34.72, 136.88), (35.07, 136.88), (34.48, 136.84), (33.45, 135.76),
            (34.23, 135.17), (34.69, 135.43), (34.65, 135.10), (34.55, 134.05),
            (34.38, 132.45), (33.95, 130.95), (34.42, 131.40), (34.90, 132.08),
            (35.47, 133.05), (35.50, 134.23), (35.65, 135.18), (35.78, 136.05),
            (36.56, 136.55), (37.40, 136.90), (36.78, 137.05), (36.97, 137.65),
            (37.17, 138.25), (37.92, 139.04), (38.90, 139.84), (39.72, 140.05),
            (40.00, 139.70), (40.82, 140.30), (41.20, 140.38), (41.54, 140.91),
        ],
    },
    {
        "name": "Shikoku",
        "points": [
            (34.34, 134.05), (34.18, 134.62), (33.83, 134.74), (33.24, 134.18),
            (33.55, 133.53), (32.73, 133.02), (33.22, 132.56), (33.44, 132.10),
            (33.85, 132.75), (34.12, 133.65), (34.34, 134.05),
        ],
    },
    {
        "name": "Kyushu",
        "points": [
            (33.95, 130.95), (33.60, 131.65), (33.24, 131.61), (32.58, 131.70),
            (31.91, 131.45), (31.38, 131.05), (31.02, 130.66), (31.60, 130.56),
            (31.32, 130.20), (32.05, 130.18), (32.75, 129.87), (33.17, 129.62),
            (33.59, 130.40), (33.95, 130.95),
        ],
    },
    {
        "name": "Okinawa",
        "points": [
            (26.87, 128.26), (26.58, 128.14), (26.15, 127.78), (26.08, 127.66),
            (26.35, 127.74), (26.66, 127.88), (26.87, 128.26),
        ],
    },
]

_PREFECTURES_JSON_PATH = Path(__file__).resolve().parent / "data" / "japan_prefectures.json"
_COASTLINES_JSON_PATH = Path(__file__).resolve().parent / "data" / "japan_coastlines.json"


def latlon_to_world_pixel(lat: float, lon: float, zoom: float) -> tuple[float, float]:
    """Convert WGS84 (lat, lon) to Web Mercator global pixel coordinates (256px tiles)."""
    lat_clamped = max(-85.05112878, min(85.05112878, lat))
    sin_lat = math.sin(math.radians(lat_clamped))
    scale = 256.0 * (2**zoom)
    x = ((lon + 180.0) / 360.0) * scale
    y = (0.5 - math.log((1.0 + sin_lat) / (1.0 - sin_lat)) / (4.0 * math.pi)) * scale
    return x, y


def world_pixel_to_latlon(px: float, py: float, zoom: float) -> tuple[float, float]:
    """Convert Web Mercator global pixel coordinates back to WGS84 (lat, lon)."""
    scale = 256.0 * (2**zoom)
    lon = (px / scale) * 360.0 - 180.0
    n = math.pi - 2.0 * math.pi * (py / scale)
    lat = math.degrees(math.atan(math.sinh(n)))
    return lat, lon


def latlon_to_tile(lat: float, lon: float, zoom: int) -> tuple[int, int]:
    """Convert (lat, lon) to slippy-map XYZ tile indices (tx, ty)."""
    px, py = latlon_to_world_pixel(lat, lon, zoom)
    return int(px // 256), int(py // 256)


def project_to_canvas(
    lat: float,
    lon: float,
    center_lat: float,
    center_lon: float,
    zoom: float,
    canvas_width: int = 1920,
    canvas_height: int = 1080,
) -> tuple[float, float]:
    """Project (lat, lon) to canvas coordinates centered on (center_lat, center_lon)."""
    cx, cy = latlon_to_world_pixel(center_lat, center_lon, zoom)
    px, py = latlon_to_world_pixel(lat, lon, zoom)
    return round((canvas_width / 2.0) + (px - cx), 2), round((canvas_height / 2.0) + (py - cy), 2)


def canvas_bbox_latlon(
    center_lat: float,
    center_lon: float,
    zoom: float,
    width: int = 1920,
    height: int = 1080,
    pad_px: float = 120.0,
) -> tuple[float, float, float, float]:
    """Return (south, west, north, east) WGS84 bounding box aligned with the canvas viewport."""
    cx, cy = latlon_to_world_pixel(center_lat, center_lon, zoom)
    half_w = width / 2.0 + pad_px
    half_h = height / 2.0 + pad_px
    north, west = world_pixel_to_latlon(cx - half_w, cy - half_h, zoom)
    south, east = world_pixel_to_latlon(cx + half_w, cy + half_h, zoom)
    return (
        max(-85.0, min(south, north)),
        max(-180.0, min(west, east)),
        min(85.0, max(south, north)),
        min(180.0, max(west, east)),
    )


def _point_segment_distance(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx = bx - ax
    dy = by - ay
    if dx == 0.0 and dy == 0.0:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def douglas_peucker_xy(
    points: list[tuple[float, float]],
    epsilon_px: float = 1.8,
) -> list[tuple[float, float]]:
    """Simplify a 2D polyline or closed ring in pixel coordinates using Douglas-Peucker."""
    if len(points) <= 3 or epsilon_px <= 0.0:
        return list(points)

    closed = len(points) >= 4 and points[0] == points[-1]
    work = list(points[:-1]) if closed else list(points)
    if len(work) <= 3:
        return list(points)

    keep = [False] * len(work)
    keep[0] = True
    keep[-1] = True
    stack: list[tuple[int, int]] = [(0, len(work) - 1)]

    while stack:
        start, end = stack.pop()
        if end - start <= 1:
            continue
        ax, ay = work[start]
        bx, by = work[end]
        max_dist = -1.0
        max_idx = -1
        for i in range(start + 1, end):
            d = _point_segment_distance(work[i][0], work[i][1], ax, ay, bx, by)
            if d > max_dist:
                max_dist = d
                max_idx = i
        if max_dist > epsilon_px and max_idx != -1:
            keep[max_idx] = True
            stack.append((start, max_idx))
            stack.append((max_idx, end))

    simplified = [pt for idx, pt in enumerate(work) if keep[idx]]
    if closed and simplified:
        simplified.append(simplified[0])
    return simplified


def douglas_peucker_pixels(
    points: list[dict[str, float]],
    epsilon_px: float = 2.0,
) -> list[dict[str, float]]:
    """Simplify projected route point dicts (lat/lon/x/y) in screen-pixel space."""
    if len(points) <= 3 or epsilon_px <= 0.0:
        return list(points)

    keep = [False] * len(points)
    keep[0] = True
    keep[-1] = True
    stack: list[tuple[int, int]] = [(0, len(points) - 1)]

    while stack:
        start, end = stack.pop()
        if end - start <= 1:
            continue
        ax, ay = float(points[start]["x"]), float(points[start]["y"])
        bx, by = float(points[end]["x"]), float(points[end]["y"])
        max_dist = -1.0
        max_idx = -1
        for i in range(start + 1, end):
            d = _point_segment_distance(float(points[i]["x"]), float(points[i]["y"]), ax, ay, bx, by)
            if d > max_dist:
                max_dist = d
                max_idx = i
        if max_dist > epsilon_px and max_idx != -1:
            keep[max_idx] = True
            stack.append((start, max_idx))
            stack.append((max_idx, end))

    return [pt for idx, pt in enumerate(points) if keep[idx]]


@lru_cache(maxsize=1)
def load_japan_prefectures() -> list[dict[str, Any]]:
    """Load the bundled Public-Domain 47-prefecture simplified geometry dataset."""
    if not _PREFECTURES_JSON_PATH.is_file():
        return []
    raw = json.loads(_PREFECTURES_JSON_PATH.read_text(encoding="utf-8"))
    prefs = raw.get("prefectures", [])
    return prefs if isinstance(prefs, list) else []


@lru_cache(maxsize=1)
def load_japan_coastlines() -> list[list[tuple[float, float]]]:
    """Load bundled stitched Natural Earth 10m Japan archipelago coastline polylines."""
    if not _COASTLINES_JSON_PATH.is_file():
        return []
    raw = json.loads(_COASTLINES_JSON_PATH.read_text(encoding="utf-8"))
    lines = raw.get("coastlines", [])
    out: list[list[tuple[float, float]]] = []
    for line in lines:
        if isinstance(line, list) and len(line) >= 2:
            out.append([(float(p[0]), float(p[1])) for p in line if len(p) >= 2])
    return out


@lru_cache(maxsize=1)
def _prefecture_lookup() -> dict[str, dict[str, Any]]:
    lookup: dict[str, dict[str, Any]] = {}
    for pref in load_japan_prefectures():
        for key in (pref.get("code", ""), pref.get("name", ""), pref.get("short_name", ""), pref.get("en_name", "")):
            clean = str(key).strip()
            if clean:
                lookup[clean.lower()] = pref
    return lookup


def normalize_prefecture_name(name: str) -> str:
    """Normalize a prefecture name ('新潟', 'Niigata', '京都', '北海道', etc.) to canonical Japanese."""
    clean = (name or "").strip()
    if not clean:
        return ""
    lookup = _prefecture_lookup()
    direct = lookup.get(clean.lower())
    if direct:
        return str(direct["name"])

    # Strip trailing 都/道/府/県 and retry
    stripped = clean.rstrip("都道府県").strip()
    if stripped:
        hit = lookup.get(stripped.lower())
        if hit:
            return str(hit["name"])
    return clean


def get_prefecture_record(name: str) -> dict[str, Any] | None:
    """Return the prefecture record matching a full, short, English, or code identifier."""
    canon = normalize_prefecture_name(name)
    if not canon:
        return None
    return _prefecture_lookup().get(canon.lower())


JAPAN_REGION_PREFECTURES: dict[str, tuple[str, list[str]]] = {
    "tohoku": ("東北地方", ["青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県"]),
    "hokkaido": ("北海道", ["北海道"]),
    "hokkaido_tohoku": ("北海道・東北地方", ["北海道", "青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県"]),
    "kanto": ("関東地方", ["茨城県", "栃木県", "群馬県", "埼玉県", "千葉県", "東京都", "神奈川県"]),
    "chubu": ("中部地方", ["新潟県", "富山県", "石川県", "福井県", "山梨県", "長野県", "岐阜県", "静岡県", "愛知県"]),
    "hokuriku": ("北陸地方", ["新潟県", "富山県", "石川県", "福井県"]),
    "koshinetsu": ("甲信越地方", ["新潟県", "山梨県", "長野県"]),
    "tokai": ("東海地方", ["岐阜県", "静岡県", "愛知県", "三重県"]),
    "kinki": ("近畿地方", ["三重県", "滋賀県", "京都府", "大阪府", "兵庫県", "奈良県", "和歌山県"]),
    "chugoku": ("中国地方", ["鳥取県", "島根県", "岡山県", "広島県", "山口県"]),
    "shikoku": ("四国地方", ["徳島県", "香川県", "愛媛県", "高知県"]),
    "chugoku_shikoku": ("中国・四国地方", ["鳥取県", "島根県", "岡山県", "広島県", "山口県", "徳島県", "香川県", "愛媛県", "高知県"]),
    "kyushu": ("九州地方", ["福岡県", "佐賀県", "長崎県", "熊本県", "大分県", "宮崎県", "鹿児島県"]),
    "kyushu_okinawa": ("九州・沖縄地方", ["福岡県", "佐賀県", "長崎県", "熊本県", "大分県", "宮崎県", "鹿児島県", "沖縄県"]),
    "japan_sea": ("日本海側エリア", ["北海道", "青森県", "秋田県", "山形県", "新潟県", "富山県", "石川県", "福井県", "京都府", "兵庫県", "鳥取県", "島根県", "山口県"]),
}

_REGION_ALIAS_TO_KEY: dict[str, str] = {
    "japan": "japan",
    "全国": "japan",
    "日本": "japan",
    "日本全国": "japan",
    "tohoku": "tohoku",
    "東北": "tohoku",
    "東北地方": "tohoku",
    "東北6県": "tohoku",
    "hokkaido": "hokkaido",
    "北海道": "hokkaido",
    "北海道地方": "hokkaido",
    "hokkaido_tohoku": "hokkaido_tohoku",
    "北海道・東北": "hokkaido_tohoku",
    "北海道東北": "hokkaido_tohoku",
    "kanto": "kanto",
    "関東": "kanto",
    "関東地方": "kanto",
    "首都圏": "kanto",
    "chubu": "chubu",
    "中部": "chubu",
    "中部地方": "chubu",
    "hokuriku": "hokuriku",
    "北陸": "hokuriku",
    "北陸地方": "hokuriku",
    "北陸4県": "hokuriku",
    "koshinetsu": "koshinetsu",
    "甲信越": "koshinetsu",
    "甲信越地方": "koshinetsu",
    "tokai": "tokai",
    "東海": "tokai",
    "東海地方": "tokai",
    "kinki": "kinki",
    "kansai": "kinki",
    "近畿": "kinki",
    "近畿地方": "kinki",
    "関西": "kinki",
    "関西地方": "kinki",
    "chugoku": "chugoku",
    "中国": "chugoku",
    "中国地方": "chugoku",
    "shikoku": "shikoku",
    "四国": "shikoku",
    "四国地方": "shikoku",
    "chugoku_shikoku": "chugoku_shikoku",
    "中国・四国": "chugoku_shikoku",
    "中四国": "chugoku_shikoku",
    "kyushu": "kyushu",
    "九州": "kyushu",
    "九州地方": "kyushu",
    "九州7県": "kyushu",
    "kyushu_okinawa": "kyushu_okinawa",
    "九州・沖縄": "kyushu_okinawa",
    "九州沖縄": "kyushu_okinawa",
    "japan_sea": "japan_sea",
    "日本海側": "japan_sea",
    "日本海側エリア": "japan_sea",
}


def resolve_choropleth_scope(
    scope: str = "",
    region_name: str = "",
    focus_prefectures: list[str] | None = None,
    show_okinawa_inset: bool | None = None,
) -> tuple[str, set[str], str, bool]:
    """Resolve choropleth display scope, target prefecture set, default scope label, and Okinawa inset flag."""
    raw_scope = (scope or "").strip().lower()
    raw_region = (region_name or "").strip()
    reg_key = _REGION_ALIAS_TO_KEY.get(raw_region.lower(), _REGION_ALIAS_TO_KEY.get(raw_region, ""))

    explicit_focus: set[str] = set()
    for p in focus_prefectures or []:
        canon = normalize_prefecture_name(str(p))
        if canon and get_prefecture_record(canon):
            explicit_focus.add(canon)

    if not raw_scope:
        if reg_key and reg_key != "japan":
            effective_scope = "region"
        elif explicit_focus:
            effective_scope = "prefectures"
        else:
            effective_scope = "japan"
    elif raw_scope in {"japan", "region", "prefectures"}:
        effective_scope = raw_scope
    else:
        effective_scope = "japan"

    if effective_scope == "region" and reg_key and reg_key != "japan":
        default_label, reg_prefs = JAPAN_REGION_PREFECTURES[reg_key]
        focus_set = set(reg_prefs) | explicit_focus
    elif effective_scope in {"region", "prefectures"}:
        if explicit_focus:
            focus_set = explicit_focus
            default_label = raw_region or f"対象{len(focus_set)}都道府県"
        elif reg_key and reg_key != "japan":
            default_label, reg_prefs = JAPAN_REGION_PREFECTURES[reg_key]
            focus_set = set(reg_prefs)
            effective_scope = "region"
        else:
            # Graceful fallback if region_name is a single prefecture name
            pref_rec = get_prefecture_record(raw_region)
            if pref_rec:
                focus_set = {str(pref_rec["name"])}
                default_label = str(pref_rec["name"])
                effective_scope = "prefectures"
            else:
                effective_scope = "japan"
                focus_set = {str(p["name"]) for p in load_japan_prefectures()}
                default_label = "全国"
    else:
        focus_set = {str(p["name"]) for p in load_japan_prefectures()}
        default_label = "全国"

    if show_okinawa_inset is not None:
        effective_okinawa = bool(show_okinawa_inset)
    else:
        effective_okinawa = effective_scope == "japan" or ("沖縄県" in focus_set and len(focus_set) > 1)

    return effective_scope, focus_set, default_label, effective_okinawa


def compute_projected_choropleth_bounds(projected_prefs: list[dict[str, Any]]) -> dict[str, float]:
    """Compute bounding box of in-scope projected polygons on the 1920x1080 canvas."""
    xs: list[float] = []
    ys: list[float] = []
    for pref in projected_prefs:
        if pref.get("in_scope") is False or pref.get("is_okinawa"):
            continue
        for ring in pref.get("polygons", []):
            for pt in ring:
                if len(pt) >= 2:
                    xs.append(float(pt[0]))
                    ys.append(float(pt[1]))
    if not xs or not ys:
        return {"x": 480.0, "y": 140.0, "w": 960.0, "h": 760.0}
    min_x, max_x = min(xs), max(xs)
    min_y, max_y = min(ys), max(ys)
    return {
        "x": round(min_x, 1),
        "y": round(min_y, 1),
        "w": round(max(1.0, max_x - min_x), 1),
        "h": round(max(1.0, max_y - min_y), 1),
    }


def project_prefectures_for_choropleth(
    width: int = 1920,
    height: int = 1080,
    *,
    scope: str = "japan",
    region_name: str = "",
    focus_prefectures: list[str] | None = None,
    show_context_prefectures: bool = True,
    show_okinawa_inset: bool | None = None,
) -> list[dict[str, Any]]:
    """Project all 47 prefectures (nationwide or cropped to a specific region/prefecture subset)."""
    prefs = load_japan_prefectures()
    if not prefs:
        return []

    effective_scope, focus_set, _default_label, effective_okinawa = resolve_choropleth_scope(
        scope=scope,
        region_name=region_name,
        focus_prefectures=focus_prefectures,
        show_okinawa_inset=show_okinawa_inset,
    )

    if effective_scope == "japan":
        main_zoom = 5.65
        center_lat = 38.35
        center_lon = 137.45
        canvas_offset_x = 0.0
        canvas_offset_y = -24.0
        simplify_eps = 1.1
    else:
        # Compute Mercator zoom-0 bounding box over all in-scope non-Okinawa prefectures
        # (unless Okinawa itself is the only target)
        focus_non_ok = [p for p in prefs if p["name"] in focus_set and p.get("code") != "47"]
        fit_targets = focus_non_ok or [p for p in prefs if p["name"] in focus_set] or prefs

        world_pts: list[tuple[float, float]] = []
        for pref in fit_targets:
            for ring in pref.get("polygons", []):
                for lat, lon in ring:
                    world_pts.append(latlon_to_world_pixel(float(lat), float(lon), 0.0))

        min_wx = min(pt[0] for pt in world_pts)
        max_wx = max(pt[0] for pt in world_pts)
        min_wy = min(pt[1] for pt in world_pts)
        max_wy = max(pt[1] for pt in world_pts)
        span_wx = max(1e-6, max_wx - min_wx)
        span_wy = max(1e-6, max_wy - min_wy)

        # Central safe corridor leaves left/right callout columns and top/bottom bars unobstructed
        target_w = 820.0
        target_h = 580.0
        zoom_x = math.log2(target_w / span_wx)
        zoom_y = math.log2(target_h / span_wy)
        main_zoom = round(max(5.8, min(9.2, min(zoom_x, zoom_y))), 3)

        center_wx = (min_wx + max_wx) / 2.0
        center_wy = (min_wy + max_wy) / 2.0
        center_lat, center_lon = world_pixel_to_latlon(center_wx, center_wy, 0.0)
        canvas_offset_x = 0.0
        canvas_offset_y = -52.0  # Center vertically around y=488 above bottom subtitle reserve
        simplify_eps = 0.85

    # Bottom-left Okinawa inset frame (used when effective_okinawa is True)
    inset_box = {"x": 106.0, "y": 664.0, "w": 276.0, "h": 152.0}
    okinawa_pref = next((p for p in prefs if p.get("code") == "47"), None)

    okinawa_world_pts: list[tuple[float, float]] = []
    if okinawa_pref:
        for ring in okinawa_pref.get("polygons", []):
            for lat, lon in ring:
                okinawa_world_pts.append(latlon_to_world_pixel(float(lat), float(lon), 8.0))

    if okinawa_world_pts:
        ok_min_x = min(p[0] for p in okinawa_world_pts)
        ok_max_x = max(p[0] for p in okinawa_world_pts)
        ok_min_y = min(p[1] for p in okinawa_world_pts)
        ok_max_y = max(p[1] for p in okinawa_world_pts)
        ok_span_x = max(1e-6, ok_max_x - ok_min_x)
        ok_span_y = max(1e-6, ok_max_y - ok_min_y)
        pad = 22.0
        ok_scale = min((inset_box["w"] - pad * 2) / ok_span_x, (inset_box["h"] - pad * 2) / ok_span_y)
        ok_w_px = ok_span_x * ok_scale
        ok_h_px = ok_span_y * ok_scale
        ok_off_x = inset_box["x"] + (inset_box["w"] - ok_w_px) / 2.0
        ok_off_y = inset_box["y"] + (inset_box["h"] - ok_h_px) / 2.0
    else:
        ok_min_x = ok_min_y = 0.0
        ok_scale = 1.0
        ok_off_x = inset_box["x"]
        ok_off_y = inset_box["y"]

    projected: list[dict[str, Any]] = []
    for pref in prefs:
        is_okinawa = pref.get("code") == "47"
        in_scope = True if effective_scope == "japan" else (pref["name"] in focus_set)

        if effective_scope != "japan":
            if is_okinawa and not in_scope and not effective_okinawa:
                continue
            if not in_scope and not show_context_prefectures:
                continue

        use_okinawa_inset = is_okinawa and effective_okinawa and not (effective_scope != "japan" and focus_set == {"沖縄県"})
        proj_polys: list[list[list[float]]] = []
        any_on_canvas = False
        for ring in pref.get("polygons", []):
            if use_okinawa_inset:
                pts_xy = [
                    (
                        round(ok_off_x + (latlon_to_world_pixel(float(lat), float(lon), 8.0)[0] - ok_min_x) * ok_scale, 2),
                        round(ok_off_y + (latlon_to_world_pixel(float(lat), float(lon), 8.0)[1] - ok_min_y) * ok_scale, 2),
                    )
                    for lat, lon in ring
                ]
            else:
                pts_xy = [
                    (
                        round(pt_x + canvas_offset_x, 2),
                        round(pt_y + canvas_offset_y, 2),
                    )
                    for lat, lon in ring
                    for pt_x, pt_y in [project_to_canvas(float(lat), float(lon), center_lat, center_lon, main_zoom, width, height)]
                ]
            simp_xy = douglas_peucker_xy(pts_xy, epsilon_px=simplify_eps)
            if len(simp_xy) >= 4:
                if any(-140.0 <= px <= width + 140.0 and -140.0 <= py <= height + 140.0 for px, py in simp_xy):
                    any_on_canvas = True
                proj_polys.append([[round(x, 2), round(y, 2)] for x, y in simp_xy])

        if effective_scope != "japan" and not in_scope and not any_on_canvas:
            continue

        c_lat, c_lon = pref.get("centroid", [36.0, 138.0])
        if use_okinawa_inset:
            wx, wy = latlon_to_world_pixel(float(c_lat), float(c_lon), 8.0)
            cx = round(ok_off_x + (wx - ok_min_x) * ok_scale, 2)
            cy = round(ok_off_y + (wy - ok_min_y) * ok_scale, 2)
        else:
            raw_cx, raw_cy = project_to_canvas(float(c_lat), float(c_lon), center_lat, center_lon, main_zoom, width, height)
            cx = round(raw_cx + canvas_offset_x, 2)
            cy = round(raw_cy + canvas_offset_y, 2)

        entry: dict[str, Any] = {
            "code": pref["code"],
            "name": pref["name"],
            "short_name": pref["short_name"],
            "centroid_x": cx,
            "centroid_y": cy,
            "is_okinawa": use_okinawa_inset,
            "in_scope": in_scope,
            "polygons": proj_polys,
        }
        if use_okinawa_inset:
            entry["inset_box"] = inset_box
        projected.append(entry)

    return projected
