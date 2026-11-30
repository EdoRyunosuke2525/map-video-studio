"""Subject-driven thumbnail map framing and geometric consistency checks.

The thumbnail map must be framed from what the thumbnail *draws* (red region, compare cities,
pins, arrow target) — never inherited from whichever video scene happened to have a backdrop.
`fit_viewport` computes the Web-Mercator center/zoom that places every subject inside the map
safe area (below the headline band), and `validate_thumbnail_geometry` rejects layouts where the
red region, arrow target or labelled cities fall outside the visible frame.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable

from src.assets.japan_geo import latlon_to_world_pixel

CANVAS_W = 1920
CANVAS_H = 1080
TILE = 256.0


@dataclass(frozen=True)
class SafeBox:
    """Map area that subjects must occupy (1920x1080 projection canvas coordinates)."""

    x0: float = 140.0
    y0: float = 470.0
    x1: float = 1780.0
    y1: float = 990.0

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def height(self) -> float:
        return self.y1 - self.y0

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2.0

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2.0

    def contains(self, x: float, y: float, margin: float = 0.0) -> bool:
        return (self.x0 - margin) <= x <= (self.x1 + margin) and (self.y0 - margin) <= y <= (self.y1 + margin)

    @classmethod
    def from_config(cls, thumb_cfg: dict[str, Any] | None) -> "SafeBox":
        sa = (thumb_cfg or {}).get("safe_area") or {}
        default = cls()
        return cls(
            x0=float(sa.get("x0", default.x0)),
            y0=float(sa.get("y0", default.y0)),
            x1=float(sa.get("x1", default.x1)),
            y1=float(sa.get("y1", default.y1)),
        )


@dataclass
class Framing:
    lat: float
    lon: float
    zoom: int
    subject_count: int
    fits: bool
    notes: list[str] = field(default_factory=list)


def _world_to_latlon(wx: float, wy: float, zoom: float) -> tuple[float, float]:
    scale = TILE * (2**zoom)
    lon = wx / scale * 360.0 - 180.0
    n = math.pi - 2.0 * math.pi * (wy / scale)
    lat = math.degrees(math.atan(math.sinh(n)))
    return lat, lon


def project_point(lat: float, lon: float, view_lat: float, view_lon: float, zoom: float) -> tuple[float, float]:
    """Project lat/lon onto the 1920x1080 canvas centred at (view_lat, view_lon)."""
    wx, wy = latlon_to_world_pixel(lat, lon, zoom)
    cx, cy = latlon_to_world_pixel(view_lat, view_lon, zoom)
    return wx - cx + CANVAS_W / 2.0, wy - cy + CANVAS_H / 2.0


def subject_points_from_rings(rings: Iterable[Iterable[Iterable[float]]]) -> list[tuple[float, float]]:
    """Reduce (lat, lon) polygon rings to their bounding-box corners (enough for framing)."""
    lats: list[float] = []
    lons: list[float] = []
    for ring in rings or []:
        for pt in ring or []:
            try:
                lats.append(float(pt[0]))
                lons.append(float(pt[1]))
            except (TypeError, ValueError, IndexError):
                continue
    if not lats:
        return []
    return [(min(lats), min(lons)), (max(lats), max(lons))]


def fit_viewport(
    points: list[tuple[float, float]],
    *,
    safe: SafeBox | None = None,
    min_zoom: int = 5,
    max_zoom: int = 12,
    single_point_zoom: int = 10,
    pad_px: float = 70.0,
) -> Framing:
    """Return the integer zoom/center placing all `points` inside `safe` (with padding).

    Integer zooms keep GSI tile mosaics pixel-aligned with the projected overlays.
    """
    safe = safe or SafeBox()
    pts = [(float(a), float(b)) for a, b in points if a is not None and b is not None]
    if not pts:
        raise ValueError("fit_viewport requires at least one subject point")

    notes: list[str] = []
    min_lat = min(p[0] for p in pts)
    max_lat = max(p[0] for p in pts)
    min_lon = min(p[1] for p in pts)
    max_lon = max(p[1] for p in pts)
    spread_is_point = abs(max_lat - min_lat) < 1e-6 and abs(max_lon - min_lon) < 1e-6

    chosen: int | None = None
    if spread_is_point:
        chosen = max(min_zoom, min(max_zoom, single_point_zoom))
    else:
        avail_w = max(50.0, safe.width - 2 * pad_px)
        avail_h = max(50.0, safe.height - 2 * pad_px)
        for z in range(max_zoom, min_zoom - 1, -1):
            x1, y1 = latlon_to_world_pixel(max_lat, min_lon, z)
            x2, y2 = latlon_to_world_pixel(min_lat, max_lon, z)
            if (x2 - x1) <= avail_w and (y2 - y1) <= avail_h:
                chosen = z
                break
    fits = chosen is not None
    if chosen is None:
        chosen = min_zoom
        notes.append(f"subjects span wider than the safe area even at zoom {min_zoom}")

    # Center the subject bounding box on the safe-box center (not the canvas center).
    bx1, by1 = latlon_to_world_pixel(max_lat, min_lon, chosen)
    bx2, by2 = latlon_to_world_pixel(min_lat, max_lon, chosen)
    bbox_cx = (bx1 + bx2) / 2.0
    bbox_cy = (by1 + by2) / 2.0
    center_wx = bbox_cx - (safe.cx - CANVAS_W / 2.0)
    center_wy = bbox_cy - (safe.cy - CANVAS_H / 2.0)
    lat, lon = _world_to_latlon(center_wx, center_wy, chosen)
    return Framing(lat=lat, lon=lon, zoom=int(chosen), subject_count=len(pts), fits=fits, notes=notes)


def points_inside(
    points: list[tuple[float, float]],
    view_lat: float,
    view_lon: float,
    zoom: float,
    safe: SafeBox,
    margin: float = 0.0,
) -> bool:
    for lat, lon in points:
        x, y = project_point(lat, lon, view_lat, view_lon, zoom)
        if not safe.contains(x, y, margin=margin):
            return False
    return True


def _poly_bbox(polygons: list[list[list[float]]] | None) -> tuple[float, float, float, float] | None:
    xs: list[float] = []
    ys: list[float] = []
    for ring in polygons or []:
        for pt in ring or []:
            xs.append(float(pt[0]))
            ys.append(float(pt[1]))
    if not xs:
        return None
    return min(xs), min(ys), max(xs), max(ys)


def visible_fraction(bbox: tuple[float, float, float, float], width: float = CANVAS_W, height: float = CANVAS_H) -> float:
    x0, y0, x1, y1 = bbox
    area = max(1e-6, (x1 - x0) * (y1 - y0))
    ix0, iy0 = max(0.0, x0), max(0.0, y0)
    ix1, iy1 = min(width, x1), min(height, y1)
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    return ((ix1 - ix0) * (iy1 - iy0)) / area


def validate_thumbnail_geometry(props: dict[str, Any], safe: SafeBox | None = None) -> list[str]:
    """Return consistency problems between map framing and drawn overlays (empty = OK)."""
    safe = safe or SafeBox()
    issues: list[str] = []
    spec = props.get("spec") or {}
    ill = spec.get("illustration_elements") or {}
    motif = str(ill.get("motif") or "")
    style = str(spec.get("visual_style") or "")

    focus = props.get("targetFocusPoint") or {}
    if focus and not safe.contains(float(focus.get("x", -1)), float(focus.get("y", -1)), margin=40):
        issues.append(
            f"focus point ({focus.get('x'):.0f},{focus.get('y'):.0f}) is outside the map safe area"
            if isinstance(focus.get("x"), (int, float))
            else "focus point is outside the map safe area"
        )

    bbox = _poly_bbox(props.get("targetRegionPolygons"))
    if bbox is not None:
        frac = visible_fraction(bbox)
        if frac < 0.6:
            issues.append(f"red highlight region is only {frac:.0%} inside the frame")
        cx = (bbox[0] + bbox[2]) / 2.0
        cy = (bbox[1] + bbox[3]) / 2.0
        if not (0 <= cx <= CANVAS_W and 0 <= cy <= CANVAS_H):
            issues.append("red highlight region center is outside the frame")
    elif style in {"illustrated_map"} and motif in {"region_highlight", "transit_arrow"} and not props.get("projectedPins"):
        issues.append("illustrated map has no highlight region to point at")

    centroid = props.get("targetRegionCentroid")
    if centroid and not (0 <= float(centroid.get("x", -1)) <= CANVAS_W and 0 <= float(centroid.get("y", -1)) <= CANVAS_H):
        issues.append("arrow/region target centroid is outside the frame")

    for item in props.get("projectedCompareItems") or []:
        if not safe.contains(float(item.get("x", -1)), float(item.get("y", -1)), margin=60):
            issues.append(f"compare item '{item.get('label')}' is outside the map safe area")
    for pin in props.get("projectedPins") or []:
        if not safe.contains(float(pin.get("x", -1)), float(pin.get("y", -1)), margin=40):
            issues.append(f"pin '{pin.get('name')}' is outside the map safe area")
    for nb in props.get("projectedNeighborCities") or []:
        if not (0 <= float(nb.get("x", -1)) <= CANVAS_W and 0 <= float(nb.get("y", -1)) <= CANVAS_H):
            issues.append(f"neighbor label '{nb.get('name')}' is outside the frame")
    return issues
