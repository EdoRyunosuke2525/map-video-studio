"""Lightweight pure-Python GSI Mapbox Vector Tile (.pbf) decoder and river/rail tracer."""

from __future__ import annotations

import heapq
import math
from pathlib import Path
from typing import Any

import requests

from src.assets.japan_geo import latlon_to_tile, world_pixel_to_latlon

GSI_BVMAP_TEMPLATE = (
    "https://cyberjapandata.gsi.go.jp/xyz/experimental_bvmap/{z}/{x}/{y}.pbf"
)


def _read_varint(buf: bytes, idx: int) -> tuple[int, int]:
    val = 0
    shift = 0
    while idx < len(buf):
        b = buf[idx]
        idx += 1
        val |= (b & 0x7F) << shift
        if not (b & 0x80):
            return val, idx
        shift += 7
    return val, idx


def _parse_proto_fields(buf: bytes) -> list[tuple[int, int, Any]]:
    idx = 0
    out: list[tuple[int, int, Any]] = []
    length = len(buf)
    while idx < length:
        tag, idx = _read_varint(buf, idx)
        field_no = tag >> 3
        wire_type = tag & 7
        if wire_type == 0:
            val, idx = _read_varint(buf, idx)
            out.append((field_no, wire_type, val))
        elif wire_type == 2:
            sub_len, idx = _read_varint(buf, idx)
            val_bytes = buf[idx : idx + sub_len]
            idx += sub_len
            out.append((field_no, wire_type, val_bytes))
        elif wire_type == 1:
            idx += 8
        elif wire_type == 5:
            idx += 4
        else:
            break
    return out


def _read_packed_uint32(buf: bytes) -> list[int]:
    idx = 0
    vals: list[int] = []
    while idx < len(buf):
        v, idx = _read_varint(buf, idx)
        vals.append(v)
    return vals


def _zigzag_decode(n: int) -> int:
    return (n >> 1) ^ -(n & 1)


def decode_mvt_layer_lines(
    pbf_bytes: bytes,
    target_layer: str,
    tx: int,
    ty: int,
    zoom: int,
) -> list[list[tuple[float, float]]]:
    """Decode LineString/Polygon-boundary coordinates from one MVT layer into (lat, lon) lists."""
    polylines: list[list[tuple[float, float]]] = []
    for fn, wt, val in _parse_proto_fields(pbf_bytes):
        if fn != 3 or wt != 2:
            continue
        layer_fields = _parse_proto_fields(val)
        layer_name = ""
        extent = 4096
        features_raw: list[bytes] = []
        for l_fn, l_wt, l_val in layer_fields:
            if l_fn == 1 and l_wt == 2:
                layer_name = l_val.decode("utf-8", errors="replace")
            elif l_fn == 5 and l_wt == 0:
                extent = max(1, int(l_val))
            elif l_fn == 2 and l_wt == 2:
                features_raw.append(l_val)

        if layer_name != target_layer:
            continue

        for feat_bytes in features_raw:
            geom_type = 0
            geom_ints: list[int] = []
            for f_fn, f_wt, f_val in _parse_proto_fields(feat_bytes):
                if f_fn == 3 and f_wt == 0:
                    geom_type = int(f_val)
                elif f_fn == 4 and f_wt == 2:
                    geom_ints = _read_packed_uint32(f_val)
            if geom_type not in {2, 3} or not geom_ints:
                continue

            cur_x = 0
            cur_y = 0
            cur_line: list[tuple[float, float]] = []
            i = 0
            while i < len(geom_ints):
                cmd_int = geom_ints[i]
                i += 1
                cmd = cmd_int & 0x7
                count = cmd_int >> 3
                if cmd == 1:  # MoveTo
                    if len(cur_line) >= 2:
                        polylines.append(cur_line)
                    cur_line = []
                    for _ in range(count):
                        if i + 1 >= len(geom_ints):
                            break
                        cur_x += _zigzag_decode(geom_ints[i])
                        cur_y += _zigzag_decode(geom_ints[i + 1])
                        i += 2
                        wx = (tx + cur_x / float(extent)) * 256.0
                        wy = (ty + cur_y / float(extent)) * 256.0
                        cur_line.append(world_pixel_to_latlon(wx, wy, zoom))
                elif cmd == 2:  # LineTo
                    for _ in range(count):
                        if i + 1 >= len(geom_ints):
                            break
                        cur_x += _zigzag_decode(geom_ints[i])
                        cur_y += _zigzag_decode(geom_ints[i + 1])
                        i += 2
                        wx = (tx + cur_x / float(extent)) * 256.0
                        wy = (ty + cur_y / float(extent)) * 256.0
                        cur_line.append(world_pixel_to_latlon(wx, wy, zoom))
                elif cmd == 7:  # ClosePath
                    if len(cur_line) >= 2 and cur_line[0] != cur_line[-1]:
                        cur_line.append(cur_line[0])
                else:
                    break
            if len(cur_line) >= 2:
                polylines.append(cur_line)

    return polylines


