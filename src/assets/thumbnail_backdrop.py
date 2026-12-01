"""Seamless thumbnail map backdrops + pixel QA (no tile-gap bands, ever).

Root cause of the dark bands on wide 〇選 thumbnails: at low zooms the GSI 色別標高図
(``relief``) tiles exist only around Japan; ``fetch_gsi_tile_mosaic`` painted every missing tile
with a flat dark background, so the sea stopped along a straight tile edge.

``build_seamless_backdrop`` composes, at the exact thumbnail viewport:

1. a continuous cobalt sea gradient (never ends, never tiles);
2. a Japan land mask rasterised from the bundled Natural Earth prefecture polygons;
3. relief tile pixels — everywhere they exist at close zooms (feathered into the base where a
   tile is missing), or ONLY on land at wide zooms / whenever coverage is incomplete, so the
   sea colour is the same continuous gradient across the whole frame.

``detect_backdrop_defects`` is the automated pixel check used by the thumbnail stage and tests:
flat single-colour bands at the frame edges and long straight colour discontinuities (tile seams).
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from PIL import Image, ImageChops, ImageDraw, ImageFilter

from src.assets.gsi_tiles import _assemble_mosaic_rgba
from src.assets.japan_geo import load_japan_prefectures, project_to_canvas

SEA_TOP = (28, 108, 214)
SEA_BOTTOM = (14, 74, 168)
LAND_FALLBACK = (236, 231, 204)
WIDE_ZOOM_MAX = 7  # at z<=7 the relief bathymetry is visual noise; show a clean sea


def sea_gradient(width: int, height: int) -> Image.Image:
    """Vertical cobalt gradient with a soft central glow (continuous, no grid)."""
    base = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(base)
    for y in range(height):
        t = y / max(1, height - 1)
        col = tuple(int(SEA_TOP[i] + (SEA_BOTTOM[i] - SEA_TOP[i]) * t) for i in range(3))
        draw.line([(0, y), (width, y)], fill=col)
    glow = Image.new("L", (width, height), 0)
    ImageDraw.Draw(glow).ellipse((width * 0.15, height * 0.2, width * 0.85, height * 1.1), fill=70)
    glow = glow.filter(ImageFilter.GaussianBlur(radius=max(width, height) // 8))
    light = Image.new("RGB", (width, height), (70, 150, 236))
    return Image.composite(light, base, glow)


def japan_land_mask(view_lat: float, view_lon: float, zoom: float, width: int, height: int) -> Image.Image:
    """L-mode mask (255 = land) of the Natural Earth prefecture polygons at this viewport."""
    mask = Image.new("L", (width, height), 0)
    draw = ImageDraw.Draw(mask)
    for pref in load_japan_prefectures():
        for ring in pref.get("polygons") or []:
            pts = [project_to_canvas(float(p[0]), float(p[1]), view_lat, view_lon, zoom, width, height) for p in ring]
            if len(pts) >= 3 and any(-400 <= x <= width + 400 and -400 <= y <= height + 400 for x, y in pts):
                draw.polygon(pts, fill=255)
    return mask


def build_seamless_backdrop(
    *,
    view_lat: float,
    view_lon: float,
    zoom: int,
    output_path: Path,
    width: int = 1920,
    height: int = 1080,
    layer: str = "relief",
    tile_url_template: str = "https://cyberjapandata.gsi.go.jp/xyz/{layer}/{z}/{x}/{y}.{ext}",
    tile_cache_dir: Path | None = None,
    timeout_sec: int = 15,
    ext: str = "png",
    enable_network: bool = True,
) -> dict[str, Any]:
    """Write a gap-free backdrop PNG; returns {"ok", "mode", "coverage"}."""
    base = sea_gradient(width, height).convert("RGBA")
    land = japan_land_mask(view_lat, view_lon, zoom, width, height)
    tiles = None
    coverage = 0.0
    if enable_network:
        tiles, coverage = _assemble_mosaic_rgba(
            center_lat=view_lat,
            center_lon=view_lon,
            zoom=zoom,
            layer=layer,
            tile_url_template=tile_url_template,
            width=width,
            height=height,
            timeout_sec=timeout_sec,
            ext=ext,
            tile_cache_dir=tile_cache_dir,
            min_coverage_ratio=0.0,
        )
    land_soft = land.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.GaussianBlur(1.2))
    if tiles is None:
        # Offline: flat warm land on the sea gradient, with a thin coast outline.
        land_rgba = Image.new("RGBA", (width, height), LAND_FALLBACK + (255,))
        out = Image.composite(land_rgba, base, land_soft)
        edge = ImageChops.subtract(land.filter(ImageFilter.MaxFilter(5)), land)
        out = Image.composite(Image.new("RGBA", (width, height), (52, 108, 160, 255)), out, edge)
        mode = "offline_land_mask"
    else:
        alpha = tiles.getchannel("A")
        full = coverage >= 0.995 and alpha.getextrema()[0] > 0
        if zoom <= WIDE_ZOOM_MAX or not full:
            # Relief only on land: the sea is the continuous gradient → no straight tile edges.
            mask = ImageChops.multiply(land_soft, alpha)
            out = Image.composite(tiles, base, mask)
            # land the relief did not cover (missing tiles) still reads as land
            gap = ImageChops.subtract(land_soft, alpha)
            out = Image.composite(Image.new("RGBA", (width, height), LAND_FALLBACK + (255,)), out, gap)
            mode = "relief_on_land"
        else:
            out = Image.composite(tiles, base, alpha.filter(ImageFilter.GaussianBlur(6)))
            mode = "relief_full"
    output_path.parent.mkdir(parents=True, exist_ok=True)
    out.convert("RGB").save(output_path, format="PNG")
    return {"ok": True, "mode": mode, "coverage": round(coverage, 3)}


# ---------------------------------------------------------------------------------------------
# pixel QA
# ---------------------------------------------------------------------------------------------


def detect_backdrop_defects(image: Image.Image | Path | str, *, band_min_frac: float = 0.03) -> dict[str, Any]:
    """Flat edge bands and straight full-height/width colour seams in a rendered frame/backdrop.

    * edge band: a run of ≥ ``band_min_frac`` of the width (or height) at a frame edge whose
      columns (rows) are a single flat colour from top to bottom (the old missing-tile fill);
    * seam: an x (or y) where the colour jumps sharply between neighbouring columns (rows) along
      ≥ 70 % of the frame — a tile boundary; natural coastlines are never straight that long.
    """
    img = Image.open(image) if not isinstance(image, Image.Image) else image
    small = img.convert("RGB").resize((320, 180))
    px = small.load()
    w, h = small.size

    def col_flat(x: int) -> bool:
        vals = [px[x, y] for y in range(0, h, 3)]
        return max(max(c[i] for c in vals) - min(c[i] for c in vals) for i in range(3)) <= 6

    def row_flat(y: int) -> bool:
        vals = [px[x, y] for x in range(0, w, 3)]
        return max(max(c[i] for c in vals) - min(c[i] for c in vals) for i in range(3)) <= 6

    def run_from(edge_iter, flat) -> int:
        n = 0
        for i in edge_iter:
            if not flat(i):
                break
            n += 1
        return n

    def diff(a, b) -> int:
        return sum(abs(a[i] - b[i]) for i in range(3))

    def hard_col_edge(x: int) -> bool:  # boundary between column x-1 and x
        return 0 < x < w and sum(1 for y in range(h) if diff(px[x - 1, y], px[x, y]) > 45) >= 0.5 * h

    def hard_row_edge(y: int) -> bool:
        return 0 < y < h and sum(1 for x in range(w) if diff(px[x, y - 1], px[x, y]) > 45) >= 0.5 * w

    # A flat run only counts as a tile-gap band when it ends in a hard straight edge
    # (a calm uniform sea fades into the map; a missing-tile fill stops abruptly).
    left = run_from(range(w), col_flat)
    right = run_from(range(w - 1, -1, -1), col_flat)
    top = run_from(range(h), row_flat)
    bottom = run_from(range(h - 1, -1, -1), row_flat)
    bands = {
        "left": left / w if hard_col_edge(left) else 0.0,
        "right": right / w if hard_col_edge(w - right) else 0.0,
        "top": top / h if hard_row_edge(top) else 0.0,
        "bottom": bottom / h if hard_row_edge(h - bottom) else 0.0,
    }

    seams: list[str] = []
    for x in range(2, w - 2):
        jumps = sum(1 for y in range(h) if diff(px[x - 1, y], px[x + 1, y]) > 45 and diff(px[x - 2, y], px[x - 1, y]) < 18)
        if jumps >= 0.7 * h:
            seams.append(f"vertical seam at x≈{x / w:.2f}")
    for y in range(2, h - 2):
        jumps = sum(1 for x in range(w) if diff(px[x, y - 1], px[x, y + 1]) > 45 and diff(px[x, y - 2], px[x, y - 1]) < 18)
        if jumps >= 0.7 * w:
            seams.append(f"horizontal seam at y≈{y / h:.2f}")
    issues = [f"flat {k} band ({v:.0%} of the frame)" for k, v in bands.items() if v >= band_min_frac] + seams
    return {"bands": {k: round(v, 3) for k, v in bands.items()}, "seams": seams, "issues": issues, "ok": not issues}


__all__ = ["build_seamless_backdrop", "detect_backdrop_defects", "japan_land_mask", "sea_gradient"]
