"""Checks that a drawn coastline matches the map and stays on the described stretch.

Two independent checks, both cheap enough to run for every ``map_coastline_glow`` scene in the
assets stage (results go to ``04_assets/coastline_check.json`` and the map verification warnings):

* **scope** — projected line vs. the script's waypoints: how much of the line lies outside the
  canvas, and how far it reaches beyond the waypoints' extent (the "lines along unrelated
  shores" failure). Pure geometry, works offline.
* **alignment** — the line vs. the actual backdrop PNG: at regular samples along the line the
  colour profile perpendicular to it is scanned for the strongest land↔sea transition; the
  distance of that edge from the line is the misregistration. A well-registered coastline has a
  median offset ≤ ~1.5 px and strong side-to-side contrast. Pure PIL (no numpy).
"""

from __future__ import annotations

import math
import statistics
from pathlib import Path
from typing import Any, Sequence

XY = tuple[float, float]

DEFAULT_THRESHOLDS = {
    "max_outside_canvas_ratio": 0.15,
    "max_overreach_ratio": 0.10,
    "overreach_margin_px": 140.0,
    "max_median_offset_px": 2.5,
    "min_aligned_ratio": 0.5,
    "max_mean_shift_px": 1.5,
}


def _pts(points: Sequence[Any]) -> list[XY]:
    out: list[XY] = []
    for p in points:
        if isinstance(p, dict):
            out.append((float(p["x"]), float(p["y"])))
        else:
            out.append((float(p[0]), float(p[1])))
    return out


def resample(points: Sequence[XY], step: float) -> list[tuple[XY, XY]]:
    """(point, unit normal) every `step` px along a polyline."""
    out: list[tuple[XY, XY]] = []
    carry = 0.0
    for a, b in zip(points, points[1:]):
        seg = math.hypot(b[0] - a[0], b[1] - a[1])
        if seg <= 1e-9:
            continue
        ux, uy = (b[0] - a[0]) / seg, (b[1] - a[1]) / seg
        t = carry
        while t < seg:
            out.append(((a[0] + ux * t, a[1] + uy * t), (-uy, ux)))
            t += step
        carry = t - seg
    return out


def scope_report(
    polylines: Sequence[Sequence[Any]],
    waypoints_px: Sequence[Any],
    *,
    width: int = 1920,
    height: int = 1080,
    margin_px: float = DEFAULT_THRESHOLDS["overreach_margin_px"],
) -> dict[str, Any]:
    """Share of line vertices outside the canvas / beyond the waypoints' padded extent."""
    pts = [p for poly in polylines for p in _pts(poly)]
    wps = _pts(waypoints_px)
    if not pts:
        return {"vertices": 0, "outside_canvas_ratio": 0.0, "overreach_ratio": 0.0}
    outside = sum(1 for x, y in pts if not (0 <= x <= width and 0 <= y <= height))
    over = 0
    if wps:
        xs, ys = [p[0] for p in wps], [p[1] for p in wps]
        span = max(max(xs) - min(xs), max(ys) - min(ys))
        pad = max(margin_px, 0.35 * span)
        x0, x1, y0, y1 = min(xs) - pad, max(xs) + pad, min(ys) - pad, max(ys) + pad
        over = sum(1 for x, y in pts if not (x0 <= x <= x1 and y0 <= y <= y1))
    return {
        "vertices": len(pts),
        "outside_canvas_ratio": round(outside / len(pts), 3),
        "overreach_ratio": round(over / len(pts), 3),
    }


