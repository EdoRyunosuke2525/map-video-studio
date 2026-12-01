"""Precision geographic vector acquisition (GSI vector tiles, OSM Overpass, Natural Earth Japan)."""

from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path
from typing import Any

import requests

from src.file_lock import atomic_write_text

from src.assets.gsi_vector import fetch_gsi_bvmap_lines, trace_path_along_segments
from src.assets.japan_geo import (
    get_prefecture_record,
    latlon_to_tile,
    load_japan_coastlines,
)
from src.assets.municipality_geo import (
    build_approximate_municipality_polygon,
    fetch_mlit_n03_municipality_polygons,
    parse_japanese_admin_name,
)
from src.assets.night_lights import lookup_city

OVERPASS_ENDPOINTS = [
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
]

GSI_RIVER_VECTOR_TEMPLATE = (
    "https://cyberjapandata.gsi.go.jp/xyz/experimental_rvrcl/{z}/{x}/{y}.geojson"
)


def _sanitize_feature_name(raw: str) -> str:
    clean = (raw or "").strip()
    clean = re.split(r"[（(\[【・\s]", clean, maxsplit=1)[0].strip()
    return clean


def _build_name_regex(name: str) -> str:
    base = _sanitize_feature_name(name)
    if not base:
        return ""
    aliases = [re.escape(base)]
    if "大河津分水" in base:
        aliases.extend(["大河津分水路", "大河津分水", "新信濃川"])
    elif "信濃川" in base:
        aliases.extend(["信濃川", "千曲川"])
    elif "利根川" in base:
        aliases.extend(["利根川", "江戸川"])
    elif "阿賀野川" in base:
        aliases.extend(["阿賀野川", "阿賀川"])
    dedup = list(dict.fromkeys(aliases))
    return "|".join(dedup)


def _cache_read(cache_dir: Path | None, key: str) -> Any | None:
    if cache_dir is None:
        return None
    path = cache_dir / f"{key}.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _cache_write(cache_dir: Path | None, key: str, payload: Any) -> None:
    if cache_dir is None:
        return
    try:
        path = cache_dir / f"{key}.json"
        atomic_write_text(path, json.dumps(payload, ensure_ascii=False))
    except Exception:  # noqa: BLE001
        pass


def stitch_way_segments(
    ways: list[list[tuple[float, float]]],
    snap_deg: float = 0.0025,
) -> list[list[tuple[float, float]]]:
    """Chain unordered way segments into continuous polylines (sorted longest first)."""
    remaining = [list(w) for w in ways if len(w) >= 2]
    if not remaining:
        return []

    stitched: list[list[tuple[float, float]]] = []
    while remaining:
        current = remaining.pop(0)
        changed = True
        while changed and remaining:
            changed = False
            c_start = current[0]
            c_end = current[-1]
            best_idx = -1
            best_mode = ""
            best_dist = snap_deg

            for i, seg in enumerate(remaining):
                s_start = seg[0]
                s_end = seg[-1]
                candidates = [
                    ("append", math.hypot(c_end[0] - s_start[0], c_end[1] - s_start[1])),
                    ("append_rev", math.hypot(c_end[0] - s_end[0], c_end[1] - s_end[1])),
                    ("prepend", math.hypot(c_start[0] - s_end[0], c_start[1] - s_end[1])),
                    ("prepend_rev", math.hypot(c_start[0] - s_start[0], c_start[1] - s_start[1])),
                ]
                for mode, dist in candidates:
                    if dist <= best_dist:
                        best_dist = dist
                        best_idx = i
                        best_mode = mode

            if best_idx != -1:
                seg = remaining.pop(best_idx)
                if best_mode == "append":
                    current.extend(seg[1:] if seg[0] == current[-1] else seg)
                elif best_mode == "append_rev":
                    rev = list(reversed(seg))
                    current.extend(rev[1:] if rev[0] == current[-1] else rev)
                elif best_mode == "prepend":
                    current = (seg[:-1] if seg[-1] == current[0] else seg) + current
                elif best_mode == "prepend_rev":
                    rev = list(reversed(seg))
                    current = (rev[:-1] if rev[-1] == current[0] else rev) + current
                changed = True

        stitched.append(current)

    stitched.sort(
        key=lambda pts: sum(
            math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
            for i in range(len(pts) - 1)
        ),
        reverse=True,
    )
    return stitched


