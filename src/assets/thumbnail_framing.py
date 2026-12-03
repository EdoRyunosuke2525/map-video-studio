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


@dataclass
class InsetPlan:
    """Main framing + an optional inset window for a remote subject cluster (e.g. Okinawa)."""

    main: Framing
    main_safe: SafeBox
    main_indices: list[int]
    inset_indices: list[int] = field(default_factory=list)
    inset_box: tuple[float, float, float, float] | None = None  # x, y, w, h on the 1920x1080 canvas
    inset_framing: Framing | None = None
    notes: list[str] = field(default_factory=list)


def _cluster(points: list[tuple[float, float]], link_deg: float) -> list[list[int]]:
    """Single-linkage clusters (degree distance) of subject points."""
    groups: list[list[int]] = []
    seen: set[int] = set()
    for i in range(len(points)):
        if i in seen:
            continue
        stack, group = [i], []
        seen.add(i)
        while stack:
            k = stack.pop()
            group.append(k)
            for j in range(len(points)):
                if j not in seen and math.hypot(points[j][0] - points[k][0], points[j][1] - points[k][1]) <= link_deg:
                    seen.add(j)
                    stack.append(j)
        groups.append(sorted(group))
    return groups


def plan_inset_framing(
    points: list[tuple[float, float]],
    *,
    safe: SafeBox,
    min_zoom: int = 5,
    max_zoom: int = 10,
    single_point_zoom: int = 9,
    link_deg: float = 3.2,
    min_zoom_gain: int = 2,
    inset_size: tuple[float, float] = (560.0, 380.0),
    inset_margin: float = 36.0,
    credit_reserve: float = 64.0,
) -> InsetPlan:
    """Frame the main cluster at a readable zoom and move remote subjects into an inset.

    Okinawa + Kanto in one Web Mercator frame forces zoom 5 and leaves ~70 % empty ocean with a
    tiny main island under the headline. When dropping the remote cluster(s) gains at least
    ``min_zoom_gain`` zoom levels, the main cluster is framed alone (inside the safe area minus
    the inset) and the remote subjects go into a bordered inset window (bottom-right).
    """
    full = fit_viewport(points, safe=safe, min_zoom=min_zoom, max_zoom=max_zoom, single_point_zoom=single_point_zoom)
    groups = _cluster(points, link_deg)
    if len(groups) < 2:
        return InsetPlan(main=full, main_safe=safe, main_indices=list(range(len(points))))
    groups.sort(key=lambda g: (len(g), max(points[i][0] for i in g)), reverse=True)
    main_idx = groups[0]
    remote_idx = [i for g in groups[1:] for i in g]
    iw, ih = inset_size
    box = (CANVAS_W - inset_margin - iw, CANVAS_H - credit_reserve - ih, iw, ih)
    main_safe = SafeBox(x0=safe.x0, y0=safe.y0, x1=min(safe.x1, box[0] - 40.0), y1=safe.y1)
    main = fit_viewport([points[i] for i in main_idx], safe=main_safe, min_zoom=min_zoom, max_zoom=max_zoom, single_point_zoom=single_point_zoom)
    if main.zoom - full.zoom < min_zoom_gain:
        return InsetPlan(main=full, main_safe=safe, main_indices=list(range(len(points))), notes=["remote cluster close enough; no inset"])
    inset_safe = SafeBox(x0=0.0, y0=0.0, x1=iw, y1=ih)
    inset_pts = [points[i] for i in remote_idx]
    # fit inside the inset with its own padding (inset coordinates centred on the inset box)
    inset = _fit_box(inset_pts, iw, ih, min_zoom=min_zoom + 1, max_zoom=9, single_point_zoom=9)
    return InsetPlan(
        main=main,
        main_safe=main_safe,
        main_indices=main_idx,
        inset_indices=remote_idx,
        inset_box=box,
        inset_framing=inset,
        notes=[f"remote subjects {remote_idx} moved to an inset (main zoom {main.zoom} vs {full.zoom} for all)"],
    )


