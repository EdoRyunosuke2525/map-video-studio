"""Prefecture / municipality boundary lines and region labels for thumbnail maps.

Boundary-driven videos (県境・飛び地・「4県が接する」・隣接市町村の対比) need the actual
administrative lines on the thumbnail map, not only a red fill. This module

1. decides whether a thumbnail variant should draw boundaries (`decide_boundary_overlay`,
   explicit LLM choice first, otherwise a theme/text heuristic),
2. extracts boundary polylines inside the thumbnail viewport from MLIT N03 municipality
   GeoJSON (the same per-prefecture cache `resolve_region_polygons` uses; Natural Earth
   prefecture polygons as the offline fallback),
3. projects + clips them with the thumbnail's own Web-Mercator framing, and
4. places readable prefecture / municipality labels in open map space (not on the title band,
   the red highlight or other labels).

N03 files are simplified per prefecture, so a border shared by two prefectures is stored twice
with slightly different vertices. Borders are therefore deduplicated by proximity: prefecture A
keeps an outline edge that runs along prefecture B only when code(A) < code(B), and edges that
run along no loaded prefecture (coastlines) are dropped.
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Iterable

from PIL import Image, ImageDraw, ImageFilter

from src.assets.japan_geo import (
    canvas_bbox_latlon,
    douglas_peucker_xy,
    load_japan_prefectures,
    project_to_canvas,
)

CANVAS_W, CANVAS_H = 1920, 1080
LINE_STYLES = ("white_casing_dark_dash", "white_casing_dark_solid", "white_casing_red_dash")
DEFAULT_LINE_STYLE = "white_casing_dark_dash"
LEVELS = ("prefecture", "municipality", "both")

_BOUNDARY_TEXT_RE = re.compile(
    r"(県境|都境|府境|道境|都県境|府県境|市境|町境|村境|区境|境界|飛び地|飛地|越境|県をまたぐ|県を越え|"
    r"[0-9０-９一二三四五六]県が|[0-9０-９一二三四五六]県の境|接する|接して|分県|編入|合併)"
)
_MUNI_TEXT_RE = re.compile(r"(市境|町境|村境|区境|市町村|合併|編入|越境合併)")
_PREF_TEXT_RE = re.compile(r"(県境|都境|府境|道境|都県境|府県境|[0-9０-９一二三四五六]県|県をまたぐ|県を越え)")


# --------------------------------------------------------------------------------------------
# 1. decision
# --------------------------------------------------------------------------------------------


def _theme_blob(plan_data: dict[str, Any] | None, script_data: dict[str, Any] | None, spec: dict[str, Any]) -> str:
    theme = (plan_data or {}).get("theme") or {}
    parts = [
        theme.get("title"),
        theme.get("core_question"),
        theme.get("hook_paradox"),
        theme.get("region"),
        theme.get("target_place"),
        (script_data or {}).get("video_title"),
        spec.get("top_hook"),
        spec.get("bottom_impact"),
        spec.get("badge_text"),
        spec.get("map_callout"),
    ]
    return " ".join(str(p) for p in parts if p)


def prefectures_mentioned(text: str) -> list[str]:
    found: list[tuple[int, str]] = []
    for pref in load_japan_prefectures():
        name = str(pref.get("name") or "")
        pos = text.find(name) if name else -1
        if pos >= 0:
            found.append((pos, name))
    return [n for _, n in sorted(found)]


def _featured_prefectures(plan_data: dict[str, Any] | None) -> set[str]:
    from src.assets.night_lights import lookup_city

    theme = (plan_data or {}).get("theme") or {}
    prefs: set[str] = set()
    for place in theme.get("featured_places") or []:
        hits = prefectures_mentioned(str(place))
        if hits:
            prefs.update(hits)
            continue
        city = lookup_city(str(place))
        if city and city.get("prefecture"):
            prefs.add(str(city["prefecture"]))
    return prefs


def normalize_boundary_overlay(raw: dict[str, Any] | None) -> dict[str, Any]:
    raw = dict(raw or {})
    mode = str(raw.get("mode") or "auto")
    level = str(raw.get("level") or "prefecture")
    style = str(raw.get("line_style") or DEFAULT_LINE_STYLE)
    out: dict[str, Any] = {
        "mode": mode if mode in {"auto", "on", "off"} else "auto",
        "level": level if level in LEVELS else "prefecture",
        "emphasize": [str(x).strip() for x in (raw.get("emphasize") or []) if str(x).strip()][:6],
        "line_style": style if style in LINE_STYLES else DEFAULT_LINE_STYLE,
        "show_labels": bool(raw.get("show_labels", True)),
    }
    labels = [str(x).strip() for x in (raw.get("label_names") or []) if str(x).strip()][:6]
    if labels:
        out["label_names"] = labels
    return out


def decide_boundary_overlay(
    spec: dict[str, Any],
    *,
    plan_data: dict[str, Any] | None = None,
    script_data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Explicit `boundary_overlay` from the LLM wins; otherwise infer from the theme.

    * boundary-themed video (県境/飛び地/合併/「4県が…」 or format boundary_mystery) →
      `on` for map-led concepts, with the mentioned prefectures/municipalities emphasized
    * compare/list videos whose places span several prefectures → `auto` (drawn only when the
      final framing is regional enough for lines to stay readable)
    * everything else → `off` (no clutter)
    """
    explicit = spec.get("boundary_overlay") if isinstance(spec.get("boundary_overlay"), dict) else None
    if explicit and str(explicit.get("mode") or "") in {"on", "off"}:
        return normalize_boundary_overlay(explicit)

    theme = (plan_data or {}).get("theme") or {}
    fmt = str(theme.get("format_type") or (script_data or {}).get("format_type") or "")
    blob = _theme_blob(plan_data, script_data, spec)
    concept = str(spec.get("concept") or "")
    map_led = concept in {"map_focus", "hook_banner", ""}
    boundary_theme = fmt == "boundary_mystery" or bool(_BOUNDARY_TEXT_RE.search(blob))

    base = normalize_boundary_overlay(explicit)
    if boundary_theme:
        pref_hit = bool(_PREF_TEXT_RE.search(blob))
        muni_hit = bool(_MUNI_TEXT_RE.search(blob))
        level = "both" if (pref_hit and muni_hit) else ("municipality" if muni_hit and not pref_hit else "prefecture")
        if not base.get("emphasize"):
            emph = prefectures_mentioned(blob)
            if level == "municipality" or not emph:
                emph = emph + [
                    str(p) for p in (theme.get("featured_places") or []) if str(p).endswith(("市", "町", "村", "区"))
                ]
            base["emphasize"] = list(dict.fromkeys(emph))[:6]
        base.update({"mode": "on" if map_led else "off", "level": base.get("level") if explicit and explicit.get("level") else level})
        return base

    if fmt in {"versus_compare", "multi_city_list"} and len(_featured_prefectures(plan_data)) >= 2 and map_led:
        base.update({"mode": "auto", "level": "prefecture", "show_labels": False})
        return base
    base["mode"] = "off"
    return base