def clip_polyline_to_waypoints(
    polyline: list[tuple[float, float]],
    waypoints: list[tuple[float, float]],
    max_snap_deg: float = 0.65,
) -> list[tuple[float, float]]:
    """Slice a polyline (or closed island coastline ring) to the arc best matching all waypoints."""
    if len(polyline) < 2 or len(waypoints) < 2:
        return polyline

    start_wp = waypoints[0]
    end_wp = waypoints[-1]
    is_closed = math.hypot(polyline[0][0] - polyline[-1][0], polyline[0][1] - polyline[-1][1]) < 0.05
    ring = polyline[:-1] if (is_closed and polyline[0] == polyline[-1]) else list(polyline)
    if len(ring) < 2:
        return polyline

    best_s_idx = 0
    best_s_dist = float("inf")
    best_e_idx = len(ring) - 1
    best_e_dist = float("inf")

    for idx, (lat, lon) in enumerate(ring):
        ds = math.hypot(lat - start_wp[0], lon - start_wp[1])
        if ds < best_s_dist:
            best_s_dist = ds
            best_s_idx = idx
        de = math.hypot(lat - end_wp[0], lon - end_wp[1])
        if de < best_e_dist:
            best_e_dist = de
            best_e_idx = idx

    if best_s_dist > max_snap_deg or best_e_dist > max_snap_deg:
        return polyline

    if not is_closed:
        if best_s_idx <= best_e_idx:
            sliced = ring[best_s_idx : best_e_idx + 1]
        else:
            sliced = list(reversed(ring[best_e_idx : best_s_idx + 1]))
        return sliced if len(sliced) >= 2 else polyline

    # For a closed island coastline ring, evaluate both arcs (CW and CCW) against intermediate waypoints
    if best_s_idx <= best_e_idx:
        arc1 = ring[best_s_idx : best_e_idx + 1]
        arc2 = list(reversed(ring[best_e_idx:] + ring[: best_s_idx + 1]))
    else:
        arc1 = list(reversed(ring[best_e_idx : best_s_idx + 1]))
        arc2 = ring[best_s_idx:] + ring[: best_e_idx + 1]

    guide_wps = waypoints[1:-1] if len(waypoints) >= 3 else [
        ((start_wp[0] + end_wp[0]) / 2.0, (start_wp[1] + end_wp[1]) / 2.0)
    ]

    def _arc_fit_score(arc: list[tuple[float, float]]) -> float:
        if len(arc) < 2:
            return float("inf")
        return sum(
            min(math.hypot(pt[0] - wp[0], pt[1] - wp[1]) for pt in arc)
            for wp in guide_wps
        ) / max(1, len(guide_wps))

    chosen = arc1 if _arc_fit_score(arc1) <= _arc_fit_score(arc2) else arc2
    return chosen if len(chosen) >= 2 else polyline


def _parse_overpass_elements(data: dict[str, Any]) -> list[list[tuple[float, float]]]:
    ways: list[list[tuple[float, float]]] = []
    for elem in data.get("elements", []):
        etype = elem.get("type")
        if etype == "way":
            geom = elem.get("geometry", [])
            pts = [(float(p["lat"]), float(p["lon"])) for p in geom if "lat" in p and "lon" in p]
            if len(pts) >= 2:
                ways.append(pts)
        elif etype == "relation":
            for member in elem.get("members", []):
                if member.get("type") == "way" and isinstance(member.get("geometry"), list):
                    role = (member.get("role") or "").lower()
                    if role in {"inner"}:
                        continue
                    pts = [
                        (float(p["lat"]), float(p["lon"]))
                        for p in member["geometry"]
                        if "lat" in p and "lon" in p
                    ]
                    if len(pts) >= 2:
                        ways.append(pts)
    return ways