def _fit_box(points: list[tuple[float, float]], w: float, h: float, *, min_zoom: int, max_zoom: int, single_point_zoom: int, pad: float = 70.0) -> Framing:
    lats = [p[0] for p in points]
    lons = [p[1] for p in points]
    if max(lats) - min(lats) < 1e-6 and max(lons) - min(lons) < 1e-6:
        z = single_point_zoom
    else:
        z = min_zoom
        for cand in range(max_zoom, min_zoom - 1, -1):
            x1, y1 = latlon_to_world_pixel(max(lats), min(lons), cand)
            x2, y2 = latlon_to_world_pixel(min(lats), max(lons), cand)
            if (x2 - x1) <= w - 2 * pad and (y2 - y1) <= h - 2 * pad:
                z = cand
                break
    bx1, by1 = latlon_to_world_pixel(max(lats), min(lons), z)
    bx2, by2 = latlon_to_world_pixel(min(lats), max(lons), z)
    lat, lon = _world_to_latlon((bx1 + bx2) / 2.0, (by1 + by2) / 2.0, z)
    return Framing(lat=lat, lon=lon, zoom=int(z), subject_count=len(points), fits=True)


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

    inset = props.get("insetMap") or None

    def _in_inset(item: dict[str, Any]) -> bool:
        if not inset:
            return False
        x, y = float(item.get("x", -1)), float(item.get("y", -1))
        return inset["x"] <= x <= inset["x"] + inset["w"] and inset["y"] <= y <= inset["y"] + inset["h"]

    for item in props.get("projectedCompareItems") or []:
        if item.get("in_inset"):
            if not _in_inset(item):
                issues.append(f"compare item '{item.get('label')}' is outside its inset")
        elif not safe.contains(float(item.get("x", -1)), float(item.get("y", -1)), margin=60):
            issues.append(f"compare item '{item.get('label')}' is outside the map safe area")
    for pin in props.get("projectedPins") or []:
        if pin.get("in_inset"):
            if not _in_inset(pin):
                issues.append(f"pin '{pin.get('name')}' is outside its inset")
        elif not safe.contains(float(pin.get("x", -1)), float(pin.get("y", -1)), margin=40):
            issues.append(f"pin '{pin.get('name')}' is outside the map safe area")
        elif _in_inset(pin):
            issues.append(f"pin '{pin.get('name')}' is hidden under the inset")
    for nb in props.get("projectedNeighborCities") or []:
        if not (0 <= float(nb.get("x", -1)) <= CANVAS_W and 0 <= float(nb.get("y", -1)) <= CANVAS_H):
            issues.append(f"neighbor label '{nb.get('name')}' is outside the frame")
    return issues


# ---- Split-screen compare (two distant subjects) -----------------------------------------------
# Two cities 360 km apart (Osaka vs Yokohama) on one map become two tiny pins in 400 km of
# mountains. Above `thumbnail.split_compare.min_distance_km` the compare thumbnail is drawn as two
# panels instead: each panel is its own seamless backdrop framed on one city at city zoom, joined
# by a slanted divider + VS badge. Keep these numbers in sync with ThumbnailSplitCompare.tsx.
SPLIT_PANEL_W = 1000
SPLIT_PANEL_H = 1080
SPLIT_PANEL_X = (0, 920)  # left / right panel offsets on the 1920x1080 canvas
SPLIT_DIVIDER = ((1000.0, 0.0), (920.0, 1080.0))  # slanted seam on the canvas (top, bottom)
# Panel-local box that the subject's outline is fitted into (below the headline, above the tag).
SPLIT_SUBJECT_BOX = ((70.0, 470.0, 830.0, 840.0), (170.0, 470.0, 930.0, 840.0))


def haversine_km(a: tuple[float, float], b: tuple[float, float]) -> float:
    r = 6371.0
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp = p2 - p1
    dl = math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(h)))


def should_split_compare(points: list[tuple[float, float]], *, min_distance_km: float = 200.0) -> bool:
    """True when the first two compare subjects are too far apart to share one legible map."""
    if len(points) < 2 or min_distance_km <= 0:
        return False
    return haversine_km(points[0], points[1]) >= float(min_distance_km)