# --------------------------------------------------------------------------------------------
# 2. geometry
# --------------------------------------------------------------------------------------------


def _bbox_of_latlon_rings(rings: Iterable[Iterable[Iterable[float]]]) -> tuple[float, float, float, float] | None:
    lats: list[float] = []
    lons: list[float] = []
    for ring in rings:
        for pt in ring:
            lats.append(float(pt[0]))
            lons.append(float(pt[1]))
    if not lats:
        return None
    return min(lats), min(lons), max(lats), max(lons)


def prefectures_in_view(view_bbox: tuple[float, float, float, float], pad_deg: float = 0.25) -> list[dict[str, Any]]:
    """Prefecture records (Natural Earth) whose bbox intersects the view (lat0, lon0, lat1, lon1)."""
    lat0, lon0, lat1, lon1 = view_bbox
    out = []
    for pref in load_japan_prefectures():
        bb = _bbox_of_latlon_rings(pref.get("polygons") or [])
        if bb is None:
            continue
        if bb[2] < lat0 - pad_deg or bb[0] > lat1 + pad_deg or bb[3] < lon0 - pad_deg or bb[1] > lon1 + pad_deg:
            continue
        out.append(pref)
    return out


def _geom_rings_lonlat(geom: dict[str, Any] | None) -> list[list[list[float]]]:
    if not isinstance(geom, dict):
        return []
    if geom.get("type") == "Polygon":
        return [r for r in geom.get("coordinates") or []]
    if geom.get("type") == "MultiPolygon":
        return [r for poly in geom.get("coordinates") or [] for r in poly]
    return []