def fetch_overpass_feature(
    kind: str,
    label: str,
    bbox: tuple[float, float, float, float],
    *,
    cache_dir: Path | None = None,
    timeout_sec: int = 20,
) -> list[list[tuple[float, float]]]:
    """Query Overpass API (with local disk cache) for river, rail, coastline, or boundary geometry."""
    s, w, n, e = bbox
    name_rx = _build_name_regex(label)
    bbox_str = f"{s:.4f},{w:.4f},{n:.4f},{e:.4f}"

    if kind in {"river", "diversion"}:
        if not name_rx:
            return []
        query = (
            f'[out:json][timeout:{min(20, max(8, timeout_sec))}];'
            f'(way["waterway"~"river|canal"]["name"~"{name_rx}"]({bbox_str});'
            f'relation["waterway"~"river|canal"]["name"~"{name_rx}"]({bbox_str}););'
            f'out geom;'
        )
    elif kind == "tributary":
        query = (
            f'[out:json][timeout:{min(20, max(8, timeout_sec))}];'
            f'(way["waterway"="river"]({bbox_str}););'
            f'out geom;'
        )
    elif kind == "rail":
        if not name_rx:
            return []
        query = (
            f'[out:json][timeout:{min(20, max(8, timeout_sec))}];'
            f'(way["railway"="rail"]["name"~"{name_rx}"]({bbox_str});'
            f'relation["route"="train"]["name"~"{name_rx}"]({bbox_str}););'
            f'out geom;'
        )
    elif kind == "coastline":
        query = (
            f'[out:json][timeout:{min(20, max(8, timeout_sec))}];'
            f'(way["natural"="coastline"]({bbox_str}););'
            f'out geom;'
        )
    elif kind == "region":
        parsed = parse_japanese_admin_name(label)
        clean_reg = parsed["municipality"] or _sanitize_feature_name(label)
        if not clean_reg:
            return []
        if clean_reg.endswith(("市", "区", "町", "村")) and clean_reg not in {"東京都", "北海道", "京都府", "大阪府"}:
            esc = re.escape(clean_reg)
            query = (
                f'[out:json][timeout:{min(20, max(8, timeout_sec))}];'
                f'(relation["boundary"="administrative"]["admin_level"~"7|8|9"]["name"="{esc}"]({bbox_str});'
                f'relation["boundary"="administrative"]["name"="{esc}"]({bbox_str}););'
                f'out geom;'
            )
        elif clean_reg.endswith(("都", "道", "府", "県")):
            esc = re.escape(clean_reg)
            query = (
                f'[out:json][timeout:{min(20, max(8, timeout_sec))}];'
                f'(relation["boundary"="administrative"]["name"="{esc}"]({bbox_str}););'
                f'out geom;'
            )
        else:
            if not name_rx:
                return []
            query = (
                f'[out:json][timeout:{min(20, max(8, timeout_sec))}];'
                f'(relation["boundary"="administrative"]["name"~"{name_rx}"]({bbox_str}););'
                f'out geom;'
            )
    else:
        return []

    cache_key = "overpass_" + hashlib.sha1(query.encode("utf-8")).hexdigest()[:16]
    cached = _cache_read(cache_dir, cache_key)
    if isinstance(cached, list):
        return [[(float(p[0]), float(p[1])) for p in way] for way in cached]

    headers = {"User-Agent": "MapVideoStudio/1.0"}
    req_timeout = min(15, timeout_sec)
    for endpoint in OVERPASS_ENDPOINTS:
        try:
            resp = requests.post(endpoint, data={"data": query}, headers=headers, timeout=req_timeout)
            if resp.status_code != 200:
                continue
            payload = resp.json()
            raw_ways = _parse_overpass_elements(payload)
            stitched = stitch_way_segments(raw_ways)
            _cache_write(cache_dir, cache_key, [[[p[0], p[1]] for p in w_pts] for w_pts in stitched])
            return stitched
        except Exception:  # noqa: BLE001
            continue

    return []


