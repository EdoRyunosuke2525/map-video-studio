"""Distant two-place videos (Osaka vs Yokohama, 360 km): 3D shots and thumbnails must show both.

Regression for 20261203_osaka-yokohama-cities-population: the opening/closing earth_3d scenes
were centred on the midpoint (Aichi) at the z10 detail floor, so neither city was on screen, and
the compare thumbnail drew two tiny pins on a 400 km-wide map.
"""

from __future__ import annotations

import re
from pathlib import Path

from src.assets.earth_renderer import (
    earth_3d_camera_states,
    earth_3d_points_visible,
    fit_earth_3d_view,
    resolve_earth_3d_zoom,
)
from src.assets.geo_processor import earth_3d_subject_points
from src.assets.thumbnail_framing import (
    SPLIT_DIVIDER,
    SPLIT_SUBJECT_BOX,
    fit_split_panel,
    should_split_compare,
    split_panel_zoom,
)
from src.stages.thumbnail_stage import _split_winner_index

REPO = Path(__file__).resolve().parents[1]
GSI = {"layers": {"seamlessphoto": {"ext": "jpg", "min_zoom": 8, "max_zoom": 17}}, "earth_3d_min_zoom": 6}
OSAKA = (34.6937, 135.5023)
YOKOHAMA = (35.4437, 139.638)
MATSUYAMA = (33.8392, 132.7657)
TAKAMATSU = (34.3401, 134.0434)


def _midpoint_view(**kw) -> dict:
    return {"lat": 35.0, "lon": 137.6, "zoom": 6, "pitch": 52, "bearing_start": -20, "bearing_end": 15,
            "camera_motion": "fly_in", **kw}


def test_midpoint_view_at_detail_zoom_misses_both_cities() -> None:
    view = _midpoint_view()
    z = resolve_earth_3d_zoom(6, GSI)
    assert z == 10  # close-ups keep the detail floor
    for city in (OSAKA, YOKOHAMA):
        assert not earth_3d_points_visible([city], center_lat=35.0, center_lon=137.6, zoom=z, view=view)


def test_fit_earth_3d_view_keeps_both_cities_on_screen_for_every_camera_motion() -> None:
    for motion in ("fly_in", "zoom_out", "orbit", "pan", "static", "zoom_in"):
        view = _midpoint_view(camera_motion=motion)
        fit = fit_earth_3d_view([OSAKA, YOKOHAMA], view, GSI)
        assert fit["refit"] and fit["zoom"] <= 9, motion
        assert fit["min_zoom"] == fit["zoom"]
        assert resolve_earth_3d_zoom(fit["zoom"], GSI, min_zoom=fit["min_zoom"]) == fit["zoom"]
        assert earth_3d_points_visible(
            [OSAKA, YOKOHAMA], center_lat=fit["lat"], center_lon=fit["lon"], zoom=fit["zoom"], view=view
        ), motion
        assert 134.5 < fit["lon"] < 140.5 and any("refit" in n for n in fit["notes"])


def test_fit_earth_3d_view_leaves_close_ups_alone() -> None:
    view = {"lat": 33.8392, "lon": 132.7657, "zoom": 12, "pitch": 50, "camera_motion": "fly_in"}
    fit = fit_earth_3d_view([MATSUYAMA], view, GSI)
    assert not fit["refit"] and fit["zoom"] == 12 and (fit["lat"], fit["lon"]) == (33.8392, 132.7657)
    assert fit_earth_3d_view([], view, GSI)["refit"] is False


def test_earth_3d_subject_points_uses_markers_and_region_names() -> None:
    vspec = {
        "markers": [{"name": "大阪市", "lat": OSAKA[0], "lon": OSAKA[1]}],
        "map_overlay": {"highlight_regions": [
            {"name": "大阪府大阪市", "prefecture": "大阪府"},
            {"name": "神奈川県横浜市", "prefecture": "神奈川県"},
        ]},
    }
    pts = earth_3d_subject_points(vspec)
    assert len(pts) == 2  # Osaka deduplicated, Yokohama looked up by name
    assert any(abs(lat - YOKOHAMA[0]) < 0.05 and abs(lon - YOKOHAMA[1]) < 0.05 for lat, lon in pts)