def municipality_unit_name(props: dict[str, Any]) -> str:
    """Designated-city wards are merged into their city (さいたま市西区 → さいたま市)."""
    city = str(props.get("N03_003") or "")
    muni = str(props.get("N03_004") or "")
    if muni.endswith("区") and city.endswith("市"):
        return city
    return muni or city or str(props.get("N03_007") or "")


def load_n03_geojson(
    pref_code: str,
    *,
    n03_dir: Path | None,
    url_template: str = "",
    enable_network: bool = True,
    timeout_sec: int = 20,
) -> dict[str, Any] | None:
    """Per-prefecture MLIT N03 GeoJSON from the shared cache (download on first use)."""
    from src.assets.municipality_geo import _find_local_n03_geojson

    code = str(pref_code).zfill(2)
    expected = next((str(p["name"]) for p in load_japan_prefectures() if str(p.get("code", "")).zfill(2) == code), "")

    def _is_expected(data: Any) -> bool:
        feats = data.get("features") if isinstance(data, dict) else None
        if not feats:
            return False
        first = (feats[0] or {}).get("properties") or {}
        return not expected or str(first.get("N03_001") or expected) == expected

    local = _find_local_n03_geojson(n03_dir, code)
    if local is not None:
        try:
            data = json.loads(local.read_text(encoding="utf-8"))
            if _is_expected(data):
                return data
        except (OSError, json.JSONDecodeError):
            pass
    if not (enable_network and url_template):
        return None
    try:
        import requests

        resp = requests.get(
            url_template.format(pref_code=code),
            headers={"User-Agent": "MapVideoStudio/1.0"},
            timeout=min(30, max(8, timeout_sec)),
        )
        if resp.status_code != 200 or not resp.content:
            return None
        data = resp.json()
    except Exception:  # noqa: BLE001 - boundary lines are decorative; never fail the thumbnail
        return None
    if not _is_expected(data):
        return None
    if n03_dir is not None and isinstance(data, dict):
        n03_dir.mkdir(parents=True, exist_ok=True)
        (n03_dir / f"N03-21_{code}_210101.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return data if isinstance(data, dict) else None


def _key(pt: Iterable[float]) -> tuple[float, float]:
    a, b = pt
    return (round(float(a), 6), round(float(b), 6))


def _chain_segments(segments: list[tuple[tuple[float, float], tuple[float, float]]]) -> list[list[tuple[float, float]]]:
    """Join undirected segments into maximal polylines."""
    adj: dict[tuple[float, float], list[int]] = defaultdict(list)
    for i, (a, b) in enumerate(segments):
        adj[a].append(i)
        adj[b].append(i)
    used = [False] * len(segments)
    lines: list[list[tuple[float, float]]] = []

    def walk(start_seg: int, start_pt: tuple[float, float]) -> list[tuple[float, float]]:
        line = [start_pt]
        seg = start_seg
        cur = start_pt
        while True:
            used[seg] = True
            a, b = segments[seg]
            cur = b if a == cur else a
            line.append(cur)
            if len(adj[cur]) != 2:  # line end or junction: stop here
                break
            nxt = [s for s in adj[cur] if not used[s]]
            if not nxt:
                break
            seg = nxt[0]
        return line

    # start at line ends / junctions first, then close remaining loops
    for pt, segs in adj.items():
        if len(segs) != 2:
            for s in segs:
                if not used[s]:
                    lines.append(walk(s, pt))
    for i, (a, _b) in enumerate(segments):
        if not used[i]:
            lines.append(walk(i, a))
    return lines


class _SegmentGrid:
    """Coarse spatial hash of segments (lon/lat space) for proximity tests."""

    def __init__(self, cell: float = 0.02) -> None:
        self.cell = cell
        self.cells: dict[tuple[int, int], list[tuple[tuple[float, float], tuple[float, float]]]] = defaultdict(list)

    def add(self, a: tuple[float, float], b: tuple[float, float]) -> None:
        x0, x1 = sorted((a[0], b[0]))
        y0, y1 = sorted((a[1], b[1]))
        for gx in range(int(math.floor(x0 / self.cell)), int(math.floor(x1 / self.cell)) + 1):
            for gy in range(int(math.floor(y0 / self.cell)), int(math.floor(y1 / self.cell)) + 1):
                self.cells[(gx, gy)].append((a, b))

    def near(self, p: tuple[float, float], tol: float) -> bool:
        gx, gy = int(math.floor(p[0] / self.cell)), int(math.floor(p[1] / self.cell))
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for a, b in self.cells.get((gx + dx, gy + dy), ()):
                    if _point_seg_dist(p, a, b) <= tol:
                        return True
        return False


def _point_seg_dist(p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    ax, ay = a
    bx, by = b
    px, py = p
    dx, dy = bx - ax, by - ay
    if dx == 0 and dy == 0:
        return math.hypot(px - ax, py - ay)
    t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))