def fetch_gsi_bvmap_lines(
    bbox: tuple[float, float, float, float],
    zoom: int,
    layer_name: str,
    *,
    cache_dir: Path | None = None,
    timeout_sec: int = 15,
) -> list[list[tuple[float, float]]]:
    """Fetch and decode GSI experimental_bvmap vector lines covering bbox."""
    eff_z = min(max(int(zoom), 10), 14)
    s, w, n, e = bbox

    # Step down zoom (no lower than 10, where river/railway layers exist) to keep tile count <= 30
    while eff_z > 10:
        tx1, ty2 = latlon_to_tile(s, w, eff_z)
        tx2, ty1 = latlon_to_tile(n, e, eff_z)
        if (abs(tx2 - tx1) + 1) * (abs(ty2 - ty1) + 1) <= 30:
            break
        eff_z -= 1

    tx1, ty2 = latlon_to_tile(s, w, eff_z)
    tx2, ty1 = latlon_to_tile(n, e, eff_z)
    min_tx, max_tx = min(tx1, tx2), max(tx1, tx2)
    min_ty, max_ty = min(ty1, ty2), max(ty1, ty2)
    if (max_tx - min_tx + 1) * (max_ty - min_ty + 1) > 42:
        return []

    headers = {"User-Agent": "MapVideoStudio/1.0"}
    all_lines: list[list[tuple[float, float]]] = []

    for ty in range(min_ty, max_ty + 1):
        for tx in range(min_tx, max_tx + 1):
            pbf_bytes: bytes | None = None
            cache_path: Path | None = None
            if cache_dir is not None:
                cache_path = cache_dir / "bvmap" / str(eff_z) / str(tx) / f"{ty}.pbf"
                if cache_path.is_file() and cache_path.stat().st_size > 0:
                    pbf_bytes = cache_path.read_bytes()

            if pbf_bytes is None:
                url = GSI_BVMAP_TEMPLATE.format(z=eff_z, x=tx, y=ty)
                try:
                    resp = requests.get(url, headers=headers, timeout=timeout_sec)
                    if resp.status_code == 200 and resp.content:
                        pbf_bytes = resp.content
                        if cache_path is not None:
                            cache_path.parent.mkdir(parents=True, exist_ok=True)
                            cache_path.write_bytes(pbf_bytes)
                except Exception:  # noqa: BLE001
                    pbf_bytes = None

            if pbf_bytes:
                all_lines.extend(decode_mvt_layer_lines(pbf_bytes, layer_name, tx, ty, eff_z))

    return all_lines


def _seg_length(pts: list[tuple[float, float]]) -> float:
    return sum(
        math.hypot(pts[i + 1][0] - pts[i][0], pts[i + 1][1] - pts[i][1])
        for i in range(len(pts) - 1)
    )