def test_python_camera_path_mirrors_remotion() -> None:
    ts = (REPO / "remotion/src/utils/earthProjection.ts").read_text(encoding="utf-8")
    fly = earth_3d_camera_states({"camera_motion": "fly_in", "pitch": 50}, samples=2)
    assert (fly[0]["scale"], fly[-1]["scale"]) == (1.02, 1.38) and "[1.02, 1.38]" in ts
    assert (fly[0]["pan_y"], fly[-1]["pan_y"]) == (10, 90) and "[10, 90]" in ts
    out = earth_3d_camera_states({"camera_motion": "zoom_out", "pitch": 50}, samples=2)
    assert (out[0]["scale"], out[-1]["scale"]) == (1.36, 1.02) and "[1.36, 1.02]" in ts
    tsx = (REPO / "remotion/src/components/Earth3DView.tsx").read_text(encoding="utf-8")
    assert "{ x: 84, y: 152, w: 1752, h: 686 }" in tsx  # EARTH_3D_VISIBLE_BOX


def test_split_compare_only_for_distant_pairs() -> None:
    assert should_split_compare([OSAKA, YOKOHAMA], min_distance_km=200)
    assert not should_split_compare([MATSUYAMA, TAKAMATSU], min_distance_km=200)  # the hit layout stays
    assert not should_split_compare([OSAKA], min_distance_km=200)
    assert not should_split_compare([OSAKA, YOKOHAMA], min_distance_km=0)


def test_split_panels_share_one_scale_so_real_sizes_stay_comparable() -> None:
    big = [(35.31, 139.47), (35.59, 139.72)]  # Yokohama-sized bbox
    small = [(34.58, 135.40), (34.75, 135.59)]  # Osaka-sized bbox
    zoom = min(split_panel_zoom(big, SPLIT_SUBJECT_BOX[1]), split_panel_zoom(small, SPLIT_SUBJECT_BOX[0]))
    fr_big = fit_split_panel(big, SPLIT_SUBJECT_BOX[1], zoom=zoom)
    fr_small = fit_split_panel(small, SPLIT_SUBJECT_BOX[0], zoom=zoom)
    assert fr_big.zoom == fr_small.zoom and abs(fr_big.scale - fr_small.scale) < 1e-6
    assert 0.5 < fr_big.scale <= 1.0 and fr_big.image_w >= 1000

    def _box(fr, pts):
        xy = [fr.project(*p) for p in pts]
        return min(x for x, _ in xy), min(y for _, y in xy), max(x for x, _ in xy), max(y for _, y in xy)

    bx0, by0, bx1, by1 = _box(fr_big, big)
    x0, y0, x1, y1 = SPLIT_SUBJECT_BOX[1]
    assert x0 <= bx0 and bx1 <= x1 and y0 <= by0 and by1 <= y1
    assert max(bx1 - bx0, by1 - by0) > 0.8 * min(x1 - x0, y1 - y0) - 60  # the bigger city fills its box
    sx0, sy0, sx1, sy1 = _box(fr_small, small)
    assert (sx1 - sx0) * (sy1 - sy0) < (bx1 - bx0) * (by1 - by0)  # and the smaller one looks smaller


def test_split_winner_prefers_highlight_then_bigger_number() -> None:
    assert _split_winner_index([{"tag_text": "275万人"}, {"tag_text": "378万人"}]) == 1
    assert _split_winner_index([{"tag_text": "275万人", "highlight": True}, {"tag_text": "378万人"}]) == 0
    assert _split_winner_index([{"label": "A"}, {"label": "B"}]) == 0


def test_split_geometry_matches_remotion_component() -> None:
    tsx = (REPO / "remotion/src/components/ThumbnailSplitCompare.tsx").read_text(encoding="utf-8")
    (top_x, _), (bottom_x, _) = SPLIT_DIVIDER
    assert re.search(rf"DIVIDER_TOP_X = {int(top_x)};", tsx)
    assert re.search(rf"DIVIDER_BOTTOM_X = {int(bottom_x)};", tsx)
    types = (REPO / "remotion/src/types.ts").read_text(encoding="utf-8")
    assert "splitPanels?: ThumbnailSplitPanel[];" in types
    comp = (REPO / "remotion/src/components/ThumbnailComposition.tsx").read_text(encoding="utf-8")
    assert "SplitCompareBackdrops" in comp and "SplitCompareOverlay" in comp