def _outline_segments_by_pref(
    pref_features: dict[str, list[dict[str, Any]]],
) -> tuple[dict[str, list[tuple[tuple[float, float], tuple[float, float]]]], list[tuple[tuple[float, float], tuple[float, float], set[str]]]]:
    """Per prefecture: outline edges (count 1). Also internal municipality-boundary edges."""
    outlines: dict[str, list] = {}
    internal: list[tuple[tuple[float, float], tuple[float, float], set[str]]] = []
    for code, feats in pref_features.items():
        units_by_edge: dict[tuple, set[str]] = defaultdict(set)
        count: dict[tuple, int] = defaultdict(int)
        ends: dict[tuple, tuple] = {}
        for feat in feats:
            unit = municipality_unit_name(feat.get("properties") or {})
            for ring in _geom_rings_lonlat(feat.get("geometry")):
                for a, b in zip(ring, ring[1:]):
                    ka, kb = _key(a), _key(b)
                    if ka == kb:
                        continue
                    k = (ka, kb) if ka < kb else (kb, ka)
                    count[k] += 1
                    units_by_edge[k].add(unit)
                    ends[k] = k
        outlines[code] = [ends[k] for k, c in count.items() if c == 1]
        internal.extend((k[0], k[1], units_by_edge[k]) for k, c in count.items() if c >= 2 and len(units_by_edge[k]) >= 2)
    return outlines, internal


