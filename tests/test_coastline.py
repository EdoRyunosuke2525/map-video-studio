"""High-detail coastline tracing (GSI z14 coastline layer) and its scope / registration checks.

All offline: a tiny Mapbox Vector Tile is encoded here, backdrops are synthetic PIL images.
"""

from __future__ import annotations

import math
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from src.assets import coastline_tracer as ct
from src.assets.coastline_verifier import alignment_report, scope_report, verify_coastline
from src.assets.japan_geo import latlon_to_tile, latlon_to_world_pixel, world_pixel_to_latlon


# ------------------------------------------------------------------------------------------
# minimal MVT encoder (protobuf) for the decoder test
# ------------------------------------------------------------------------------------------


def _varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _field(no: int, wire: int, payload: bytes | int) -> bytes:
    if wire == 0:
        return _varint((no << 3) | 0) + _varint(int(payload))
    data = bytes(payload)  # type: ignore[arg-type]
    return _varint((no << 3) | 2) + _varint(len(data)) + data


def _zz(n: int) -> int:
    return (n << 1) ^ (n >> 31)


def _line_geom(coords: list[tuple[int, int]]) -> bytes:
    ints = [(1 & 7) | (1 << 3), _zz(coords[0][0]), _zz(coords[0][1]), (2 & 7) | ((len(coords) - 1) << 3)]
    px, py = coords[0]
    for x, y in coords[1:]:
        ints += [_zz(x - px), _zz(y - py)]
        px, py = x, y
    return b"".join(_varint(i) for i in ints)


def encode_tile(features: list[tuple[int, list[tuple[int, int]]]], layer: str = "coastline") -> bytes:
    codes = sorted({c for c, _ in features})
    values = b"".join(_field(4, 2, _field(6, 0, c)) for c in codes)  # Value.int_value (field 4) ... use uint
    feats = b""
    for code, coords in features:
        tags = _varint(0) + _varint(codes.index(code))
        feats += _field(2, 2, _field(2, 2, tags) + _field(3, 0, 2) + _field(4, 2, _line_geom(coords)))
    layer_msg = _field(15, 0, 2) + _field(1, 2, layer.encode()) + feats + _field(3, 2, b"ftCode") + values + _field(5, 0, 4096)
    return _field(3, 2, layer_msg)


def test_decoder_reads_coastline_layer_and_filters_ft_codes():
    z, tx, ty = 14, 14552, 6451
    pbf = encode_tile([(5101, [(0, 0), (2048, 2048), (4096, 4096)]), (9999, [(0, 4096), (4096, 0)])])
    lines = ct.decode_coastline_features(pbf, tx, ty, z, ct.COAST_FT_CODES)
    assert len(lines) == 1 and len(lines[0]) == 3
    nw = world_pixel_to_latlon(tx * 256.0, ty * 256.0, z)
    se = world_pixel_to_latlon((tx + 1) * 256.0, (ty + 1) * 256.0, z)
    assert lines[0][0] == pytest.approx(nw) and lines[0][-1] == pytest.approx(se)
    assert ct.decode_coastline_features(encode_tile([(5101, [(0, 0), (10, 10)])], layer="river"), tx, ty, z) == []


def test_corridor_tiles_follow_the_stretch_not_the_bbox():
    wps = [(35.0, 139.0), (35.4, 139.4)]  # diagonal: a bbox would need the full square
    tiles = ct.corridor_tiles(wps, 14, buffer_deg=0.01)
    x0, y1 = latlon_to_tile(35.0, 139.0, 14)
    x1, y0 = latlon_to_tile(35.4, 139.4, 14)
    full = (abs(x1 - x0) + 1) * (abs(y1 - y0) + 1)
    assert len(tiles) < full * 0.2


# ------------------------------------------------------------------------------------------
# tracing
# ------------------------------------------------------------------------------------------


def _wiggle(lat0: float, lon0: float, lon1: float, n: int, lat_off: float = 0.0) -> list[tuple[float, float]]:
    return [(lat0 + lat_off + 0.002 * math.sin(i / 3.0), lon0 + (lon1 - lon0) * i / (n - 1)) for i in range(n)]


def test_trace_keeps_full_detail_joins_tile_overlaps_and_splits_wide_gaps():
    coast = _wiggle(35.0, 139.000, 139.100, 201)  # ~50 m vertex spacing, detailed shoreline
    tile_a = coast[:90]
    tile_b = coast[85:140]  # overlaps tile A by 5 vertices (MVT buffer) → seam
    river_mouth_gap = coast[148:]  # 8 vertices (~400 m) missing: a river mouth
    decoy = _wiggle(35.0, 139.000, 139.100, 50, lat_off=0.05)  # another shore 5 km away
    parts = ct.trace_coastline_parts([tile_a, tile_b, river_mouth_gap, decoy], [coast[0], coast[-1]])
    assert len(parts) == 2  # the river mouth is routed through but not drawn as a straight line
    drawn = [p for part in parts for p in part]
    assert len(drawn) >= 190  # no simplification of the survey vertices
    assert all(abs(lat - 35.0) < 0.003 for lat, _ in drawn)  # never jumps to the decoy shore
    single = ct.trace_coastline([tile_a, tile_b, river_mouth_gap], [coast[0], coast[-1]])
    assert single[0] == coast[0] and single[-1] == coast[-1]


def test_trace_returns_empty_when_waypoints_are_far_from_any_coast():
    coast = _wiggle(35.0, 139.0, 139.1, 50)
    assert ct.trace_coastline([coast], [(35.2, 139.0), (35.2, 139.1)]) == []