def fetch_gsi_river_vector_tiles(
    bbox: tuple[float, float, float, float],
    zoom: int,
    *,
    cache_dir: Path | None = None,
    timeout_sec: int = 15,
    river_name: str = "",
) -> list[list[tuple[float, float]]]:
    """Fetch GSI experimental river centerline GeoJSON tiles (zoom 14-16) and stitch."""
    eff_z = min(max(int(zoom), 14), 16)
    s, w, n, e = bbox
    tx1, ty2 = latlon_to_tile(s, w, eff_z)
    tx2, ty1 = latlon_to_tile(n, e, eff_z)
    min_tx, max_tx = min(tx1, tx2), max(tx1, tx2)
    min_ty, max_ty = min(ty1, ty2), max(ty1, ty2)
    if (max_tx - min_tx + 1) * (max_ty - min_ty + 1) > 24:
        return []

    clean_name = _sanitize_feature_name(river_name)
    raw_ways: list[list[tuple[float, float]]] = []
    headers = {"User-Agent": "MapVideoStudio/1.0"}

    for ty in range(min_ty, max_ty + 1):
        for tx in range(min_tx, max_tx + 1):
            c_key = f"gsi_rvrcl_{eff_z}_{tx}_{ty}"
            gj = _cache_read(cache_dir, c_key)
            if gj is None:
                url = GSI_RIVER_VECTOR_TEMPLATE.format(z=eff_z, x=tx, y=ty)
                try:
                    resp = requests.get(url, headers=headers, timeout=timeout_sec)
                    if resp.status_code == 200 and resp.content:
                        gj = resp.json()
                        _cache_write(cache_dir, c_key, gj)
                except Exception:  # noqa: BLE001
                    gj = None
            if not isinstance(gj, dict):
                continue

            for feat in gj.get("features", []):
                props = feat.get("properties", {})
                if clean_name:
                    riv_nm = str(props.get("rivNm") or props.get("name") or "")
                    if riv_nm and clean_name not in riv_nm and riv_nm not in clean_name:
                        continue
                geom = feat.get("geometry", {})
                gtype = geom.get("type")
                coords = geom.get("coordinates", [])
                if gtype == "LineString" and len(coords) >= 2:
                    raw_ways.append([(float(c[1]), float(c[0])) for c in coords if len(c) >= 2])
                elif gtype == "MultiLineString":
                    for line in coords:
                        if len(line) >= 2:
                            raw_ways.append([(float(c[1]), float(c[0])) for c in line if len(c) >= 2])

    return stitch_way_segments(raw_ways)


def fetch_gsi_tributaries(
    bbox: tuple[float, float, float, float],
    zoom: int,
    *,
    cache_dir: Path | None = None,
    timeout_sec: int = 15,
) -> list[list[tuple[float, float]]]:
    """Fetch and stitch real river centerline network in bbox from GSI experimental_bvmap."""
    segs = fetch_gsi_bvmap_lines(
        bbox,
        zoom,
        "river",
        cache_dir=cache_dir,
        timeout_sec=timeout_sec,
    )
    if not segs:
        return []
    return stitch_way_segments(segs, snap_deg=0.002)


def _coastline_from_archipelago(
    waypoints: list[tuple[float, float]],
) -> list[list[tuple[float, float]]]:
    """Coarse offline fallback: the Natural Earth arc of the described stretch only.

    Never returns a whole island ring (the old behaviour when the end waypoints did not snap,
    which drew glowing lines along unrelated shores).
    """
    from src.assets.coastline_tracer import coarse_coast_arc

    if len(waypoints) < 2:
        return []
    arc = coarse_coast_arc(waypoints)
    return [arc] if arc else []