def extract_boundary_lines(
    pref_features: dict[str, list[dict[str, Any]]] | None = None,
    *,
    pref_outlines_latlon: dict[str, list[list[tuple[float, float]]]] | None = None,
    level: str = "prefecture",
    tolerance_deg: float = 0.004,
) -> list[dict[str, Any]]:
    """Return boundary polylines in (lon, lat): [{"level", "prefs": [codes], "points": [...]}].

    `pref_features` = N03 features per prefecture code (preferred). `pref_outlines_latlon` =
    Natural Earth rings (lat, lon) per code (offline fallback, prefecture level only).
    """
    outlines: dict[str, list[tuple[tuple[float, float], tuple[float, float]]]] = {}
    internal: list[tuple[tuple[float, float], tuple[float, float], set[str]]] = []
    if pref_features:
        outlines, internal = _outline_segments_by_pref(pref_features)
    elif pref_outlines_latlon:
        for code, rings in pref_outlines_latlon.items():
            segs = []
            for ring in rings:
                pts = [(_key((lon, lat))) for lat, lon in ring]
                if pts and pts[0] != pts[-1]:
                    pts.append(pts[0])
                segs.extend((a, b) for a, b in zip(pts, pts[1:]) if a != b)
            outlines[code] = segs

    grids: dict[str, _SegmentGrid] = {}
    for code, segs in outlines.items():
        grid = _SegmentGrid()
        for a, b in segs:
            grid.add(a, b)
        grids[code] = grid

    lines: list[dict[str, Any]] = []
    if level in {"prefecture", "both", "municipality"}:
        by_pair: dict[tuple[str, str], list] = defaultdict(list)
        for code, segs in outlines.items():
            for a, b in segs:
                mid = ((a[0] + b[0]) / 2.0, (a[1] + b[1]) / 2.0)
                for other, grid in grids.items():
                    if other == code:
                        continue
                    if grid.near(mid, tolerance_deg):
                        if code < other:
                            by_pair[(code, other)].append((a, b))
                        break
        for pair, segs in by_pair.items():
            for poly in _chain_segments(segs):
                if len(poly) >= 2:
                    lines.append({"level": "prefecture", "prefs": list(pair), "points": poly})
    if level in {"municipality", "both"} and internal:
        segs = [(a, b) for a, b, _units in internal]
        for poly in _chain_segments(segs):
            if len(poly) >= 2:
                lines.append({"level": "municipality", "prefs": [], "points": poly})
    return lines


def _clip_polyline_px(points: list[tuple[float, float]], margin: float = 60.0) -> list[list[tuple[float, float]]]:
    """Split a projected polyline into runs that stay near the canvas (cheap visibility clip)."""
    x0, y0, x1, y1 = -margin, -margin, CANVAS_W + margin, CANVAS_H + margin
    runs: list[list[tuple[float, float]]] = []
    cur: list[tuple[float, float]] = []
    for x, y in points:
        inside = x0 <= x <= x1 and y0 <= y <= y1
        if inside:
            cur.append((x, y))
        else:
            if cur:
                cur.append((x, y))  # keep the crossing vertex so lines run to the edge
                runs.append(cur)
            cur = []
    if cur:
        runs.append(cur)
    return [r for r in runs if len(r) >= 2]


# --------------------------------------------------------------------------------------------
# 3. labels
# --------------------------------------------------------------------------------------------


def _rasterize_regions(
    regions_px: dict[str, list[list[tuple[float, float]]]],
    scale: float,
) -> dict[str, Image.Image]:
    w, h = int(CANVAS_W * scale), int(CANVAS_H * scale)
    masks = {}
    for name, rings in regions_px.items():
        img = Image.new("L", (w, h), 0)
        draw = ImageDraw.Draw(img)
        for ring in rings:
            if len(ring) >= 3:
                draw.polygon([(x * scale, y * scale) for x, y in ring], fill=255)
        masks[name] = img
    return masks