def trace_path_along_segments(
    segments: list[list[tuple[float, float]]],
    waypoints: list[tuple[float, float]],
    snap_deg: float = 0.05,
) -> list[tuple[float, float]]:
    """Trace shortest real polyline path connecting waypoints through a vertex-level vector graph."""
    if len(waypoints) < 2 or not segments:
        return []

    q_eps = 0.0004
    nodes: list[tuple[float, float]] = []
    node_map: dict[tuple[int, int], int] = {}
    adj: dict[int, list[tuple[int, float]]] = {}
    direct_neighbors: dict[int, set[int]] = {}

    def _get_node(pt: tuple[float, float]) -> int:
        key = (round(pt[0] / q_eps), round(pt[1] / q_eps))
        existing = node_map.get(key)
        if existing is not None:
            return existing
        nid = len(nodes)
        nodes.append(pt)
        node_map[key] = nid
        return nid

    for seg in segments:
        if len(seg) < 2:
            continue
        # Skip tiny isolated ponds (< ~400m span)
        if len(seg) >= 4 and seg[0] == seg[-1]:
            lats = [p[0] for p in seg]
            lons = [p[1] for p in seg]
            if max(lats) - min(lats) < 0.004 and max(lons) - min(lons) < 0.004:
                continue
        for i in range(len(seg) - 1):
            u = _get_node(seg[i])
            v = _get_node(seg[i + 1])
            if u == v:
                continue
            w = max(1e-6, math.hypot(nodes[v][0] - nodes[u][0], nodes[v][1] - nodes[u][1]))
            if v not in direct_neighbors.get(u, ()):
                adj.setdefault(u, []).append((v, w))
                adj.setdefault(v, []).append((u, w))
                direct_neighbors.setdefault(u, set()).add(v)
                direct_neighbors.setdefault(v, set()).add(u)

    if not nodes:
        return []

    # Bridge minor gaps across bridges, weirs, and tile boundaries (<= 0.006 deg)
    bridge_eps = 0.006
    node_grid: dict[tuple[int, int], list[int]] = {}
    for nid, pt in enumerate(nodes):
        node_grid.setdefault((int(pt[0] // bridge_eps), int(pt[1] // bridge_eps)), []).append(nid)

    for nid, pt in enumerate(nodes):
        gx, gy = int(pt[0] // bridge_eps), int(pt[1] // bridge_eps)
        existing_nbrs = direct_neighbors.get(nid, set())
        candidates: list[tuple[float, int]] = []
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for other in node_grid.get((gx + dx, gy + dy), []):
                    if other <= nid or other in existing_nbrs:
                        continue
                    d = math.hypot(nodes[other][0] - pt[0], nodes[other][1] - pt[1])
                    if q_eps * 2.0 < d <= bridge_eps:
                        candidates.append((d, other))
        if candidates:
            candidates.sort()
            for d, other in candidates[:3]:
                w = d * 2.5
                adj.setdefault(nid, []).append((other, w))
                adj.setdefault(other, []).append((nid, w))

    def _nearest_node(wp: tuple[float, float]) -> int | None:
        best_id: int | None = None
        best_d = snap_deg
        for nid, pt in enumerate(nodes):
            d = math.hypot(pt[0] - wp[0], pt[1] - wp[1])
            if d < best_d:
                best_d = d
                best_id = nid
        return best_id

    full_path: list[tuple[float, float]] = []
    for idx in range(len(waypoints) - 1):
        wp_a = waypoints[idx]
        wp_b = waypoints[idx + 1]
        na = _nearest_node(wp_a)
        nb = _nearest_node(wp_b)
        if na is None or nb is None:
            return []

        direct_dist = math.hypot(wp_b[0] - wp_a[0], wp_b[1] - wp_a[1])
        max_allowed = 3.8 * direct_dist + 0.08

        dist_map: dict[int, float] = {na: 0.0}
        prev_map: dict[int, int] = {}
        pq: list[tuple[float, int]] = [(0.0, na)]
        found = False

        while pq:
            cur_d, u = heapq.heappop(pq)
            if cur_d > dist_map.get(u, float("inf")):
                continue
            if u == nb:
                found = True
                break
            if cur_d > max_allowed:
                break
            for v, w in adj.get(u, []):
                nd = cur_d + w
                if nd < dist_map.get(v, float("inf")) and nd <= max_allowed:
                    dist_map[v] = nd
                    prev_map[v] = u
                    heapq.heappush(pq, (nd, v))

        if not found:
            return []

        seg_path: list[tuple[float, float]] = []
        cur = nb
        while cur != na:
            seg_path.append(nodes[cur])
            cur = prev_map[cur]
        seg_path.append(nodes[na])
        seg_path.reverse()

        if not full_path:
            full_path.extend(seg_path)
        else:
            full_path.extend(seg_path[1:] if seg_path[0] == full_path[-1] else seg_path)

    return full_path