def resolve_route_geometry(
    route: dict[str, Any],
    view_bbox: tuple[float, float, float, float],
    effective_zoom: int,
    *,
    enable_network: bool = True,
    cache_dir: Path | None = None,
    timeout_sec: int = 20,
) -> tuple[list[list[tuple[float, float]]], str]:
    """Resolve real geographic LineStrings for a route, returning (polylines_latlon, source_tag)."""
    kind = str(route.get("kind", "rail"))
    raw_wps = [
        (float(wp["lat"]), float(wp["lon"]))
        for wp in route.get("waypoints", [])
        if isinstance(wp, dict) and "lat" in wp and "lon" in wp
    ]

    if kind == "vector_arrow" or route.get("snap_to_geo") is False:
        return ([raw_wps] if len(raw_wps) >= 2 else []), "waypoints_fallback"

    query_name = str(route.get("osm_query_name") or route.get("label") or "").strip()

    if raw_wps:
        lats = [p[0] for p in raw_wps]
        lons = [p[1] for p in raw_wps]
        pad = 0.22 if effective_zoom >= 9 else 0.55
        search_bbox = (
            min(view_bbox[0], min(lats) - pad),
            min(view_bbox[1], min(lons) - pad),
            max(view_bbox[2], max(lats) + pad),
            max(view_bbox[3], max(lons) + pad),
        )
    else:
        search_bbox = view_bbox

    # 1. Primary Japanese precision tracing: GSI experimental_bvmap PBF vector network + shortest path
    if kind in {"river", "diversion", "rail"} and enable_network and len(raw_wps) >= 2:
        lats = [p[0] for p in raw_wps]
        lons = [p[1] for p in raw_wps]
        route_bbox = (
            min(lats) - 0.06,
            min(lons) - 0.06,
            max(lats) + 0.06,
            max(lons) + 0.06,
        )
        bv_zoom = max(effective_zoom, 11)
        if kind == "rail":
            bv_segs = fetch_gsi_bvmap_lines(
                route_bbox,
                bv_zoom,
                "railway",
                cache_dir=cache_dir,
                timeout_sec=timeout_sec,
            )
        else:
            bv_segs = fetch_gsi_bvmap_lines(
                route_bbox,
                bv_zoom,
                "waterarea",
                cache_dir=cache_dir,
                timeout_sec=timeout_sec,
            ) + fetch_gsi_bvmap_lines(
                route_bbox,
                bv_zoom,
                "river",
                cache_dir=cache_dir,
                timeout_sec=timeout_sec,
            )
        if bv_segs:
            traced = trace_path_along_segments(bv_segs, raw_wps, snap_deg=0.05)
            if len(traced) >= 2:
                return [traced], "gsi_vector_tile"

    # 2. Fallback: Overpass API (if available) or GSI rvrcl
    if kind in {"river", "diversion", "rail"} and enable_network and query_name:
        stitched = fetch_overpass_feature(
            kind,
            query_name,
            search_bbox,
            cache_dir=cache_dir,
            timeout_sec=timeout_sec,
        )
        if stitched:
            clipped = (
                [clip_polyline_to_waypoints(stitched[0], raw_wps)]
                if raw_wps
                else stitched[:3]
            )
            return clipped, "osm_overpass"

        if kind in {"river", "diversion"} and effective_zoom >= 11:
            gsi_ways = fetch_gsi_river_vector_tiles(
                search_bbox,
                effective_zoom,
                cache_dir=cache_dir,
                timeout_sec=timeout_sec,
                river_name=query_name,
            )
            if gsi_ways:
                clipped = (
                    [clip_polyline_to_waypoints(gsi_ways[0], raw_wps)]
                    if raw_wps
                    else gsi_ways[:3]
                )
                return clipped, "gsi_vector_tile"

    # 3. Coastline: GSI 1/2,500 vector coastline traced along the waypoints (pixel-aligned with the
    #    GSI backdrops) → OSM coastline inside the same corridor → coarse Natural Earth arc.
    #    Every source is limited to the described stretch; nothing outside it is drawn.
    if kind == "coastline" and len(raw_wps) >= 2:
        from src.assets.coastline_tracer import corridor_clip, resolve_gsi_coastline, trace_coastline

        if effective_zoom >= 9:
            polys, method = resolve_gsi_coastline(
                raw_wps, cache_dir=cache_dir, enable_network=enable_network, timeout_sec=timeout_sec
            )
            if polys:
                return polys, ("gsi_coastline" if method == "traced" else "gsi_coastline_corridor")
        span_deg = max(view_bbox[2] - view_bbox[0], view_bbox[3] - view_bbox[1])
        if enable_network and span_deg <= 3.5:
            ways = fetch_overpass_feature("coastline", "", search_bbox, cache_dir=cache_dir, timeout_sec=timeout_sec)
            if ways:
                traced = trace_coastline(ways, raw_wps, snap_deg=0.05)
                if traced:
                    return [traced], "osm_overpass"
                pieces = corridor_clip(ways, raw_wps, radius_deg=0.02)
                if pieces:
                    return pieces, "osm_overpass"

        arch_coast = _coastline_from_archipelago(raw_wps)
        if arch_coast:
            return arch_coast, "natural_earth_japan"
        return ([raw_wps], "waypoints_fallback")

    return ([raw_wps] if len(raw_wps) >= 2 else []), "waypoints_fallback"