def place_region_labels(
    regions_px: dict[str, list[list[tuple[float, float]]]],
    *,
    names: list[str],
    blocked_boxes: list[tuple[float, float, float, float]] = (),
    safe_box: tuple[float, float, float, float] = (110.0, 500.0, 1810.0, 990.0),
    scale: float = 0.25,
    min_area_px: float = 9000.0,
    label_size: tuple[float, float] = (230.0, 74.0),
) -> list[dict[str, Any]]:
    """Find a readable interior point for each named region (pole-of-inaccessibility by erosion)."""
    masks = _rasterize_regions({n: regions_px[n] for n in names if n in regions_px}, scale)
    w, h = int(CANVAS_W * scale), int(CANVAS_H * scale)
    allowed = Image.new("L", (w, h), 0)
    ImageDraw.Draw(allowed).rectangle([c * scale for c in safe_box], fill=255)
    block = ImageDraw.Draw(allowed)
    boxes = list(blocked_boxes)
    placed: list[dict[str, Any]] = []
    for name in names:
        mask = masks.get(name)
        if mask is None:
            continue
        area = sum(mask.histogram()[128:]) / (scale * scale)
        if area < min_area_px:
            continue
        for bx0, by0, bx1, by1 in boxes:
            block.rectangle([bx0 * scale, by0 * scale, bx1 * scale, by1 * scale], fill=0)
        work = Image.composite(mask, Image.new("L", (w, h), 0), allowed)
        if work.getbbox() is None:
            continue
        last = work
        for _ in range(80):
            nxt = last.filter(ImageFilter.MinFilter(3))
            if nxt.getbbox() is None:
                break
            last = nxt
        bbox = last.getbbox()
        if bbox is None:
            continue
        # pixel of the deepest interior area closest to its own bbox centre
        cx, cy = (bbox[0] + bbox[2]) / 2.0, (bbox[1] + bbox[3]) / 2.0
        px = last.load()
        best = None
        for yy in range(bbox[1], bbox[3]):
            for xx in range(bbox[0], bbox[2]):
                if px[xx, yy] > 128:
                    d = (xx - cx) ** 2 + (yy - cy) ** 2
                    if best is None or d < best[0]:
                        best = (d, xx, yy)
        if best is None:
            continue
        x, y = best[1] / scale, best[2] / scale
        lw, lh = label_size
        boxes.append((x - lw / 2 - 20, y - lh / 2 - 16, x + lw / 2 + 20, y + lh / 2 + 16))
        placed.append({"name": name, "x": round(x, 1), "y": round(y, 1)})
    return placed


def _short_label(name: str) -> str:
    return name if len(name) <= 6 else name[:6]


# --------------------------------------------------------------------------------------------
# 4. top level
# --------------------------------------------------------------------------------------------