def alignment_report(
    image_path: Path | str,
    polylines: Sequence[Sequence[Any]],
    *,
    step_px: float = 8.0,
    search_px: int = 9,
    side_px: int = 5,
) -> dict[str, Any]:
    """Distance (px) from the line to the strongest colour edge across it, on the real backdrop."""
    from PIL import Image

    with Image.open(image_path) as im:
        img = im.convert("RGB")
    w, h = img.size
    px = img.load()

    def color(x: float, y: float) -> tuple[int, int, int] | None:
        # canvas coordinates are continuous: pixel i covers [i, i+1)
        xi, yi = int(math.floor(x)), int(math.floor(y))
        if 0 <= xi < w and 0 <= yi < h:
            return px[xi, yi]
        return None

    win = 3
    shift = [0.0, 0.0]  # mean signed displacement vector: a projection/registration bug shows here
    offsets: list[float] = []
    contrasts: list[float] = []
    for poly in polylines:
        for (cx, cy), (nx, ny) in resample(_pts(poly), step_px):
            span = search_px + win
            profile = [color(cx + nx * (t + 0.5), cy + ny * (t + 0.5)) for t in range(-span, span)]
            if any(c is None for c in profile):
                continue
            # Step edge: the boundary where the mean colour of the `win` px on one side differs most
            # from the other side (land↔sea). Robust to thin bright seawalls/roads next to the shore.
            best_o, best_v = 0, -1.0
            for o in range(-search_px, search_px + 1):
                i = o + span  # boundary between profile[i-1] and profile[i]
                left = profile[i - win:i]
                right = profile[i:i + win]
                v = sum(abs(sum(c[k] for c in left) - sum(c[k] for c in right)) for k in range(3))
                if v > best_v or (v == best_v and abs(o) < abs(best_o)):
                    best_o, best_v = o, v
            offsets.append(abs(best_o))
            shift[0] += best_o * nx
            shift[1] += best_o * ny
            a = color(cx + nx * side_px, cy + ny * side_px)
            b = color(cx - nx * side_px, cy - ny * side_px)
            if a and b:
                contrasts.append(sum(abs(a[k] - b[k]) for k in range(3)) / 3.0)
    if not offsets:
        return {"samples": 0}
    return {
        "samples": len(offsets),
        "median_offset_px": round(statistics.median(offsets), 2),
        "aligned_ratio": round(sum(1 for o in offsets if o <= 2.0) / len(offsets), 3),
        "mean_shift_px": round(math.hypot(shift[0] / len(offsets), shift[1] / len(offsets)), 2),
        "mean_side_contrast": round(statistics.fmean(contrasts), 1) if contrasts else 0.0,
    }


def verify_coastline(
    polylines: Sequence[Sequence[Any]],
    waypoints_px: Sequence[Any],
    *,
    backdrop: Path | str | None = None,
    width: int = 1920,
    height: int = 1080,
    thresholds: dict[str, float] | None = None,
) -> dict[str, Any]:
    """Scope + (when a backdrop image exists) alignment report with pass/fail warnings."""
    th = {**DEFAULT_THRESHOLDS, **(thresholds or {})}
    report: dict[str, Any] = {"scope": scope_report(polylines, waypoints_px, width=width, height=height, margin_px=th["overreach_margin_px"])}
    warnings: list[str] = []
    sc = report["scope"]
    if sc.get("outside_canvas_ratio", 0) > th["max_outside_canvas_ratio"]:
        warnings.append(f"{sc['outside_canvas_ratio']:.0%} of the coastline is off-screen (zoom out or move map_view)")
    if sc.get("overreach_ratio", 0) > th["max_overreach_ratio"]:
        warnings.append(f"{sc['overreach_ratio']:.0%} of the coastline runs beyond the described stretch")
    if backdrop and Path(backdrop).is_file():
        al = alignment_report(backdrop, polylines)
        report["alignment"] = al
        if al.get("samples", 0) >= 10:
            if al["mean_shift_px"] > th["max_mean_shift_px"]:
                warnings.append(f"coastline is shifted {al['mean_shift_px']}px against the backdrop (projection/registration)")
            if al["median_offset_px"] > th["max_median_offset_px"] or al["aligned_ratio"] < th["min_aligned_ratio"]:
                warnings.append(
                    f"coastline does not follow the backdrop's shore (median offset {al['median_offset_px']}px, "
                    f"aligned {al['aligned_ratio']:.0%}); at wide zooms the map tiles are generalised — zoom in (11-14)"
                )
    report["warnings"] = warnings
    report["ok"] = not warnings
    return report


__all__ = ["alignment_report", "resample", "scope_report", "verify_coastline"]