def fetch_nominatim_region_polygons(
    region_name: str,
    *,
    cache_dir: Path | None = None,
    timeout_sec: int = 15,
) -> list[list[tuple[float, float]]]:
    """Fetch administrative boundary Polygon/MultiPolygon rings via OSM Nominatim (cached)."""
    clean = _sanitize_feature_name(region_name)
    if not clean:
        return []
    cache_key = "nominatim_poly_" + hashlib.sha1(clean.encode("utf-8")).hexdigest()[:16]
    cached = _cache_read(cache_dir, cache_key)
    if isinstance(cached, list):
        return [[(float(p[0]), float(p[1])) for p in ring] for ring in cached if len(ring) >= 4]

    headers = {"User-Agent": "MapVideoStudio/1.0 (https://github.com/)"}
    try:
        resp = requests.get(
            "https://nominatim.openstreetmap.org/search",
            params={
                "q": clean,
                "format": "geojson",
                "polygon_geojson": 1,
                "countrycodes": "jp",
                "limit": 4,
            },
            headers=headers,
            timeout=min(15, timeout_sec),
        )
        if resp.status_code != 200:
            return []
        features = resp.json().get("features", [])
        # Prefer administrative boundary features with valid Polygon/MultiPolygon
        features_sorted = sorted(
            features,
            key=lambda f: (
                0
                if (f.get("properties", {}).get("category") == "boundary" or f.get("properties", {}).get("type") == "administrative")
                else 1
            ),
        )
        for feat in features_sorted:
            geom = feat.get("geometry") or {}
            gtype = geom.get("type")
            coords = geom.get("coordinates") or []
            rings: list[list[tuple[float, float]]] = []
            if gtype == "Polygon" and coords:
                outer = [(float(p[1]), float(p[0])) for p in coords[0] if len(p) >= 2]
                if len(outer) >= 4:
                    if outer[0] != outer[-1]:
                        outer.append(outer[0])
                    rings.append(outer)
            elif gtype == "MultiPolygon" and coords:
                for poly in coords:
                    if poly and len(poly[0]) >= 4:
                        outer = [(float(p[1]), float(p[0])) for p in poly[0] if len(p) >= 2]
                        if outer[0] != outer[-1]:
                            outer.append(outer[0])
                        rings.append(outer)
            if rings:
                rings.sort(key=len, reverse=True)
                rings = rings[:12]
                _cache_write(cache_dir, cache_key, [[[p[0], p[1]] for p in r] for r in rings])
                return rings
    except Exception:  # noqa: BLE001
        return []
    return []