def build_boundary_overlay(
    overlay_spec: dict[str, Any],
    *,
    view_lat: float,
    view_lon: float,
    view_zoom: float,
    n03_dir: Path | None = None,
    n03_url_template: str = "",
    enable_network: bool = True,
    timeout_sec: int = 20,
    blocked_boxes: list[tuple[float, float, float, float]] = (),
) -> dict[str, Any] | None:
    """Projected boundary polylines + labels for ThumbnailComposition (None when not drawn)."""
    spec = normalize_boundary_overlay(overlay_spec)
    mode, level = spec["mode"], spec["level"]
    if mode == "off":
        return None
    if level in {"municipality", "both"} and view_zoom < 8:
        level = "prefecture"  # municipal lines turn into noise on regional framings
    if view_zoom < (5 if mode == "on" else 7):
        return None

    bbox = canvas_bbox_latlon(view_lat, view_lon, view_zoom, CANVAS_W, CANVAS_H, pad_px=40.0)
    lat0, lon0, lat1, lon1 = bbox[0], bbox[1], bbox[2], bbox[3]
    prefs = prefectures_in_view((min(lat0, lat1), min(lon0, lon1), max(lat0, lat1), max(lon0, lon1)))
    if len(prefs) < 2 and level == "prefecture":
        return None

    def project(lon: float, lat: float) -> tuple[float, float]:
        return project_to_canvas(lat, lon, view_lat, view_lon, view_zoom, CANVAS_W, CANVAS_H)

    # Prefer N03 (accurate, municipal detail); fall back to Natural Earth when unavailable.
    feats_by_pref: dict[str, list[dict[str, Any]]] = {}
    use_n03 = view_zoom >= 7 or level != "prefecture"
    if use_n03:
        for pref in prefs:
            data = load_n03_geojson(
                str(pref["code"]), n03_dir=n03_dir, url_template=n03_url_template,
                enable_network=enable_network, timeout_sec=timeout_sec,
            )
            if not data:
                feats_by_pref = {}
                break
            feats_by_pref[str(pref["code"]).zfill(2)] = [f for f in data.get("features") or [] if isinstance(f, dict)]
    source = "mlit_n03" if feats_by_pref else "natural_earth"
    if feats_by_pref:
        raw_lines = extract_boundary_lines(feats_by_pref, level=level)
    else:
        raw_lines = extract_boundary_lines(
            pref_outlines_latlon={str(p["code"]).zfill(2): p.get("polygons") or [] for p in prefs},
            level="prefecture",
            tolerance_deg=0.03,
        )

    code_to_name = {str(p["code"]).zfill(2): str(p["name"]) for p in prefs}
    emph = set(spec.get("emphasize") or [])
    lines_px: list[dict[str, Any]] = []
    for line in raw_lines:
        pts = [project(lon, lat) for lon, lat in line["points"]]
        names = [code_to_name.get(c, "") for c in line.get("prefs") or []]
        if len(emph) >= 2 and names and not any(n in emph for n in names):
            continue  # border between two non-subject prefectures: pure clutter
        emphasized = bool(names) and (
            all(n in emph for n in names) if len(emph) >= 2 else any(n in emph for n in names)
        )
        for run in _clip_polyline_px(pts):
            simp = douglas_peucker_xy(run, epsilon_px=1.0)
            if len(simp) < 2:
                continue
            length = sum(math.hypot(b[0] - a[0], b[1] - a[1]) for a, b in zip(simp, simp[1:]))
            if length < 24:
                continue
            lines_px.append(
                {
                    "level": line["level"],
                    "emphasized": emphasized if line["level"] == "prefecture" else False,
                    "points": [[round(x, 1), round(y, 1)] for x, y in simp],
                }
            )
    if not lines_px:
        return None

    labels: list[dict[str, Any]] = []
    if spec.get("show_labels", True):
        wanted = spec.get("label_names") or spec.get("emphasize") or []
        region_px: dict[str, list[list[tuple[float, float]]]] = {}
        if feats_by_pref:
            for code, feats in feats_by_pref.items():
                pname = code_to_name.get(code, "")
                for feat in feats:
                    props = feat.get("properties") or {}
                    unit = municipality_unit_name(props)
                    rings = [[project(float(p[0]), float(p[1])) for p in ring] for ring in _geom_rings_lonlat(feat.get("geometry"))]
                    region_px.setdefault(pname, []).extend(rings)
                    region_px.setdefault(unit, []).extend(rings)
        else:
            for pref in prefs:
                region_px[str(pref["name"])] = [
                    [project(float(lon), float(lat)) for lat, lon in ring] for ring in pref.get("polygons") or []
                ]
        names = [n for n in wanted if n in region_px]
        for placed in place_region_labels(region_px, names=names, blocked_boxes=list(blocked_boxes)):
            level_of = "prefecture" if placed["name"] in code_to_name.values() else "municipality"
            labels.append(
                {
                    **placed,
                    "label": _short_label(placed["name"]),
                    "level": level_of,
                    "emphasized": placed["name"] in emph,
                }
            )
    return {
        "level": level,
        "line_style": spec["line_style"],
        "lines": lines_px,
        "labels": labels,
        "source": source,
        "credit": "行政区域: 国土数値情報（国土交通省）" if source == "mlit_n03" else "境界: Natural Earth",
    }


__all__ = [
    "build_boundary_overlay",
    "decide_boundary_overlay",
    "extract_boundary_lines",
    "load_n03_geojson",
    "municipality_unit_name",
    "normalize_boundary_overlay",
    "place_region_labels",
    "prefectures_in_view",
    "prefectures_mentioned",
]
