"""High-detail coastline tracing for ``map_coastline_glow`` (routes[].kind == "coastline").

Why the old trace looked rough:

* the offline source was Natural Earth 10m (~1 km vertex spacing) snapped with a 1.2° tolerance,
  so the line cut across bays and could jump to an unrelated shore;
* the Overpass path kept only the *longest* stitched way (``stitched[0]``) and clipped it with a
  1° snap radius, so a coast split at a river mouth or harbour came out partial or wrong;
* the river/rail tracer it shared quantises vertices to ~40 m, losing small headlands.

This module instead traces the GSI optimal vector tile ``coastline`` layer (国土地理院 最適化
ベクトルタイル, z14+, 1/2,500-class 海岸線; ftCode 5101-5103, sea coast only — lakes/rivers are
not in the layer). It is the same survey data as the GSI raster tiles used as backdrops, so it
registers with them pixel for pixel. Only z14 tiles inside a corridor around the script's
waypoints are fetched (the target stretch, never the whole view), vertices are kept at ~1 m
precision, and a shortest path along the coast graph is traced from waypoint to waypoint;
river-mouth / harbour gaps are bridged only between dangling line ends.
"""

from __future__ import annotations

import heapq
import math
from pathlib import Path
from typing import Any, Iterable

import requests

from src.assets.gsi_vector import GSI_BVMAP_TEMPLATE, _parse_proto_fields, _read_packed_uint32, _zigzag_decode
from src.assets.japan_geo import latlon_to_tile, world_pixel_to_latlon

COAST_LAYER = "coastline"
COAST_ZOOM = 14  # the GSI coastline layer only exists from z14
COAST_FT_CODES = {5101, 5102, 5103}
MAX_TILES = 160
NODE_QUANT_DEG = 1e-5  # ~1 m: joins line ends shared across tile borders without losing detail
GAP_BRIDGE_DEG = 0.012  # ~1.2 km: river mouths / harbour entrances between dangling ends
DRAW_GAP_DEG = 0.0015  # ~150 m: wider gap bridges are routed through but not drawn
SEAM_DEG = 0.0002  # ~20 m: tile-buffer overlaps (end → nearby vertex of the neighbouring tile)
SNAP_DEG = 0.03  # waypoint → nearest coast vertex (~3 km)
LatLon = tuple[float, float]


# ---------------------------------------------------------------------------------------------
# tiles
# ---------------------------------------------------------------------------------------------


def _densify(waypoints: list[LatLon], step_deg: float) -> list[LatLon]:
    out: list[LatLon] = []
    for a, b in zip(waypoints, waypoints[1:]):
        n = max(1, int(math.ceil(math.hypot(b[0] - a[0], b[1] - a[1]) / step_deg)))
        out.extend((a[0] + (b[0] - a[0]) * t / n, a[1] + (b[1] - a[1]) * t / n) for t in range(n))
    out.append(waypoints[-1])
    return out


def corridor_tiles(waypoints: list[LatLon], zoom: int = COAST_ZOOM, buffer_deg: float = 0.03) -> list[tuple[int, int]]:
    """z/x/y tiles intersecting a buffered corridor along the waypoint polyline (sorted)."""
    if not waypoints:
        return []
    tiles: set[tuple[int, int]] = set()
    pts = _densify(waypoints, step_deg=0.004) if len(waypoints) >= 2 else list(waypoints)
    for lat, lon in pts:
        x0, y1 = latlon_to_tile(lat - buffer_deg, lon - buffer_deg, zoom)
        x1, y0 = latlon_to_tile(lat + buffer_deg, lon + buffer_deg, zoom)
        for x in range(min(x0, x1), max(x0, x1) + 1):
            for y in range(min(y0, y1), max(y0, y1) + 1):
                tiles.add((x, y))
    return sorted(tiles)