def geocode_japan_place(
    query: str,
    *,
    geocoding_url: str = "https://msearch.gsi.go.jp/address-search/AddressSearch",
    cache_dir: Path | None = None,
    timeout_sec: int = 12,
    require_term: str = "",
) -> tuple[float, float] | None:
    """Resolve a Japanese place or landmark name to (lat, lon) via GSI AddressSearch (cached)."""
    clean = " ".join((query or "").split()).strip()
    if not clean:
        return None
    cache_key = "gsi_geo_" + hashlib.sha1(f"{clean}::{require_term}".encode("utf-8")).hexdigest()[:16]
    cached = _cache_read(cache_dir, cache_key)
    if isinstance(cached, list) and len(cached) == 2:
        return float(cached[0]), float(cached[1])

    try:
        resp = requests.get(
            geocoding_url,
            params={"q": clean},
            headers={"User-Agent": "MapVideoStudio/1.0"},
            timeout=min(12, timeout_sec),
        )
        if resp.status_code == 200:
            hits = resp.json()
            if isinstance(hits, list) and hits:
                term = (require_term or "").strip()
                if term:
                    matched_hits = [
                        h for h in hits if term in str(h.get("properties", {}).get("title", ""))
                    ]
                    if not matched_hits:
                        return None
                    hits = matched_hits
                # Prefer hit whose title matches clean best
                best = max(
                    hits,
                    key=lambda h: 1 if clean in str(h.get("properties", {}).get("title", "")) else 0,
                )
                coords = (best.get("geometry") or {}).get("coordinates") or []
                if len(coords) >= 2:
                    lat_v, lon_v = float(coords[1]), float(coords[0])
                    _cache_write(cache_dir, cache_key, [lat_v, lon_v])
                    return lat_v, lon_v
    except Exception:  # noqa: BLE001
        return None
    return None