@dataclass
class SplitFraming:
    """Panel framing at a fractional zoom: tiles at integer `zoom`, image `scale` (≤ 1) downsized.

    The backdrop is rendered at (panel_w / scale, panel_h / scale) px and shown at panel size, so
    the city outline can fill its box instead of jumping between 50 % and 100 % at integer zooms.
    """

    lat: float
    lon: float
    zoom: int
    scale: float
    image_w: int
    image_h: int
    fits: bool
    notes: list[str] = field(default_factory=list)

    def project(self, lat: float, lon: float) -> tuple[float, float]:
        """(lat, lon) → panel display px."""
        wx, wy = latlon_to_world_pixel(lat, lon, self.zoom)
        cx, cy = latlon_to_world_pixel(self.lat, self.lon, self.zoom)
        return ((wx - cx) + self.image_w / 2.0) * self.scale, ((wy - cy) + self.image_h / 2.0) * self.scale


def fit_split_panel(
    points: list[tuple[float, float]],
    box: tuple[float, float, float, float],
    *,
    panel_w: int = SPLIT_PANEL_W,
    panel_h: int = SPLIT_PANEL_H,
    min_zoom: float = 7.0,
    max_zoom: float = 13.0,
    single_point_zoom: float = 11.0,
    pad_px: float = 24.0,
    zoom: float | None = None,
) -> SplitFraming:
    """Fractional-zoom framing that makes the outline bbox `points` fill `box` (panel px).

    Pass `zoom` (e.g. the smaller of both panels' fits) so the two cities share one scale and
    their real size difference stays visible (Yokohama 438 km² vs Osaka 225 km²).
    """
    pts = [(float(a), float(b)) for a, b in points]
    if not pts:
        raise ValueError("fit_split_panel requires at least one subject point")
    bx0, by0, bx1, by1 = box
    min_lat, max_lat = min(p[0] for p in pts), max(p[0] for p in pts)
    min_lon, max_lon = min(p[1] for p in pts), max(p[1] for p in pts)
    notes: list[str] = []
    fits = True
    x1, y1 = latlon_to_world_pixel(max_lat, min_lon, 0)
    x2, y2 = latlon_to_world_pixel(min_lat, max_lon, 0)
    w0, h0 = x2 - x1, y2 - y1
    if zoom is not None:
        zf = float(zoom)
    elif w0 <= 1e-9 and h0 <= 1e-9:
        zf = float(single_point_zoom)
    else:
        avail_w = (bx1 - bx0) - 2 * pad_px
        avail_h = (by1 - by0) - 2 * pad_px
        ratio = min(avail_w / w0 if w0 > 1e-9 else float("inf"), avail_h / h0 if h0 > 1e-9 else float("inf"))
        zf = math.log2(ratio)
    if zf < min_zoom:
        fits = False
        notes.append(f"panel subject wider than its box even at zoom {min_zoom:g}")
    zf = max(float(min_zoom), min(float(max_zoom), zf))
    zi = int(math.ceil(zf - 1e-9))
    k = 2.0 ** (zf - zi)  # (0.5, 1]
    img_w, img_h = int(round(panel_w / k)), int(round(panel_h / k))
    k = panel_w / img_w
    bcx, bcy = (bx0 + bx1) / 2.0, (by0 + by1) / 2.0
    wx1, wy1 = latlon_to_world_pixel(max_lat, min_lon, zi)
    wx2, wy2 = latlon_to_world_pixel(min_lat, max_lon, zi)
    cx = (wx1 + wx2) / 2.0 - (bcx / k - img_w / 2.0)
    cy = (wy1 + wy2) / 2.0 - (bcy / k - img_h / 2.0)
    lat, lon = _world_to_latlon(cx, cy, zi)
    return SplitFraming(lat=lat, lon=lon, zoom=zi, scale=k, image_w=img_w, image_h=img_h, fits=fits, notes=notes)


def split_panel_zoom(points: list[tuple[float, float]], box: tuple[float, float, float, float], **kw: Any) -> float:
    """Fractional zoom at which `points` would fill `box` (see fit_split_panel)."""
    fr = fit_split_panel(points, box, **kw)
    return fr.zoom + math.log2(fr.scale)