def decode_coastline_features(pbf: bytes, tx: int, ty: int, zoom: int, ft_codes: set[int] | None = None) -> list[list[LatLon]]:
    """LineStrings of the GSI `coastline` layer (filtered by ftCode) as (lat, lon) lists."""
    lines: list[list[LatLon]] = []
    for fn, wt, val in _parse_proto_fields(pbf):
        if fn != 3 or wt != 2:
            continue
        fields = _parse_proto_fields(val)
        name = next((v.decode("utf-8", "replace") for f, w, v in fields if f == 1 and w == 2), "")
        if name != COAST_LAYER:
            continue
        extent = next((int(v) for f, w, v in fields if f == 5 and w == 0), 4096) or 4096
        keys = [v.decode("utf-8", "replace") for f, w, v in fields if f == 3 and w == 2]
        values: list[Any] = []
        for f, w, v in fields:
            if f == 4 and w == 2:
                for _vf, _vw, vv in _parse_proto_fields(v):
                    values.append(vv.decode("utf-8", "replace") if isinstance(vv, bytes) else vv)
        for f, w, feat in fields:
            if f != 2 or w != 2:
                continue
            props: dict[str, Any] = {}
            geom: list[int] = []
            gtype = 0
            for ff, fw, fv in _parse_proto_fields(feat):
                if ff == 2 and fw == 2:
                    tags = _read_packed_uint32(fv)
                    for i in range(0, len(tags) - 1, 2):
                        if tags[i] < len(keys) and tags[i + 1] < len(values):
                            props[keys[tags[i]]] = values[tags[i + 1]]
                elif ff == 3 and fw == 0:
                    gtype = int(fv)
                elif ff == 4 and fw == 2:
                    geom = _read_packed_uint32(fv)
            if gtype != 2 or not geom:
                continue
            try:
                code = int(props.get("ftCode") or 0)
            except (TypeError, ValueError):
                code = 0
            if ft_codes is not None and code and code not in ft_codes:
                continue
            x = y = 0
            cur: list[LatLon] = []
            i = 0
            while i < len(geom):
                cmd, count = geom[i] & 7, geom[i] >> 3
                i += 1
                if cmd == 1:
                    if len(cur) >= 2:
                        lines.append(cur)
                    cur = []
                if cmd in (1, 2):
                    for _ in range(count):
                        if i + 1 >= len(geom):
                            break
                        x += _zigzag_decode(geom[i])
                        y += _zigzag_decode(geom[i + 1])
                        i += 2
                        cur.append(world_pixel_to_latlon((tx + x / extent) * 256.0, (ty + y / extent) * 256.0, zoom))
                else:
                    break
            if len(cur) >= 2:
                lines.append(cur)
    return lines


def fetch_gsi_coastline_segments(
    waypoints: list[LatLon],
    *,
    cache_dir: Path | None = None,
    enable_network: bool = True,
    timeout_sec: int = 15,
    max_tiles: int = MAX_TILES,
    buffer_deg: float = 0.03,
) -> list[list[LatLon]]:
    """GSI z14 coastline segments inside the corridor around `waypoints` (cached .pbf)."""
    tiles: list[tuple[int, int]] = []
    for buf in (buffer_deg, buffer_deg / 2.0, buffer_deg / 5.0):  # narrow the corridor for long coasts
        tiles = corridor_tiles(waypoints, COAST_ZOOM, buf)
        if len(tiles) <= max_tiles:
            break
    if not tiles or len(tiles) > max_tiles:
        return []
    out: list[list[LatLon]] = []
    headers = {"User-Agent": "MapVideoStudio/1.0"}
    for tx, ty in tiles:
        pbf: bytes | None = None
        cache_path = cache_dir / "bvmap" / str(COAST_ZOOM) / str(tx) / f"{ty}.pbf" if cache_dir else None
        if cache_path is not None and cache_path.is_file():
            pbf = cache_path.read_bytes()
        elif enable_network:
            try:
                resp = requests.get(GSI_BVMAP_TEMPLATE.format(z=COAST_ZOOM, x=tx, y=ty), headers=headers, timeout=timeout_sec)
                if resp.status_code == 200:
                    pbf = resp.content
                elif resp.status_code == 404:
                    pbf = b""  # open sea / no data: cache the miss
                if pbf is not None and cache_path is not None:
                    cache_path.parent.mkdir(parents=True, exist_ok=True)
                    cache_path.write_bytes(pbf)
            except Exception:  # noqa: BLE001 - network hiccup: fall back to coarser sources
                pbf = None
        if pbf:
            out.extend(decode_coastline_features(pbf, tx, ty, COAST_ZOOM, COAST_FT_CODES))
    return out


# ---------------------------------------------------------------------------------------------
# tracing
# ---------------------------------------------------------------------------------------------


