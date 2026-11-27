"""GIS/map projection, multi-layer GSI tile fetching, 3D Earth/DEM prep, and per-run script."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.assets.earth_renderer import (
    build_earth_3d_texture,
    extract_elevation_profile,
    generate_google_earth_kml,
)
from src.assets.gsi_tiles import (
    clamp_zoom_for_layer,
    fetch_gsi_tile_mosaic,
    get_layer_spec,
)
from src.assets.japan_geo import JAPAN_ISLANDS, project_to_canvas

JST = timezone(timedelta(hours=9))

STYLE_TO_GSI_LAYER = {
    "relief": "relief",
    "std": "std",
    "pale": "pale",
    "blank": "blank",
    "hillshade": "hillshademap",
    "aerial": "seamlessphoto",
    "historical_aerial": "ort_old10",
    "earth_3d": "seamlessphoto",
}


def _resolve_scene_map_style(scene: dict[str, Any], default_layer: str) -> str:
    vspec = scene.get("visual_spec", {})
    explicit = (vspec.get("map_style") or "").strip()
    if explicit in STYLE_TO_GSI_LAYER:
        return explicit
    vtype = scene.get("visual_type", "")
    if vtype == "earth_3d":
        return "earth_3d"
    if vtype == "map_aerial":
        return "aerial"
    if vtype == "map_standard":
        return "pale"
    if vtype == "map_historical_compare":
        return "historical_aerial"
    if vtype == "terrain_profile":
        return "hillshade"
    return default_layer if default_layer in STYLE_TO_GSI_LAYER else "relief"


def _resolve_scene_view(scene: dict[str, Any], fallback_center: dict[str, Any]) -> dict[str, Any]:
    vspec = scene.get("visual_spec", {})
    view = vspec.get("map_view")
    if isinstance(view, dict) and "lat" in view and "lon" in view:
        return {
            "lat": float(view["lat"]),
            "lon": float(view["lon"]),
            "zoom": int(view.get("zoom", fallback_center.get("zoom", 9))),
            "pitch": float(view.get("pitch", 0.0)),
            "bearing_start": float(view.get("bearing_start", 0.0)),
            "bearing_end": float(view.get("bearing_end", 0.0)),
            "camera_motion": str(view.get("camera_motion", "zoom_in")),
        }
    return {
        "lat": float(fallback_center.get("lat", 36.5)),
        "lon": float(fallback_center.get("lon", 138.0)),
        "zoom": int(fallback_center.get("zoom", 9)),
        "pitch": 52.0 if scene.get("visual_type") == "earth_3d" else 0.0,
        "bearing_start": -18.0 if scene.get("visual_type") == "earth_3d" else 0.0,
        "bearing_end": 18.0 if scene.get("visual_type") == "earth_3d" else 0.0,
        "camera_motion": "fly_in" if scene.get("visual_type") == "earth_3d" else "zoom_in",
    }


def _project_islands_for_view(
    center_lat: float,
    center_lon: float,
    zoom: int,
    width: int,
    height: int,
) -> list[dict[str, Any]]:
    projected: list[dict[str, Any]] = []
    for island in JAPAN_ISLANDS:
        pts = [
            list(project_to_canvas(lat, lon, center_lat, center_lon, zoom, width, height))
            for lat, lon in island["points"]  # type: ignore[index]
        ]
        projected.append({"name": island["name"], "points": pts})
    return projected


def build_map_data(
    script_data: dict[str, Any],
    assets_dir: Path,
    gsi_config: dict[str, Any],
    enable_network_fetch: bool = True,
    timeout_sec: int = 20,
    width: int = 1920,
    height: int = 1080,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Project per-scene coordinates, fetch multi-layer GSI backdrops, and build 3D/DEM data."""
    maps_dir = assets_dir / "maps"
    earth_dir = assets_dir / "earth"
    maps_dir.mkdir(parents=True, exist_ok=True)
    earth_dir.mkdir(parents=True, exist_ok=True)

    retrieved_today = datetime.now(JST).strftime("%Y-%m-%d")
    center = script_data.get("map_center", {"lat": 36.5, "lon": 138.0, "zoom": 7})
    center_lat = float(center.get("lat", 36.5))
    center_lon = float(center.get("lon", 138.0))
    zoom = int(center.get("zoom", 7))

    default_layer = str(gsi_config.get("default_layer", "relief"))
    tile_url_template = str(
        gsi_config.get(
            "tile_url_template",
            "https://cyberjapandata.gsi.go.jp/xyz/{layer}/{z}/{x}/{y}.{ext}",
        )
    )
    tile_cache_cfg = gsi_config.get("tile_cache_dir")
    tile_cache_dir = Path(tile_cache_cfg) if tile_cache_cfg else None

    projected_islands = _project_islands_for_view(center_lat, center_lon, zoom, width, height)
    view_islands: dict[str, list[dict[str, Any]]] = {}

    layer_usage: dict[str, dict[str, Any]] = {}

    def _record_layer_use(layer_id: str, scene_id: str, local_path: str, note: str = "") -> None:
        spec = get_layer_spec(gsi_config, layer_id)
        entry = layer_usage.setdefault(
            layer_id,
            {
                "name": f"国土地理院 地理院タイル（{spec.get('label', layer_id)} / {layer_id}）",
                "layer": layer_id,
                "url": "https://maps.gsi.go.jp/development/ichiran.html",
                "license": "国土地理院コンテンツ利用規約（出典明記で商用利用可）",
                "local_path": local_path,
                "retrieved_at": retrieved_today,
                "scene_ids": [],
                "notes": note,
            },
        )
        if scene_id not in entry["scene_ids"]:
            entry["scene_ids"].append(scene_id)

    mosaic_cache: dict[tuple[str, float, float, int, int, int], str] = {}

    def _fetch_layer_mosaic_once(
        layer_id: str,
        v_lat: float,
        v_lon: float,
        v_zoom: int,
        m_w: int = width,
        m_h: int = height,
        min_cov: float = 0.05,
    ) -> str:
        spec = get_layer_spec(gsi_config, layer_id)
        eff_z = clamp_zoom_for_layer(v_zoom, spec)
        cache_key = (layer_id, round(v_lat, 3), round(v_lon, 3), eff_z, m_w, m_h)
        if cache_key in mosaic_cache:
            return mosaic_cache[cache_key]
        if not enable_network_fetch:
            return ""
        safe_lat = f"{v_lat:.3f}".replace("-", "m").replace(".", "_")
        safe_lon = f"{v_lon:.3f}".replace("-", "m").replace(".", "_")
        out_name = f"gsi_{layer_id}_z{eff_z}_{safe_lat}_{safe_lon}.png"
        out_path = maps_dir / out_name
        if out_path.exists() and out_path.stat().st_size > 0:
            rel = f"04_assets/maps/{out_name}"
            mosaic_cache[cache_key] = rel
            return rel

        ok, _ = fetch_gsi_tile_mosaic(
            center_lat=v_lat,
            center_lon=v_lon,
            zoom=eff_z,
            layer=layer_id,
            tile_url_template=tile_url_template,
            output_path=out_path,
            width=m_w,
            height=m_h,
            timeout_sec=timeout_sec,
            ext=str(spec.get("ext", "png")),
            tile_cache_dir=tile_cache_dir,
            min_coverage_ratio=min_cov,
        )
        rel = f"04_assets/maps/{out_name}" if ok else ""
        mosaic_cache[cache_key] = rel
        return rel

    # Global fallback relief backdrop
    global_backdrop_rel = _fetch_layer_mosaic_once(default_layer, center_lat, center_lon, zoom)
    if global_backdrop_rel:
        _record_layer_use(
            default_layer,
            "global",
            global_backdrop_rel,
            f"zoom={zoom}, center=({center_lat}, {center_lon})",
        )

    scenes_geo: dict[str, Any] = {}
    for scene in script_data.get("scenes", []):
        scene_id = scene["scene_id"]
        vspec = scene.get("visual_spec", {})
        vtype = scene.get("visual_type", "map_elevation")
        map_style = _resolve_scene_map_style(scene, default_layer)
        map_view = _resolve_scene_view(scene, center)
        v_lat = map_view["lat"]
        v_lon = map_view["lon"]
        v_zoom = map_view["zoom"]

        view_key = f"{v_lat:.4f}_{v_lon:.4f}_{v_zoom}"
        if view_key not in view_islands:
            view_islands[view_key] = _project_islands_for_view(v_lat, v_lon, v_zoom, width, height)

        markers = []
        for mk in vspec.get("markers", []):
            x, y = project_to_canvas(
                float(mk["lat"]),
                float(mk["lon"]),
                v_lat,
                v_lon,
                v_zoom,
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
                    v_lat,
                    v_lon,
                    v_zoom,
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

        # Resolve per-scene map backdrop layer
        gsi_layer = STYLE_TO_GSI_LAYER.get(map_style, default_layer)
        backdrop_rel = ""
        backdrop_credit = ""
        if vtype != "earth_3d":
            backdrop_rel = _fetch_layer_mosaic_once(gsi_layer, v_lat, v_lon, v_zoom)
            if not backdrop_rel and gsi_layer != "pale":
                fallback_layer = "pale" if gsi_layer in {"ort_old10", "gazo1", "seamlessphoto"} else default_layer
                backdrop_rel = _fetch_layer_mosaic_once(fallback_layer, v_lat, v_lon, v_zoom)
                if backdrop_rel:
                    gsi_layer = fallback_layer
            if backdrop_rel:
                spec = get_layer_spec(gsi_config, gsi_layer)
                backdrop_credit = f"地図: 国土地理院 地理院タイル（{spec.get('label', gsi_layer)}）"
                _record_layer_use(gsi_layer, scene_id, backdrop_rel)

        # Historical aerial comparison assets
        compare_before_path = ""
        compare_before_label = "1960〜70年代"
        compare_after_path = ""
        compare_after_label = "現在（最新空中写真）"
        if vtype == "map_historical_compare":
            cmp_zoom = min(max(v_zoom, 11), 15)
            before_rel = _fetch_layer_mosaic_once("ort_old10", v_lat, v_lon, cmp_zoom, min_cov=0.25)
            if before_rel:
                compare_before_path = before_rel
                compare_before_label = "1961〜1969年 空中写真"
                _record_layer_use("ort_old10", scene_id, before_rel)
            else:
                before_gazo = _fetch_layer_mosaic_once("gazo1", v_lat, v_lon, cmp_zoom, min_cov=0.25)
                if before_gazo:
                    compare_before_path = before_gazo
                    compare_before_label = "1974〜1978年 国土画像情報"
                    _record_layer_use("gazo1", scene_id, before_gazo)
                else:
                    compare_before_path = _fetch_layer_mosaic_once("pale", v_lat, v_lon, cmp_zoom)
                    compare_before_label = "地形・街区ベース（淡色地図）"
                    if compare_before_path:
                        _record_layer_use("pale", scene_id, compare_before_path)

            after_rel = _fetch_layer_mosaic_once("seamlessphoto", v_lat, v_lon, cmp_zoom, min_cov=0.1)
            if after_rel:
                compare_after_path = after_rel
                _record_layer_use("seamlessphoto", scene_id, after_rel)
            else:
                compare_after_path = backdrop_rel or global_backdrop_rel

        # Google Earth-style 3D assets
        earth_texture_path = ""
        earth_kml_path = ""
        earth_video_path = ""
        if vtype == "earth_3d":
            kml_out = earth_dir / f"{scene_id}.kml"
            generate_google_earth_kml(
                scene_id=scene_id,
                title=vspec.get("headline") or scene.get("chapter_title") or scene_id,
                target_lat=v_lat,
                target_lon=v_lon,
                zoom=v_zoom,
                pitch=map_view["pitch"],
                bearing_start=map_view["bearing_start"],
                bearing_end=map_view["bearing_end"],
                camera_motion=map_view["camera_motion"],
                markers=markers,
                output_path=kml_out,
            )
            earth_kml_path = f"04_assets/earth/{kml_out.name}"

            optional_mp4 = earth_dir / f"{scene_id}.mp4"
            if optional_mp4.exists() and optional_mp4.stat().st_size > 0:
                earth_video_path = f"04_assets/earth/{optional_mp4.name}"

            tex_name = f"earth_{scene_id}.png"
            tex_path = maps_dir / tex_name
            ok_tex, used_tex_layers = build_earth_3d_texture(
                center_lat=v_lat,
                center_lon=v_lon,
                zoom=v_zoom,
                gsi_config=gsi_config,
                tile_cache_dir=tile_cache_dir,
                output_path=tex_path,
                enable_network_fetch=enable_network_fetch,
                timeout_sec=timeout_sec,
            )
            if ok_tex:
                earth_texture_path = f"04_assets/maps/{tex_name}"
                for ul in used_tex_layers:
                    _record_layer_use(ul, scene_id, earth_texture_path, "3D Earth texture blend")
            else:
                backdrop_rel = global_backdrop_rel

        # Real GSI DEM elevation profile
        elevation_profile: dict[str, Any] | None = None
        if vtype == "terrain_profile":
            if routes and len(routes[0]["points"]) >= 2:
                p_start = routes[0]["points"][0]
                p_end = routes[0]["points"][-1]
                s_lat, s_lon = float(p_start["lat"]), float(p_start["lon"])
                e_lat, e_lon = float(p_end["lat"]), float(p_end["lon"])
                start_label = markers[0]["name"] if markers else "地点A"
                end_label = markers[1]["name"] if len(markers) > 1 else "地点B"
            elif len(markers) >= 2:
                s_lat, s_lon = float(markers[0]["lat"]), float(markers[0]["lon"])
                e_lat, e_lon = float(markers[1]["lat"]), float(markers[1]["lon"])
                start_label, end_label = markers[0]["name"], markers[1]["name"]
            else:
                s_lat, s_lon = v_lat - 0.08, v_lon - 0.12
                e_lat, e_lon = v_lat + 0.08, v_lon + 0.12
                start_label, end_label = "西端", "東端"

            elevation_profile = extract_elevation_profile(
                start_lat=s_lat,
                start_lon=s_lon,
                end_lat=e_lat,
                end_lon=e_lon,
                zoom=v_zoom,
                gsi_config=gsi_config,
                tile_cache_dir=tile_cache_dir,
                enable_network_fetch=enable_network_fetch,
                timeout_sec=timeout_sec,
            )
            elevation_profile["start_label"] = start_label
            elevation_profile["end_label"] = end_label
            if elevation_profile.get("is_real_dem"):
                _record_layer_use("dem_png", scene_id, "04_assets/map_data.json", "標高断面サンプリング")

        scenes_geo[scene_id] = {
            "map_style": map_style,
            "map_view": map_view,
            "view_key": view_key,
            "backdrop_path": backdrop_rel or global_backdrop_rel,
            "backdrop_credit": backdrop_credit,
            "compare_before_path": compare_before_path,
            "compare_before_label": compare_before_label,
            "compare_after_path": compare_after_path,
            "compare_after_label": compare_after_label,
            "earth_texture_path": earth_texture_path,
            "earth_kml_path": earth_kml_path,
            "earth_video_path": earth_video_path,
            "elevation_profile": elevation_profile,
            "markers": markers,
            "routes": routes,
        }

    geo_sources: list[dict[str, Any]] = [
        {
            "name": "Japan Vector Coastline Projection (WGS84 / Web Mercator)",
            "layer": "vector_coastline",
            "url": "https://www.gsi.go.jp/",
            "license": "Open public geometry / computed projection",
            "local_path": "04_assets/map_data.json",
            "retrieved_at": retrieved_today,
            "scene_ids": [s["scene_id"] for s in script_data.get("scenes", [])],
            "notes": f"Default center=({center_lat}, {center_lon}), zoom={zoom}",
        }
    ]
    geo_sources.extend(layer_usage.values())

    map_data = {
        "width": width,
        "height": height,
        "map_center": {"lat": center_lat, "lon": center_lon, "zoom": zoom},
        "gsi_backdrop": global_backdrop_rel,
        "islands": projected_islands,
        "view_islands": view_islands,
        "scenes": scenes_geo,
    }
    return map_data, geo_sources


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
