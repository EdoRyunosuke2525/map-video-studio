"""Shared GSI tile caching, mosaic assembly, and coverage validation."""

from __future__ import annotations

import math
from io import BytesIO
from pathlib import Path
from typing import Any

import requests
from PIL import Image

from src.assets.japan_geo import latlon_to_tile, latlon_to_world_pixel

DEFAULT_GSI_LAYERS: dict[str, dict[str, Any]] = {
    "relief": {"ext": "png", "min_zoom": 5, "max_zoom": 15, "label": "色別標高図"},
    "std": {"ext": "png", "min_zoom": 5, "max_zoom": 16, "label": "標準地図"},
    "pale": {"ext": "png", "min_zoom": 5, "max_zoom": 16, "label": "淡色地図"},
    "blank": {"ext": "png", "min_zoom": 5, "max_zoom": 14, "label": "白地図"},
    "hillshademap": {"ext": "png", "min_zoom": 5, "max_zoom": 16, "label": "陰影起伏図"},
    "seamlessphoto": {"ext": "jpg", "min_zoom": 8, "max_zoom": 17, "label": "全国最新写真（シームレス）"},
    "ort_old10": {"ext": "png", "min_zoom": 10, "max_zoom": 17, "label": "空中写真（1961〜1969年）"},
    "gazo1": {"ext": "jpg", "min_zoom": 10, "max_zoom": 17, "label": "国土画像情報（1974〜1978年）"},
    "dem_png": {"ext": "png", "min_zoom": 5, "max_zoom": 14, "label": "標高タイル（DEM）"},
}


def get_layer_spec(gsi_config: dict[str, Any], layer: str) -> dict[str, Any]:
    layers = gsi_config.get("layers", {})
    spec = dict(DEFAULT_GSI_LAYERS.get(layer, {"ext": "png", "min_zoom": 5, "max_zoom": 15, "label": layer}))
    if isinstance(layers, dict) and layer in layers and isinstance(layers[layer], dict):
        spec.update(layers[layer])
    return spec


def clamp_zoom_for_layer(zoom: int, layer_spec: dict[str, Any]) -> int:
    min_z = int(layer_spec.get("min_zoom", 5))
    max_z = int(layer_spec.get("max_zoom", 15))
    return min(max(int(zoom), min_z), max_z)


def fetch_gsi_tile_cached(
    layer: str,
    zoom: int,
    tx: int,
    ty: int,
    ext: str,
    tile_url_template: str,
    tile_cache_dir: Path | None = None,
    timeout_sec: int = 15,
) -> Image.Image | None:
    """Fetch one GSI tile with optional local disk cache."""
    cache_path: Path | None = None
    if tile_cache_dir is not None:
        cache_path = tile_cache_dir / layer / str(zoom) / str(tx) / f"{ty}.{ext}"
        if cache_path.exists() and cache_path.stat().st_size > 0:
            try:
                with Image.open(cache_path) as cached:
                    return cached.convert("RGBA")
            except Exception:  # noqa: BLE001
                pass

    # Support legacy templates without {ext}
    if "{ext}" in tile_url_template:
        url = tile_url_template.format(layer=layer, z=zoom, x=tx, y=ty, ext=ext)
    else:
        url = tile_url_template.format(layer=layer, z=zoom, x=tx, y=ty)
        if ext != "png" and url.endswith(".png"):
            url = url[:-4] + f".{ext}"

    headers = {"User-Agent": "MapVideoStudio/1.0"}
    try:
        resp = requests.get(url, headers=headers, timeout=timeout_sec)
        if resp.status_code != 200 or not resp.content:
            return None
        img = Image.open(BytesIO(resp.content)).convert("RGBA")
        if cache_path is not None:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            cache_path.write_bytes(resp.content)
        return img
    except Exception:  # noqa: BLE001
        return None


def fetch_gsi_tile_mosaic(
    center_lat: float,
    center_lon: float,
    zoom: int,
    layer: str,
    tile_url_template: str,
    output_path: Path,
    width: int = 1920,
    height: int = 1080,
    timeout_sec: int = 15,
    ext: str = "png",
    tile_cache_dir: Path | None = None,
    min_coverage_ratio: float = 0.05,
) -> tuple[bool, float]:
    """Fetch a tile mosaic around (center_lat, center_lon), check pixel coverage, and save PNG."""
    try:
        cx, cy = latlon_to_world_pixel(center_lat, center_lon, zoom)
        center_tx, center_ty = latlon_to_tile(center_lat, center_lon, zoom)
        min_tx = int(math.floor((cx - width / 2.0) / 256.0))
        max_tx = int(math.floor((cx + width / 2.0) / 256.0))
        min_ty = int(math.floor((cy - height / 2.0) / 256.0))
        max_ty = int(math.floor((cy + height / 2.0) / 256.0))

        # Guard excessive tile downloads on extreme dimensions
        if (max_tx - min_tx + 1) * (max_ty - min_ty + 1) > 144:
            half_x = min(5, max(3, width // 512))
            half_y = min(5, max(2, height // 512))
            min_tx, max_tx = center_tx - half_x, center_tx + half_x
            min_ty, max_ty = center_ty - half_y, center_ty + half_y

        mosaic_w = (max_tx - min_tx + 1) * 256
        mosaic_h = (max_ty - min_ty + 1) * 256
        transparent_canvas = Image.new("RGBA", (mosaic_w, mosaic_h), (0, 0, 0, 0))

        n_tiles = 2**zoom
        tiles_total = max(1, (max_tx - min_tx + 1) * (max_ty - min_ty + 1))
        tiles_ok = 0

        for ty in range(min_ty, max_ty + 1):
            if ty < 0 or ty >= n_tiles:
                continue
            for tx in range(min_tx, max_tx + 1):
                wrapped_tx = tx % n_tiles
                tile_img = fetch_gsi_tile_cached(
                    layer=layer,
                    zoom=zoom,
                    tx=wrapped_tx,
                    ty=ty,
                    ext=ext,
                    tile_url_template=tile_url_template,
                    tile_cache_dir=tile_cache_dir,
                    timeout_sec=timeout_sec,
                )
                if tile_img is not None:
                    transparent_canvas.paste(
                        tile_img, ((tx - min_tx) * 256, (ty - min_ty) * 256)
                    )
                    tiles_ok += 1

        if tiles_ok == 0:
            return False, 0.0

        origin_x = min_tx * 256.0
        origin_y = min_ty * 256.0
        left = int(round((cx - width / 2.0) - origin_x))
        top = int(round((cy - height / 2.0) - origin_y))
        cropped_alpha = transparent_canvas.crop((left, top, left + width, top + height))

        # Measure opaque coverage (important for sparse historical layers like ort_old10)
        alpha_band = cropped_alpha.getchannel("A")
        sample = alpha_band.resize((96, 54))
        opaque = sum(1 for px in sample.getdata() if px > 16)
        coverage = opaque / float(96 * 54)
        if coverage < min_coverage_ratio:
            return False, coverage

        backdrop = Image.new("RGBA", (width, height), (18, 42, 82, 255))
        composited = Image.alpha_composite(backdrop, cropped_alpha)
        output_path.parent.mkdir(parents=True, exist_ok=True)
        composited.save(output_path, format="PNG")
        return True, round(coverage, 3)
    except Exception:  # noqa: BLE001
        return False, 0.0