def test_corridor_clip_drops_everything_outside_the_stretch():
    near = _wiggle(35.0, 139.0, 139.1, 60)
    far = _wiggle(35.0, 139.3, 139.4, 60)  # same latitude, beyond the described stretch
    pieces = ct.corridor_clip([near, far], [(35.0, 139.0), (35.0, 139.1)], radius_deg=0.01)
    assert pieces and all(139.0 - 0.011 <= lon <= 139.111 for p in pieces for _, lon in p)


def test_natural_earth_fallback_never_returns_a_whole_island_ring():
    from src.assets.japan_geo import load_japan_coastlines
    from src.assets.vector_fetcher import _coastline_from_archipelago

    if not load_japan_coastlines():
        pytest.skip("bundled Natural Earth coastlines missing")
    ring_sizes = {len(r) for r in load_japan_coastlines()}
    out = _coastline_from_archipelago([(35.545, 134.215), (35.543, 134.235), (35.540, 134.255)])  # Tottori dune
    assert not out or len(out[0]) not in ring_sizes


def test_route_geometry_prefers_gsi_coastline_and_never_falls_back_to_straight_waypoints(monkeypatch):
    from src.assets import vector_fetcher as vf

    route = {"kind": "coastline", "label": "x", "waypoints": [{"lat": 35.0, "lon": 139.0}, {"lat": 35.0, "lon": 139.1}]}
    traced = _wiggle(35.0, 139.0, 139.1, 80)
    monkeypatch.setattr(ct, "resolve_gsi_coastline", lambda *a, **k: ([traced], "traced"))
    polys, src = vf.resolve_route_geometry(route, (34.9, 138.9, 35.1, 139.2), 13, enable_network=False)
    assert src == "gsi_coastline" and polys == [traced]
    monkeypatch.setattr(ct, "resolve_gsi_coastline", lambda *a, **k: ([], ""))
    monkeypatch.setattr(vf, "_coastline_from_archipelago", lambda wps: [])
    polys, src = vf.resolve_route_geometry(route, (34.9, 138.9, 35.1, 139.2), 13, enable_network=False)
    assert src == "waypoints_fallback"  # geo_processor omits such a line instead of drawing it


def test_despike_removes_hairs_but_keeps_real_shape():
    pts = [{"x": float(x), "y": 0.0} for x in range(0, 40, 4)]
    hair = pts[:5] + [{"x": 17.0, "y": 6.0}] + pts[5:]  # out-and-back 6 px spike
    cleaned = ct.despike_pixels(hair, max_spike_px=8.0)
    assert all(p["y"] == 0.0 for p in cleaned)
    bay = pts[:5] + [{"x": 16.0, "y": 20.0}, {"x": 24.0, "y": 20.0}] + pts[6:]  # a real 20 px bay
    assert len(ct.despike_pixels(bay, max_spike_px=8.0)) == len(bay)


# ------------------------------------------------------------------------------------------
# verification against a backdrop
# ------------------------------------------------------------------------------------------


def _backdrop(tmp_path: Path, shore_y: int = 540) -> Path:
    img = Image.new("RGB", (1920, 1080), (190, 210, 255))  # sea
    ImageDraw.Draw(img).rectangle((0, shore_y, 1920, 1080), fill=(236, 226, 200))  # land
    path = tmp_path / "bd.png"
    img.save(path)
    return path


def test_alignment_report_detects_registration_and_shift(tmp_path):
    bd = _backdrop(tmp_path, 540)
    on = [[{"x": float(x), "y": 540.0} for x in range(200, 1700, 50)]]
    good = alignment_report(bd, on)
    assert good["median_offset_px"] == 0 and good["aligned_ratio"] == 1.0 and good["mean_shift_px"] == 0
    shifted = [[{"x": p["x"], "y": 546.0} for p in on[0]]]
    bad = verify_coastline(shifted, [], backdrop=bd)
    assert bad["alignment"]["mean_shift_px"] == pytest.approx(6.0)
    assert not bad["ok"] and any("shifted" in w for w in bad["warnings"])
    assert verify_coastline(on, [], backdrop=bd)["ok"]


def test_scope_report_flags_lines_beyond_the_described_stretch():
    wps = [(800.0, 540.0), (1100.0, 540.0)]
    tight = [[{"x": float(x), "y": 540.0} for x in range(800, 1101, 10)]]
    assert scope_report(tight, wps)["overreach_ratio"] == 0.0
    sprawl = [[{"x": float(x), "y": 540.0} for x in range(0, 1920, 10)]]
    rep = verify_coastline(sprawl, wps)
    assert rep["scope"]["overreach_ratio"] > 0.4 and any("beyond the described stretch" in w for w in rep["warnings"])


def test_projection_is_pixel_exact_against_tile_grid():
    """Canvas projection == tile pixel grid: a tile corner lands on an integer canvas pixel."""
    from src.assets.japan_geo import project_to_canvas

    lat, lon, z = 35.6, 139.78, 13
    cx, cy = latlon_to_world_pixel(lat, lon, z)
    corner = world_pixel_to_latlon(math.floor(cx / 256) * 256.0, math.floor(cy / 256) * 256.0, z)
    x, y = project_to_canvas(corner[0], corner[1], lat, lon, z)
    assert x == pytest.approx(960 - (cx - math.floor(cx / 256) * 256), abs=0.02)
    assert y == pytest.approx(540 - (cy - math.floor(cy / 256) * 256), abs=0.02)


def test_script_prompt_documents_coastline_usage():
    text = (Path(__file__).resolve().parents[1] / "prompts/script.md").read_text(encoding="utf-8")
    assert "対象海岸の指定" in text and "3〜8点" in text and "show_coastline_highlight: true" in text
