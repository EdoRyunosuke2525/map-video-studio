"""Shared GSI & Esri tile caching, mosaic assembly, shaded-relief compositing, and coverage validation."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import math
import threading
from io import BytesIO
from pathlib import Path
from typing import Any

import requests
from PIL import Image, ImageChops, ImageFilter, ImageOps

from src.file_lock import atomic_write_bytes

from src.assets.japan_geo import latlon_to_tile, latlon_to_world_pixel

_TILE_SESSION_LOCAL = threading.local()


def _get_session() -> requests.Session:
    """Thread-local requests.Session for HTTP keep-alive connection reuse across tile fetches."""
    sess = getattr(_TILE_SESSION_LOCAL, "session", None)
    if sess is None:
        sess = requests.Session()
        sess.headers.update({"User-Agent": "MapVideoStudio/1.0"})
        _TILE_SESSION_LOCAL.session = sess
    return sess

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
    "esri_imagery": {
        "ext": "jpg",
        "min_zoom": 2,
        "max_zoom": 17,
        "label": "Esri World Imagery（衛星画像）",
        "url_template": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}",
    },
    "viirs_black_marble": {
        "ext": "png",
        "min_zoom": 2,
        "max_zoom": 8,
        "label": "NASA VIIRS Black Marble（夜間光）",
        "url_template": "https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/VIIRS_Black_Marble/default/2016-01-01/GoogleMapsCompatible_Level8/{z}/{y}/{x}.png",
    },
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
    """Fetch one GSI/Esri XYZ tile with optional local disk cache."""
    cache_path: Path | None = None
    if tile_cache_dir is not None:
        cache_path = tile_cache_dir / layer / str(zoom) / str(tx) / f"{ty}.{ext}"
        if cache_path.exists() and cache_path.stat().st_size > 0:
            try:
                with Image.open(cache_path) as cached:
                    return cached.convert("RGBA")
            except Exception:  # noqa: BLE001
                pass

    if "{ext}" in tile_url_template:
        url = tile_url_template.format(layer=layer, z=zoom, x=tx, y=ty, ext=ext)
    else:
        url = tile_url_template.format(layer=layer, z=zoom, x=tx, y=ty)
        if ext != "png" and url.endswith(".png") and "arcgisonline.com" not in url:
            url = url[:-4] + f".{ext}"

    headers = {"User-Agent": "MapVideoStudio/1.0"}
    try:
        resp = _get_session().get(url, headers=headers, timeout=timeout_sec)
        if resp.status_code != 200 or not resp.content:
            return None
        img = Image.open(BytesIO(resp.content)).convert("RGBA")
        if cache_path is not None:
            atomic_write_bytes(cache_path, resp.content)
        return img
    except Exception:  # noqa: BLE001
        return None


def _assemble_mosaic_rgba(
    *,
    center_lat: float,
    center_lon: float,
    zoom: int,
    layer: str,
    tile_url_template: str,
    width: int = 1920,
    height: int = 1080,
    timeout_sec: int = 15,
    ext: str = "png",
    tile_cache_dir: Path | None = None,
    min_coverage_ratio: float = 0.05,
) -> tuple[Image.Image | None, float]:
    """Fetch and crop a transparent RGBA tile mosaic aligned strictly to (center_lat, center_lon, zoom)."""
    try:
        cx, cy = latlon_to_world_pixel(center_lat, center_lon, zoom)
        center_tx, center_ty = latlon_to_tile(center_lat, center_lon, zoom)
        min_tx = int(math.floor((cx - width / 2.0) / 256.0))
        max_tx = int(math.floor((cx + width / 2.0) / 256.0))
        min_ty = int(math.floor((cy - height / 2.0) / 256.0))
        max_ty = int(math.floor((cy + height / 2.0) / 256.0))

        if (max_tx - min_tx + 1) * (max_ty - min_ty + 1) > 144:
            half_x = min(5, max(3, width // 512))
            half_y = min(5, max(2, height // 512))
            min_tx, max_tx = center_tx - half_x, center_tx + half_x
            min_ty, max_ty = center_ty - half_y, center_ty + half_y

        mosaic_w = (max_tx - min_tx + 1) * 256
        mosaic_h = (max_ty - min_ty + 1) * 256
        transparent_canvas = Image.new("RGBA", (mosaic_w, mosaic_h), (0, 0, 0, 0))

        n_tiles = 2**zoom
        tiles_ok = 0
        coords = [
            (tx, ty, tx % n_tiles)
            for ty in range(min_ty, max_ty + 1)
            if 0 <= ty < n_tiles
            for tx in range(min_tx, max_tx + 1)
        ]

        def _fetch_one(item: tuple[int, int, int]) -> tuple[int, int, Image.Image | None]:
            tx, ty, wrapped_tx = item
            return (
                tx,
                ty,
                fetch_gsi_tile_cached(
                    layer=layer,
                    zoom=zoom,
                    tx=wrapped_tx,
                    ty=ty,
                    ext=ext,
                    tile_url_template=tile_url_template,
                    tile_cache_dir=tile_cache_dir,
                    timeout_sec=timeout_sec,
                ),
            )

        if len(coords) > 1:
            with ThreadPoolExecutor(max_workers=min(6, len(coords)), thread_name_prefix="tile") as pool:
                fetched = list(pool.map(_fetch_one, coords))
        else:
            fetched = [_fetch_one(c) for c in coords]

        for tx, ty, tile_img in fetched:
            if tile_img is not None:
                transparent_canvas.paste(
                    tile_img, ((tx - min_tx) * 256, (ty - min_ty) * 256)
                )
                tiles_ok += 1

        if tiles_ok == 0:
            return None, 0.0

        origin_x = min_tx * 256.0
        origin_y = min_ty * 256.0
        left = int(round((cx - width / 2.0) - origin_x))
        top = int(round((cy - height / 2.0) - origin_y))
        cropped_alpha = transparent_canvas.crop((left, top, left + width, top + height))

        alpha_band = cropped_alpha.getchannel("A")
        sample = alpha_band.resize((96, 54))
        opaque = sum(1 for px in sample.getdata() if px > 16)
        coverage = opaque / float(96 * 54)
        if coverage < min_coverage_ratio:
            return None, coverage

        return cropped_alpha, round(coverage, 3)
    except Exception:  # noqa: BLE001
        return None, 0.0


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
    background_rgba: tuple[int, int, int, int] = (18, 42, 82, 255),
) -> tuple[bool, float]:
    """Fetch a tile mosaic around (center_lat, center_lon), check pixel coverage, and save PNG."""
    cropped_alpha, coverage = _assemble_mosaic_rgba(
        center_lat=center_lat,
        center_lon=center_lon,
        zoom=zoom,
        layer=layer,
        tile_url_template=tile_url_template,
        width=width,
        height=height,
        timeout_sec=timeout_sec,
        ext=ext,
        tile_cache_dir=tile_cache_dir,
        min_coverage_ratio=min_coverage_ratio,
    )
    if cropped_alpha is None:
        return False, coverage

    backdrop = Image.new("RGBA", (width, height), background_rgba)
    composited = Image.alpha_composite(backdrop, cropped_alpha)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    composited.save(output_path, format="PNG")
    return True, coverage


def build_shaded_relief_hydro_mosaic(
    *,
    center_lat: float,
    center_lon: float,
    zoom: int,
    gsi_config: dict[str, Any],
    tile_cache_dir: Path | None,
    output_path: Path,
    width: int = 1920,
    height: int = 1080,
    timeout_sec: int = 20,
) -> tuple[bool, list[str]]:
    """Compose a broadcast-grade warm shaded relief + slate-blue ocean hydrology backdrop."""
    tile_url_template = str(
        gsi_config.get(
            "tile_url_template",
            "https://cyberjapandata.gsi.go.jp/xyz/{layer}/{z}/{x}/{y}.{ext}",
        )
    )
    hill_spec = get_layer_spec(gsi_config, "hillshademap")
    pale_spec = get_layer_spec(gsi_config, "pale")
    hill_z = clamp_zoom_for_layer(zoom, hill_spec)
    pale_z = clamp_zoom_for_layer(zoom, pale_spec)
    eff_z = min(hill_z, pale_z) if hill_z != pale_z else hill_z

    hill_img, _ = _assemble_mosaic_rgba(
        center_lat=center_lat,
        center_lon=center_lon,
        zoom=eff_z,
        layer="hillshademap",
        tile_url_template=tile_url_template,
        width=width,
        height=height,
        timeout_sec=timeout_sec,
        ext=str(hill_spec.get("ext", "png")),
        tile_cache_dir=tile_cache_dir,
        min_coverage_ratio=0.05,
    )
    pale_img, _ = _assemble_mosaic_rgba(
        center_lat=center_lat,
        center_lon=center_lon,
        zoom=eff_z,
        layer="pale",
        tile_url_template=tile_url_template,
        width=width,
        height=height,
        timeout_sec=timeout_sec,
        ext=str(pale_spec.get("ext", "png")),
        tile_cache_dir=tile_cache_dir,
        min_coverage_ratio=0.05,
    )

    if hill_img is None and pale_img is None:
        return False, []

    used_layers: list[str] = []
    # Base warm tan land colorized from hillshade luminance
    if hill_img is not None:
        used_layers.append("hillshademap")
        hill_bg = Image.new("RGBA", (width, height), (214, 206, 174, 255))
        hill_comp = Image.alpha_composite(hill_bg, hill_img).convert("L")
        warm_land = ImageOps.colorize(
            hill_comp,
            black="#7A6542",
            mid="#CFC69E",
            white="#EBE4C8",
        ).convert("RGBA")
    else:
        warm_land = Image.new("RGBA", (width, height), (210, 200, 165, 255))

    sea_rgba = Image.new("RGBA", (width, height), (108, 158, 199, 255))

    if pale_img is not None:
        used_layers.append("pale")
        r, g, b, a = pale_img.split()
        # In GSI pale tiles, ocean/water has noticeably higher blue than red (B - R >= 14)
        blue_excess = ImageChops.subtract(b, r)
        water_mask = blue_excess.point(lambda v: 255 if v >= 14 else 0)
        # Also treat transparent hillshade pixels outside coast as sea when hillshade exists
        if hill_img is not None:
            hill_alpha = hill_img.getchannel("A")
            hill_missing = hill_alpha.point(lambda v: 255 if v < 16 else 0)
            water_mask = ImageChops.lighter(water_mask, hill_missing)
        water_mask = water_mask.filter(ImageFilter.GaussianBlur(radius=1.0))
        composited = Image.composite(sea_rgba, warm_land, water_mask)
    else:
        hill_alpha = hill_img.getchannel("A") if hill_img is not None else Image.new("L", (width, height), 255)
        composited = Image.composite(warm_land, sea_rgba, hill_alpha)

    output_path.parent.mkdir(parents=True, exist_ok=True)
    composited.save(output_path, format="PNG")
    return True, used_layers
