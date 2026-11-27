"""GIS/map projection, GSI tile fetching, and per-run asset script generation."""

from __future__ import annotations

import json
import math
from io import BytesIO
from pathlib import Path
from typing import Any

import requests
from PIL import Image

from src.assets.japan_geo import JAPAN_ISLANDS, latlon_to_tile, latlon_to_world_pixel, project_to_canvas


def build_map_data(
    script_data: dict[str, Any],
    assets_dir: Path,
    gsi_config: dict[str, Any],
    enable_network_fetch: bool = True,
    timeout_sec: int = 20,
    width: int = 1920,
    height: int = 1080,
) -> tuple[dict[str, Any], list[dict[str, str]]]:
    """Project script coordinates to canvas space and optionally fetch GSI relief tile backdrop."""
    maps_dir = assets_dir / "maps"
    maps_dir.mkdir(parents=True, exist_ok=True)

    center = script_data.get("map_center", {"lat": 36.5, "lon": 138.0, "zoom": 6})
    center_lat = float(center.get("lat", 36.5))
    center_lon = float(center.get("lon", 138.0))
    zoom = int(center.get("zoom", 7))

    projected_islands: list[dict[str, Any]] = []
    for island in JAPAN_ISLANDS:
        pts = [
            list(project_to_canvas(lat, lon, center_lat, center_lon, zoom, width, height))
            for lat, lon in island["points"]  # type: ignore[index]
        ]
        projected_islands.append({"name": island["name"], "points": pts})

    scenes_geo: dict[str, Any] = {}
    for scene in script_data.get("scenes", []):
        scene_id = scene["scene_id"]
        vspec = scene.get("visual_spec", {})
        markers = []
        for mk in vspec.get("markers", []):
            x, y = project_to_canvas(
                float(mk["lat"]),
                float(mk["lon"]),
                center_lat,
                center_lon,
                zoom,
                width,
                height,
            )
            markers.append(
                {
                    "name": mk["name"],
                    "kind": mk["kind"],
                    "lat": mk["lat"],
                    "lon": mk["lon"],
                    "x": x,
                    "y": y,
                }
            )
        routes = []
        for rt in vspec.get("routes", []):
            pts = []
            for wp in rt.get("waypoints", []):
                x, y = project_to_canvas(
                    float(wp["lat"]),
                    float(wp["lon"]),
                    center_lat,
                    center_lon,
                    zoom,
                    width,
                    height,
                )
                pts.append({"lat": wp["lat"], "lon": wp["lon"], "x": x, "y": y})
            routes.append(
                {
                    "label": rt["label"],
                    "kind": rt["kind"],
                    "mode_label": rt.get("mode_label", ""),
                    "points": pts,
                }
            )

        scenes_geo[scene_id] = {
            "markers": markers,
            "routes": routes,
        }

    geo_sources: list[dict[str, str]] = [
        {
            "name": "Japan Vector Coastline Projection (WGS84 / Web Mercator)",
            "url": "https://www.gsi.go.jp/",
            "license": "Open public geometry / computed projection",
            "local_path": "04_assets/map_data.json",
            "notes": f"Centered on ({center_lat}, {center_lon}) at zoom={zoom}",
        }
    ]

    gsi_backdrop_rel = ""
    if enable_network_fetch:
        backdrop_path = maps_dir / "gsi_relief_backdrop.png"
        fetched = fetch_gsi_tile_mosaic(
            center_lat=center_lat,
            center_lon=center_lon,
            zoom=min(max(zoom, 5), 11),
            layer=str(gsi_config.get("default_layer", "relief")),
            tile_url_template=str(
                gsi_config.get(
                    "tile_url_template",
                    "https://cyberjapandata.gsi.go.jp/xyz/{layer}/{z}/{x}/{y}.png",
                )
            ),
            output_path=backdrop_path,
            width=width,
            height=height,
            timeout_sec=timeout_sec,
        )
        if fetched:
            gsi_backdrop_rel = "04_assets/maps/gsi_relief_backdrop.png"
            geo_sources.append(
                {
                    "name": "国土地理院 地理院タイル（色別標高図 / relief）",
                    "url": "https://maps.gsi.go.jp/development/ichiran.html",
                    "license": "国土地理院コンテンツ利用規約（出典明記で商用利用可）",
                    "local_path": gsi_backdrop_rel,
                    "notes": f"zoom={min(max(zoom, 5), 11)}, center=({center_lat}, {center_lon})",
                }
            )

    map_data = {
        "width": width,
        "height": height,
        "map_center": {"lat": center_lat, "lon": center_lon, "zoom": zoom},
        "gsi_backdrop": gsi_backdrop_rel,
        "islands": projected_islands,
        "scenes": scenes_geo,
    }
    return map_data, geo_sources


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
) -> bool:
    """Fetch a 5x3 grid of GSI tiles around (center_lat, center_lon) and crop to 1920x1080."""
    try:
        cx, cy = latlon_to_world_pixel(center_lat, center_lon, zoom)
        center_tx, center_ty = latlon_to_tile(center_lat, center_lon, zoom)
        min_tx = int(math.floor((cx - width / 2.0) / 256.0))
        max_tx = int(math.floor((cx + width / 2.0) / 256.0))
        min_ty = int(math.floor((cy - height / 2.0) / 256.0))
        max_ty = int(math.floor((cy + height / 2.0) / 256.0))

        # Guard excessive tile downloads on extreme zoom/aspect
        if (max_tx - min_tx + 1) * (max_ty - min_ty + 1) > 48:
            min_tx, max_tx = center_tx - 3, center_tx + 3
            min_ty, max_ty = center_ty - 2, center_ty + 2

        mosaic_w = (max_tx - min_tx + 1) * 256
        mosaic_h = (max_ty - min_ty + 1) * 256
        mosaic = Image.new("RGBA", (mosaic_w, mosaic_h), (18, 42, 82, 255))

        n_tiles = 2**zoom
        headers = {"User-Agent": "MapVideoStudio/1.0"}
        downloaded_any = False

        for ty in range(min_ty, max_ty + 1):
            if ty < 0 or ty >= n_tiles:
                continue
            for tx in range(min_tx, max_tx + 1):
                wrapped_tx = tx % n_tiles
                url = tile_url_template.format(layer=layer, z=zoom, x=wrapped_tx, y=ty)
                resp = requests.get(url, headers=headers, timeout=timeout_sec)
                if resp.status_code == 200 and resp.content:
                    tile_img = Image.open(BytesIO(resp.content)).convert("RGBA")
                    mosaic.paste(tile_img, ((tx - min_tx) * 256, (ty - min_ty) * 256))
                    downloaded_any = True

        if not downloaded_any:
            return False

        origin_x = min_tx * 256.0
        origin_y = min_ty * 256.0
        left = int(round((cx - width / 2.0) - origin_x))
        top = int(round((cy - height / 2.0) - origin_y))
        cropped = mosaic.crop((left, top, left + width, top + height))
        output_path.parent.mkdir(parents=True, exist_ok=True)
        cropped.save(output_path, format="PNG")
        return True
    except Exception:  # noqa: BLE001
        return False


def write_per_run_asset_script(assets_dir: Path, repo_root: Path) -> Path:
    """Write a reproducible asset fetch/conversion helper script inside 04_assets/."""
    script_path = assets_dir / "fetch_assets.py"
    script_body = f'''"""Reproducible asset acquisition & conversion script for this run."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(r"{repo_root}")
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.config import load_config
from src.run_manager import RunPaths
from src.stages.assets_stage import run_assets_stage


def main() -> None:
    run_root = Path(__file__).resolve().parent.parent
    cfg = load_config()
    run_paths = RunPaths(run_id=run_root.name, root=run_root)
    run_assets_stage(cfg, run_paths)


if __name__ == "__main__":
    main()
'''
    script_path.write_text(script_body, encoding="utf-8")
    return script_path