def _dist(a: LatLon, b: LatLon) -> float:
    # Equirectangular metric in degrees (longitude scaled by cos(lat)) — good enough locally.
    k = math.cos(math.radians((a[0] + b[0]) / 2.0))
    return math.hypot(a[0] - b[0], (a[1] - b[1]) * k)


def trace_coastline(
    segments: Iterable[list[LatLon]],
    waypoints: list[LatLon],
    *,
    snap_deg: float = SNAP_DEG,
    gap_bridge_deg: float = GAP_BRIDGE_DEG,
    detour_factor: float = 6.0,
) -> list[LatLon]:
    """Shortest path along the coast graph through every waypoint in order ([] if impossible)."""
    parts = trace_coastline_parts(
        segments, waypoints, snap_deg=snap_deg, gap_bridge_deg=gap_bridge_deg, detour_factor=detour_factor,
        draw_gap_deg=math.inf,
    )
    return parts[0] if parts else []


def trace_coastline_parts(
    segments: Iterable[list[LatLon]],
    waypoints: list[LatLon],
    *,
    snap_deg: float = SNAP_DEG,
    gap_bridge_deg: float = GAP_BRIDGE_DEG,
    detour_factor: float = 6.0,
    draw_gap_deg: float = DRAW_GAP_DEG,
) -> list[list[LatLon]]:
    """Like :func:`trace_coastline`, but split where the route jumps a gap wider than `draw_gap_deg`.

    Gap bridges (river mouths, harbour entrances) only exist to route along the shore; drawing
    them would put a straight glowing line across open water, so they become breaks.
    """
    if len(waypoints) < 2:
        return []
    nodes: list[LatLon] = []
    index: dict[tuple[int, int], int] = {}
    adj: dict[int, dict[int, float]] = {}
    seg_of: dict[int, set[int]] = {}

    def node(pt: LatLon) -> int:
        key = (round(pt[0] / NODE_QUANT_DEG), round(pt[1] / NODE_QUANT_DEG))
        nid = index.get(key)
        if nid is None:
            nid = len(nodes)
            nodes.append(pt)
            index[key] = nid
        return nid

    def link(u: int, v: int, w: float) -> None:
        if u == v:
            return
        if w < adj.setdefault(u, {}).get(v, math.inf):
            adj[u][v] = w
            adj.setdefault(v, {})[u] = w

    for seg_id, seg in enumerate(segments):
        prev = None
        for pt in seg:
            cur = node(pt)
            seg_of.setdefault(cur, set()).add(seg_id)
            if prev is not None:
                link(prev, cur, _dist(nodes[prev], nodes[cur]))
            prev = cur
    if not nodes:
        return []

    # Bridge gaps (river mouths, harbour entrances, tile seams) between dangling line ends only,
    # so the path never shortcuts across a bay through the middle of a coastline.
    # Vector tiles clip lines with a buffer *beyond* the tile edge, so neighbouring tiles' lines
    # overlap: a dangling end then sits next to an interior vertex of the other tile's line.
    # Seams are joined end→any vertex within SEAM_DEG; real gaps end→end within gap_bridge_deg.
    bridges: set[frozenset[int]] = set()
    ends = [n for n in range(len(nodes)) if len(adj.get(n, {})) <= 1]
    end_set = set(ends)
    cell = max(gap_bridge_deg, 1e-6)
    grid: dict[tuple[int, int], list[int]] = {}
    for n in range(len(nodes)):
        grid.setdefault((int(nodes[n][0] // cell), int(nodes[n][1] // cell)), []).append(n)
    for n in ends:
        gx, gy = int(nodes[n][0] // cell), int(nodes[n][1] // cell)
        seam: list[tuple[float, int]] = []
        gaps: list[tuple[float, int]] = []
        own = adj.get(n, {})
        own_segs = seg_of.get(n, set())
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for m in grid.get((gx + dx, gy + dy), []):
                    # only join *other* lines: a shortcut to a vertex of the same line would
                    # skip a headland and swallow the real river-mouth bridge below.
                    if m == n or m in own or seg_of.get(m, set()) & own_segs:
                        continue
                    d = _dist(nodes[n], nodes[m])
                    if d <= SEAM_DEG:
                        seam.append((d, m))
                    elif m in end_set and d <= gap_bridge_deg:
                        gaps.append((d, m))
        for d, m in sorted(seam)[:2]:
            link(n, m, d + 1e-7)
        for d, m in sorted(gaps)[:2]:
            link(n, m, d * 1.5 + 1e-5)
            bridges.add(frozenset((n, m)))

    def nearest(wp: LatLon) -> int | None:
        best_id, best_d = None, snap_deg
        for nid, pt in enumerate(nodes):
            d = _dist(pt, wp)
            if d < best_d:
                best_id, best_d = nid, d
        return best_id

    snapped = [nearest(wp) for wp in waypoints]
    if any(s is None for s in snapped):
        return []
    path: list[int] = []
    for (a, b), (wa, wb) in zip(zip(snapped, snapped[1:]), zip(waypoints, waypoints[1:])):
        assert a is not None and b is not None
        budget = detour_factor * _dist(wa, wb) + 0.15
        dist = {a: 0.0}
        prev: dict[int, int] = {}
        pq = [(0.0, a)]
        found = a == b
        while pq and not found:
            d, u = heapq.heappop(pq)
            if d > dist.get(u, math.inf) or d > budget:
                continue
            if u == b:
                found = True
                break
            for v, w in adj.get(u, {}).items():
                nd = d + w
                if nd < dist.get(v, math.inf) and nd <= budget:
                    dist[v] = nd
                    prev[v] = u
                    heapq.heappush(pq, (nd, v))
        if not found:
            return []
        leg = [b]
        while leg[-1] != a:
            leg.append(prev[leg[-1]])
        leg.reverse()
        path.extend(leg if not path else leg[1:])
    parts: list[list[LatLon]] = [[nodes[path[0]]]] if path else []
    for u, v in zip(path, path[1:]):
        if frozenset((u, v)) in bridges and _dist(nodes[u], nodes[v]) > draw_gap_deg:
            parts.append([nodes[v]])
        else:
            parts[-1].append(nodes[v])
    return [pt for pt in parts if len(pt) >= 2]


def polyline_length(points: list[LatLon]) -> float:
    return sum(_dist(a, b) for a, b in zip(points, points[1:]))


def coarse_coast_arc(waypoints: list[LatLon], max_snap_deg: float = 0.15) -> list[LatLon]:
    """The Natural Earth 10m arc between the first and last waypoint, or [] when it does not fit.

    Unlike the old fallback this never returns a whole island ring: the arc must start and end
    near the end waypoints and stay comparable in length to the waypoint path.
    """
    from src.assets.japan_geo import load_japan_coastlines
    from src.assets.vector_fetcher import clip_polyline_to_waypoints

    rings = load_japan_coastlines()
    if not rings or len(waypoints) < 2:
        return []
    best = min(rings, key=lambda r: sum(min(_dist(p, wp) for p in r) for wp in waypoints))
    arc = clip_polyline_to_waypoints(best, waypoints, max_snap_deg=max_snap_deg)
    if len(arc) < 2 or len(arc) >= len(best) - 1:
        return []
    if _dist(arc[0], waypoints[0]) > max_snap_deg or _dist(arc[-1], waypoints[-1]) > max_snap_deg:
        return []
    if polyline_length(arc) > 4.0 * polyline_length(waypoints) + 0.2:
        return []
    return arc


def point_to_polyline_dist(p: LatLon, polyline: list[LatLon]) -> float:
    """Distance (deg, cos-lat scaled) from p to the nearest point on a polyline."""
    if len(polyline) == 1:
        return _dist(p, polyline[0])
    k = math.cos(math.radians(p[0]))
    best = math.inf
    px, py = p[1] * k, p[0]
    for a, b in zip(polyline, polyline[1:]):
        ax, ay, bx, by = a[1] * k, a[0], b[1] * k, b[0]
        dx, dy = bx - ax, by - ay
        seg2 = dx * dx + dy * dy
        t = 0.0 if seg2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg2))
        best = min(best, math.hypot(px - (ax + t * dx), py - (ay + t * dy)))
    return best


def corridor_clip(
    segments: Iterable[list[LatLon]],
    guide: list[LatLon],
    radius_deg: float = 0.015,
    min_len_deg: float = 0.002,
) -> list[list[LatLon]]:
    """Pieces of `segments` within `radius_deg` of `guide`, ordered along the guide.

    Used when the coast between the waypoints is not one connected line (harbours, river
    mouths, offshore breakwaters): every drawn vertex is still real 1/2,500 coast data, and
    nothing outside the described stretch is drawn.
    """
    from src.assets.vector_fetcher import stitch_way_segments

    pieces: list[list[LatLon]] = []
    for seg in segments:
        cur: list[LatLon] = []
        for pt in seg:
            if point_to_polyline_dist(pt, guide) <= radius_deg:
                cur.append(pt)
            elif cur:
                if len(cur) >= 2:
                    pieces.append(cur)
                cur = []
        if len(cur) >= 2:
            pieces.append(cur)
    stitched = [p for p in stitch_way_segments(pieces, snap_deg=SEAM_DEG) if polyline_length(p) >= min_len_deg]

    def along(poly: list[LatLon]) -> float:
        mid = poly[len(poly) // 2]
        return min(range(len(guide)), key=lambda i: _dist(guide[i], mid))

    return sorted(stitched, key=along)


def snap_to_polyline(point: LatLon, polyline: list[LatLon]) -> LatLon:
    return min(polyline, key=lambda p: _dist(p, point)) if polyline else point


def resolve_gsi_coastline(
    waypoints: list[LatLon],
    *,
    cache_dir: Path | None = None,
    enable_network: bool = True,
    timeout_sec: int = 15,
) -> tuple[list[list[LatLon]], str]:
    """High-detail coastline for the stretch described by `waypoints`.

    Returns ``(polylines, method)``: ``([path], "traced")`` for a continuous trace,
    ``(pieces, "corridor")`` for real coast pieces inside the stretch's corridor, or
    ``([], "")`` when no GSI data is available (caller falls back to coarser sources).

    Script waypoints are often a few km off the water line. They are first pulled onto the coarse
    Natural Earth arc of the same stretch, which also shapes the tile corridor, so the z14 tiles
    actually contain the shore being described (and nothing much else).
    """
    if len(waypoints) < 2:
        return [], ""
    guide = coarse_coast_arc(waypoints)
    anchors = [snap_to_polyline(wp, guide) for wp in waypoints] if guide else list(waypoints)
    corridor = _thin(guide, 0.01) if guide else anchors
    segments = fetch_gsi_coastline_segments(
        corridor, cache_dir=cache_dir, enable_network=enable_network, timeout_sec=timeout_sec
    )
    if not segments:
        return [], ""
    for wps in (list(waypoints), anchors, [anchors[0], anchors[-1]]):
        parts = trace_coastline_parts(segments, wps)
        # A trace that wanders far beyond the described stretch is worse than none.
        if parts and sum(polyline_length(x) for x in parts) <= 5.0 * polyline_length(wps) + 0.05:
            return parts, "traced"
    guide_line = guide or list(waypoints)
    pieces = corridor_clip(segments, guide_line)
    return (pieces, "corridor") if pieces else ([], "")


def despike_pixels(points: list[dict[str, Any]], max_spike_px: float = 8.0, ratio: float = 0.35) -> list[dict[str, Any]]:
    """Remove out-and-back spikes shorter than `max_spike_px` (rocks / tiny breakwaters).

    At low zoom the 1/2,500 coast data contains features far below the backdrop's own
    generalisation; they render as hair-like noise. A vertex is a spike when the detour through
    it is short and its neighbours almost touch (|prev-next| < ratio * detour).
    """
    pts = list(points)
    changed = True
    while changed and len(pts) > 3:
        changed = False
        out = [pts[0]]
        i = 1
        while i < len(pts) - 1:
            a, b, c = out[-1], pts[i], pts[i + 1]
            d1 = math.hypot(b["x"] - a["x"], b["y"] - a["y"])
            d2 = math.hypot(c["x"] - b["x"], c["y"] - b["y"])
            dac = math.hypot(c["x"] - a["x"], c["y"] - a["y"])
            if d1 + d2 <= max_spike_px * 2 and dac < ratio * (d1 + d2):
                changed = True
                i += 1
                continue
            out.append(b)
            i += 1
        out.append(pts[-1])
        pts = out
    return pts


def _thin(points: list[LatLon], min_step: float) -> list[LatLon]:
    out = points[:1]
    for p in points[1:]:
        if _dist(out[-1], p) >= min_step:
            out.append(p)
    if points and out[-1] != points[-1]:
        out.append(points[-1])
    return out


__all__ = [
    "COAST_ZOOM",
    "corridor_tiles",
    "decode_coastline_features",
    "fetch_gsi_coastline_segments",
    "resolve_gsi_coastline",
    "trace_coastline",
    "trace_coastline_parts",
]