def resolve_region_polygons(
    region_name: str,
    view_bbox: tuple[float, float, float, float],
    *,
    enable_network: bool = True,
    cache_dir: Path | None = None,
    timeout_sec: int = 20,
    prefecture_hint: str = "",
    municipality_code: str = "",
    admin_level: str = "auto",
    n03_dir: Path | None = None,
    n03_url_template: str = "",
    allow_approximate_fallback: bool = False,
    fallback_center: tuple[float, float] | None = None,
    fallback_radius_km: float | None = None,
) -> tuple[list[list[tuple[float, float]]], str]:
    """Resolve polygon rings (lat, lon) for a prefecture or municipality (N03/Overpass/Nominatim/fallback)."""
    parsed = parse_japanese_admin_name(region_name, prefecture_hint=prefecture_hint)
    clean = parsed["clean"] or _sanitize_feature_name(region_name)

    if admin_level == "prefecture":
        is_municipality = False
    elif admin_level == "municipality":
        is_municipality = True
    else:
        is_municipality = (
            parsed["admin_level"] == "municipality"
            or (
                clean.endswith(("市", "区", "町", "村"))
                and clean not in {"東京都", "北海道", "京都府", "大阪府"}
            )
        )

    if not is_municipality:
        pref = get_prefecture_record(clean or region_name)
        if pref and pref.get("polygons"):
            rings = [[(float(p[0]), float(p[1])) for p in ring] for ring in pref["polygons"]]
            return rings, "natural_earth_japan"

    muni_name = parsed["municipality"] or clean
    pref_name = parsed["prefecture"] or prefecture_hint
    pref_code = parsed["pref_code"]
    if not pref_name and muni_name:
        city_rec = lookup_city(muni_name)
        if city_rec and city_rec.get("prefecture"):
            pref_name = str(city_rec["prefecture"])
            p_rec = get_prefecture_record(pref_name)
            if p_rec:
                pref_code = str(p_rec["code"]).zfill(2)

    # 1. Local disk cache for resolved municipality rings (v2 stores dissolved outer boundaries)
    muni_cache_key = "muni_poly_v2_" + hashlib.sha1(
        f"{pref_name}::{muni_name}::{municipality_code}".encode("utf-8")
    ).hexdigest()[:16]
    if is_municipality and cache_dir is not None:
        cached = _cache_read(cache_dir, muni_cache_key)
        if isinstance(cached, dict) and isinstance(cached.get("rings"), list) and cached["rings"]:
            rings = [[(float(p[0]), float(p[1])) for p in r] for r in cached["rings"] if len(r) >= 4]
            if rings:
                return rings, str(cached.get("source") or "mlit_n03")

    # 2. Local or remote MLIT National Land Numerical Information (N03) GeoJSON
    eff_n03_dir = n03_dir or ((cache_dir / "n03") if cache_dir is not None else None)
    if is_municipality and (eff_n03_dir is not None or (enable_network and n03_url_template)):
        n03_rings = fetch_mlit_n03_municipality_polygons(
            muni_name or region_name,
            pref_code=pref_code,
            prefecture_name=pref_name,
            municipality_code=municipality_code,
            n03_dir=eff_n03_dir,
            url_template=n03_url_template,
            enable_network=enable_network,
            timeout_sec=timeout_sec,
        )
        if n03_rings:
            if cache_dir is not None:
                _cache_write(
                    cache_dir,
                    muni_cache_key,
                    {"source": "mlit_n03", "rings": [[[p[0], p[1]] for p in r] for r in n03_rings]},
                )
            return n03_rings, "mlit_n03"

    # 3. Online OSM Overpass / Nominatim
    if enable_network and (muni_name or clean or region_name.strip()):
        query_target = muni_name or clean or region_name
        stitched = fetch_overpass_feature(
            "region",
            query_target,
            view_bbox,
            cache_dir=cache_dir,
            timeout_sec=timeout_sec,
        )
        if stitched:
            rings_ov: list[list[tuple[float, float]]] = []
            for poly in stitched[:16]:
                if len(poly) >= 4:
                    closed = list(poly)
                    if closed[0] != closed[-1]:
                        closed.append(closed[0])
                    rings_ov.append(closed)
            if rings_ov:
                if cache_dir is not None:
                    _cache_write(
                        cache_dir,
                        muni_cache_key,
                        {"source": "osm_overpass", "rings": [[[p[0], p[1]] for p in r] for r in rings_ov]},
                    )
                return rings_ov, "osm_overpass"

        nom_query = f"{pref_name} {query_target}".strip() if (pref_name and pref_name not in query_target) else query_target
        nom_rings = fetch_nominatim_region_polygons(
            nom_query,
            cache_dir=cache_dir,
            timeout_sec=timeout_sec,
        )
        if not nom_rings and nom_query != query_target:
            nom_rings = fetch_nominatim_region_polygons(
                query_target,
                cache_dir=cache_dir,
                timeout_sec=timeout_sec,
            )
        if nom_rings:
            if cache_dir is not None:
                _cache_write(
                    cache_dir,
                    muni_cache_key,
                    {"source": "osm_nominatim", "rings": [[[p[0], p[1]] for p in r] for r in nom_rings]},
                )
            return nom_rings, "osm_nominatim"

    # 4. Explicit approximate fallback ONLY when requested (e.g., offline video rendering)
    if allow_approximate_fallback:
        center = fallback_center
        if center is None:
            city_hit = lookup_city(muni_name or clean)
            if city_hit is not None:
                center = (float(city_hit["lat"]), float(city_hit["lon"]))
        if center is not None:
            radius = float(fallback_radius_km) if fallback_radius_km is not None else 6.5
            return build_approximate_municipality_polygon(center[0], center[1], radius_km=radius), "approximate_fallback"

    return [], "none"
