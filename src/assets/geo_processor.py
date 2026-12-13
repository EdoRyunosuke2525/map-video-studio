"""GIS/map projection, multi-layer GSI/Esri tile fetching, vector snapping, 3D Earth/DEM prep, and per-run script."""

from __future__ import annotations

import math
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.assets.earth_renderer import (
    build_earth_3d_texture,
    extract_elevation_profile,
    fit_earth_3d_view,
    generate_google_earth_kml,
    resolve_earth_3d_zoom,
)
from src.assets.coastline_verifier import verify_coastline
from src.assets.geo_verifier import verify_scene_markers
from src.assets.gsi_tiles import (
    build_shaded_relief_hydro_mosaic,
    clamp_zoom_for_layer,
    fetch_gsi_tile_mosaic,
    get_layer_spec,
)
from src.assets.japan_geo import (
    canvas_bbox_latlon,
    compute_projected_choropleth_bounds,
    douglas_peucker_pixels,
    douglas_peucker_xy,
    get_prefecture_record,
    load_japan_prefectures,
    normalize_prefecture_name,
    project_prefectures_for_choropleth,
    project_to_canvas,
    resolve_choropleth_scope,
)
from src.assets.night_lights import (
    build_night_light_scene_data,
    build_night_light_texture,
    lookup_city,
)
from src.assets.municipality_geo import parse_japanese_admin_name
from src.assets.vector_fetcher import (
    fetch_gsi_tributaries,
    fetch_overpass_feature,
    resolve_region_polygons,
    resolve_route_geometry,
)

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
    "satellite_dark": "esri_imagery",
    "shaded_relief_hydro": "shaded_relief_hydro",
    "choropleth_grid": "none",
    "night_lights": "viirs_black_marble",
}


def _resolve_scene_map_style(scene: dict[str, Any], default_layer: str) -> str:
    vspec = scene.get("visual_spec", {})
    explicit = (vspec.get("map_style") or "").strip()
    if explicit in STYLE_TO_GSI_LAYER:
        return explicit
    vtype = scene.get("visual_type", "")
    if vtype == "earth_3d":
        return "earth_3d"
    if vtype == "map_night_lights":
        return "night_lights"
    if vtype in {"map_coastline_glow", "map_vector_compare"}:
        return "satellite_dark"
    if vtype == "map_hydrology":
        return "shaded_relief_hydro"
    if vtype == "map_choropleth":
        return "choropleth_grid"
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


def earth_3d_subject_points(vspec: dict[str, Any]) -> list[tuple[float, float]]:
    """(lat, lon) of everything an earth_3d scene names: markers, highlight regions, route ends.

    Regions without coordinates are looked up by municipality name (lookup_city); prefecture-
    level regions without coordinates are skipped (their outline is large enough to show).
    """
    pts: list[tuple[float, float]] = []
    for mk in vspec.get("markers") or []:
        try:
            pts.append((float(mk["lat"]), float(mk["lon"])))
        except (KeyError, TypeError, ValueError):
            continue
    overlay = vspec.get("map_overlay") if isinstance(vspec.get("map_overlay"), dict) else {}
    for reg in overlay.get("highlight_regions") or []:
        if not isinstance(reg, dict):
            continue
        if reg.get("lat") is not None and reg.get("lon") is not None:
            pts.append((float(reg["lat"]), float(reg["lon"])))
            continue
        name = str(reg.get("name") or "").strip()
        if not name:
            continue
        parsed = parse_japanese_admin_name(name, prefecture_hint=str(reg.get("prefecture") or ""))
        muni = parsed.get("municipality") or ""
        hit = lookup_city(muni) if muni else None
        if hit is not None:
            pts.append((float(hit["lat"]), float(hit["lon"])))
    for rt in vspec.get("routes") or []:
        wps = [wp for wp in (rt.get("waypoints") or rt.get("points") or []) if isinstance(wp, dict)]
        for wp in (wps[:1] + wps[-1:]) if wps else []:
            try:
                pts.append((float(wp["lat"]), float(wp["lon"])))
            except (KeyError, TypeError, ValueError):
                continue
    seen: set[tuple[float, float]] = set()
    out: list[tuple[float, float]] = []
    for lat, lon in pts:
        key = (round(lat, 4), round(lon, 4))
        if key not in seen:
            seen.add(key)
            out.append((lat, lon))
    return out


def _project_smooth_land_for_view(
    center_lat: float,
    center_lon: float,
    zoom: int,
    width: int,
    height: int,
) -> list[list[list[float]]]:
    """Project smooth Natural Earth Japan prefecture polygons for offline wide-area map fallback."""
    rings_out: list[list[list[float]]] = []
    for pref in load_japan_prefectures():
        for ring in pref.get("polygons") or []:
            xy = [
                project_to_canvas(float(pt[0]), float(pt[1]), center_lat, center_lon, zoom, width, height)
                for pt in ring
            ]
            if not any(-200 <= px <= width + 200 and -200 <= py <= height + 200 for px, py in xy):
                continue
            simp = douglas_peucker_xy(xy, epsilon_px=1.0)
            if len(simp) >= 4:
                rings_out.append([[round(px, 2), round(py, 2)] for px, py in simp])
    return rings_out


def _profile_haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(min(1.0, math.sqrt(a)))


def _compass_pair(s_lat: float, s_lon: float, e_lat: float, e_lon: float) -> tuple[str, str]:
    """Derive human-readable Japanese compass endpoints from start->end vector."""
    dlat = e_lat - s_lat
    dlon = (e_lon - s_lon) * math.cos(math.radians((s_lat + e_lat) * 0.5))
    if abs(dlat) < 1e-6 and abs(dlon) < 1e-6:
        return "西端", "東端"
    angle = math.degrees(math.atan2(dlat, dlon))  # 0=East, 90=North, -90=South, ±180=West
    if -22.5 <= angle < 22.5:
        return "西端", "東端"
    if 22.5 <= angle < 67.5:
        return "南西端", "北東端"
    if 67.5 <= angle < 112.5:
        return "南端", "北端"
    if 112.5 <= angle < 157.5:
        return "南東端", "北西端"
    if angle >= 157.5 or angle < -157.5:
        return "東端", "西端"
    if -157.5 <= angle < -112.5:
        return "北東端", "南西端"
    if -112.5 <= angle < -67.5:
        return "北端", "南端"
    return "北西端", "南東端"


def resolve_profile_endpoint_labels(
    s_lat: float,
    s_lon: float,
    e_lat: float,
    e_lon: float,
    *,
    route: dict[str, Any] | None = None,
    markers: list[dict[str, Any]] | None = None,
) -> tuple[str, str]:
    """Match elevation-profile endpoints to actual coordinates instead of blind marker[0]/[1]."""
    pts = (route or {}).get("points") or []
    p_start = pts[0] if pts else {}
    p_end = pts[-1] if len(pts) >= 2 else {}

    start_label = str(p_start.get("label") or p_start.get("name") or "").strip()
    end_label = str(p_end.get("label") or p_end.get("name") or "").strip()

    route_km = max(0.5, _profile_haversine_km(s_lat, s_lon, e_lat, e_lon))
    max_snap_km = min(35.0, max(5.0, route_km * 0.35))

    valid_markers = [
        m for m in (markers or [])
        if isinstance(m, dict)
        and m.get("name")
        and m.get("lat") is not None
        and m.get("lon") is not None
    ]

    def _nearest_marker(lat: float, lon: float, exclude_name: str = "") -> tuple[str, float]:
        best_name = ""
        best_dist = float("inf")
        for m in valid_markers:
            name = str(m["name"]).strip()
            if not name or name == exclude_name:
                continue
            d = _profile_haversine_km(lat, lon, float(m["lat"]), float(m["lon"]))
            if d < best_dist:
                best_dist = d
                best_name = name
        return best_name, best_dist

    if not start_label and valid_markers:
        cand, dist = _nearest_marker(s_lat, s_lon)
        if cand and dist <= max_snap_km:
            start_label = cand
    if not end_label and valid_markers:
        cand, dist = _nearest_marker(e_lat, e_lon, exclude_name=start_label)
        if cand and dist <= max_snap_km:
            end_label = cand

    if (not start_label or not end_label) and route:
        rname = str(route.get("label") or route.get("name") or "").strip()
        parts = [p.strip() for p in re.split(r"[〜～→—–]|(?:\s*-\s*)|から", rname, maxsplit=1) if p.strip()]
        if len(parts) == 2:
            if not start_label and len(parts[0]) <= 20:
                start_label = parts[0]
            if not end_label and len(parts[1]) <= 20:
                end_label = parts[1]

    comp_start, comp_end = _compass_pair(s_lat, s_lon, e_lat, e_lon)
    if not start_label:
        start_label = comp_start
    if not end_label or end_label == start_label:
        end_label = comp_end
    return start_label, end_label


def build_map_data(
    script_data: dict[str, Any],
    assets_dir: Path,
    gsi_config: dict[str, Any],
    enable_network_fetch: bool = True,
    timeout_sec: int = 20,
    width: int = 1920,
    height: int = 1080,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Project zoom-aligned vectors, fetch multi-layer GSI/Esri backdrops, and build 3D/DEM/choropleth data."""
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
    vector_cache_cfg = gsi_config.get("vector_cache_dir", "runs/.vector_cache")
    vector_cache_dir = Path(vector_cache_cfg) if vector_cache_cfg else None
    n03_cfg = gsi_config.get("municipality_geojson_dir")
    n03_dir = Path(n03_cfg) if n03_cfg else ((vector_cache_dir / "n03") if vector_cache_dir else None)
    n03_url_template = str(gsi_config.get("municipality_geojson_url_template") or "").strip()

    projected_islands: list[dict[str, Any]] = []
    view_islands: dict[str, list[dict[str, Any]]] = {}

    layer_usage: dict[str, dict[str, Any]] = {}

    def _record_layer_use(layer_id: str, scene_id: str, local_path: str, note: str = "") -> None:
        if layer_id == "esri_imagery":
            entry = layer_usage.setdefault(
                layer_id,
                {
                    "name": "Esri World Imagery（衛星画像タイル）",
                    "layer": "esri_imagery",
                    "url": "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer",
                    "license": "Esri, Maxar, Earthstar Geographics, and the GIS User Community",
                    "local_path": local_path,
                    "retrieved_at": retrieved_today,
                    "scene_ids": [],
                    "notes": note or "Satellite backdrop",
                },
            )
        elif layer_id == "osm_overpass":
            entry = layer_usage.setdefault(
                layer_id,
                {
                    "name": "OpenStreetMap ベクターデータ（河川・海岸線・行政界）",
                    "layer": "osm_overpass",
                    "url": "https://www.openstreetmap.org/copyright",
                    "license": "ODbL (© OpenStreetMap contributors)",
                    "local_path": local_path,
                    "retrieved_at": retrieved_today,
                    "scene_ids": [],
                    "notes": note or "Overpass API vector centerline/boundary",
                },
            )
        elif layer_id == "gsi_vector_tile":
            entry = layer_usage.setdefault(
                layer_id,
                {
                    "name": "国土地理院 河川中心線ベクトルタイル（experimental_rvrcl）",
                    "layer": "gsi_vector_tile",
                    "url": "https://maps.gsi.go.jp/development/ichiran.html",
                    "license": "国土地理院コンテンツ利用規約（出典明記で商用利用可）",
                    "local_path": local_path,
                    "retrieved_at": retrieved_today,
                    "scene_ids": [],
                    "notes": note or "GSI river centerline vector tile",
                },
            )
        elif layer_id == "gsi_coastline":
            entry = layer_usage.setdefault(
                layer_id,
                {
                    "name": "国土地理院 最適化ベクトルタイル（海岸線 / experimental_bvmap coastline）",
                    "layer": "gsi_coastline",
                    "url": "https://maps.gsi.go.jp/development/vt.html",
                    "license": "国土地理院コンテンツ利用規約（出典明記で商用利用可）",
                    "local_path": local_path,
                    "retrieved_at": retrieved_today,
                    "scene_ids": [],
                    "notes": note or "High-detail coastline (z14) traced along the script waypoints",
                },
            )
        elif layer_id == "viirs_black_marble":
            entry = layer_usage.setdefault(
                layer_id,
                {
                    "name": "NASA VIIRS Black Marble（夜間光衛星タイル）",
                    "layer": "viirs_black_marble",
                    "url": "https://earthdata.nasa.gov/gibs",
                    "license": "Public Domain (NASA EOSDIS GIBS)",
                    "local_path": local_path,
                    "retrieved_at": retrieved_today,
                    "scene_ids": [],
                    "notes": note or "VIIRS Black Marble nighttime lights backdrop",
                },
            )
        elif layer_id == "census_city_lights":
            entry = layer_usage.setdefault(
                layer_id,
                {
                    "name": "総務省統計局 国勢調査 都市人口分布データ（夜景可視化ベース）",
                    "layer": "census_city_lights",
                    "url": "https://www.stat.go.jp/data/kokusei/2020/index.html",
                    "license": "政府標準利用規約（出典明記で商用利用可）",
                    "local_path": local_path,
                    "retrieved_at": retrieved_today,
                    "scene_ids": [],
                    "notes": note or "2020 Census city population-weighted night radiance",
                },
            )
        elif layer_id == "natural_earth_japan":
            entry = layer_usage.setdefault(
                layer_id,
                {
                    "name": "都道府県境界・日本地図ポリゴン（Natural Earth / Public Domain）",
                    "layer": "natural_earth_japan",
                    "url": "https://www.naturalearthdata.com/",
                    "license": "Public Domain",
                    "local_path": local_path,
                    "retrieved_at": retrieved_today,
                    "scene_ids": [],
                    "notes": note or "47-prefecture simplified boundaries",
                },
            )
        elif layer_id == "mlit_n03":
            entry = layer_usage.setdefault(
                layer_id,
                {
                    "name": "国土数値情報 行政区域データ（国土交通省）",
                    "layer": "mlit_n03",
                    "url": "https://nlftp.mlit.go.jp/ksj/",
                    "license": "政府標準利用規約（出典明記で商用利用可）",
                    "local_path": local_path,
                    "retrieved_at": retrieved_today,
                    "scene_ids": [],
                    "notes": note or "Municipality administrative boundary polygons",
                },
            )
        elif layer_id == "osm_nominatim":
            entry = layer_usage.setdefault(
                layer_id,
                {
                    "name": "OpenStreetMap Nominatim 行政区域ポリゴン",
                    "layer": "osm_nominatim",
                    "url": "https://www.openstreetmap.org/copyright",
                    "license": "ODbL (© OpenStreetMap contributors)",
                    "local_path": local_path,
                    "retrieved_at": retrieved_today,
                    "scene_ids": [],
                    "notes": note or "Administrative boundary GeoJSON",
                },
            )
        else:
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

    mosaic_cache: dict[tuple[str, float, float, int, int, int], tuple[str, int]] = {}

    def _fetch_layer_mosaic_once(
        layer_id: str,
        v_lat: float,
        v_lon: float,
        v_zoom: int,
        m_w: int = width,
        m_h: int = height,
        min_cov: float = 0.05,
        bg_rgba: tuple[int, int, int, int] = (18, 42, 82, 255),
    ) -> tuple[str, int]:
        if layer_id == "none":
            return "", v_zoom
        spec = get_layer_spec(gsi_config, layer_id)
        eff_z = clamp_zoom_for_layer(v_zoom, spec)
        cache_key = (layer_id, round(v_lat, 5), round(v_lon, 5), eff_z, m_w, m_h)
        if cache_key in mosaic_cache:
            return mosaic_cache[cache_key]
        if not enable_network_fetch:
            return "", eff_z
        safe_lat = f"{v_lat:.5f}".replace("-", "m").replace(".", "_")
        safe_lon = f"{v_lon:.5f}".replace("-", "m").replace(".", "_")
        size_tag = "" if (m_w == width and m_h == height) else f"_{m_w}x{m_h}"
        out_name = f"gsi_{layer_id}_z{eff_z}_{safe_lat}_{safe_lon}{size_tag}.png"
        out_path = maps_dir / out_name
        if out_path.exists() and out_path.stat().st_size > 0:
            rel = f"04_assets/maps/{out_name}"
            mosaic_cache[cache_key] = (rel, eff_z)
            return rel, eff_z

        layer_tpl = str(spec.get("url_template") or tile_url_template)
        ok, _ = fetch_gsi_tile_mosaic(
            center_lat=v_lat,
            center_lon=v_lon,
            zoom=eff_z,
            layer=layer_id,
            tile_url_template=layer_tpl,
            output_path=out_path,
            width=m_w,
            height=m_h,
            timeout_sec=timeout_sec,
            ext=str(spec.get("ext", "png")),
            tile_cache_dir=tile_cache_dir,
            min_coverage_ratio=min_cov,
            background_rgba=bg_rgba,
        )
        rel = f"04_assets/maps/{out_name}" if ok else ""
        mosaic_cache[cache_key] = (rel, eff_z)
        return rel, eff_z

    def _fetch_hydro_composite_once(
        v_lat: float,
        v_lon: float,
        v_zoom: int,
    ) -> tuple[str, int, list[str]]:
        hill_spec = get_layer_spec(gsi_config, "hillshademap")
        pale_spec = get_layer_spec(gsi_config, "pale")
        eff_z = min(
            clamp_zoom_for_layer(v_zoom, hill_spec),
            clamp_zoom_for_layer(v_zoom, pale_spec),
        )
        cache_key = ("shaded_relief_hydro", round(v_lat, 5), round(v_lon, 5), eff_z, width, height)
        if cache_key in mosaic_cache:
            cached_rel, cached_z = mosaic_cache[cache_key]
            return cached_rel, cached_z, (["hillshademap", "pale"] if cached_rel else [])
        if not enable_network_fetch:
            return "", eff_z, []

        safe_lat = f"{v_lat:.5f}".replace("-", "m").replace(".", "_")
        safe_lon = f"{v_lon:.5f}".replace("-", "m").replace(".", "_")
        out_name = f"gsi_shaded_relief_hydro_z{eff_z}_{safe_lat}_{safe_lon}.png"
        out_path = maps_dir / out_name
        if out_path.exists() and out_path.stat().st_size > 0:
            rel = f"04_assets/maps/{out_name}"
            mosaic_cache[cache_key] = (rel, eff_z)
            return rel, eff_z, ["hillshademap", "pale"]

        ok, used_layers = build_shaded_relief_hydro_mosaic(
            center_lat=v_lat,
            center_lon=v_lon,
            zoom=eff_z,
            gsi_config=gsi_config,
            tile_cache_dir=tile_cache_dir,
            output_path=out_path,
            width=width,
            height=height,
            timeout_sec=timeout_sec,
        )
        rel = f"04_assets/maps/{out_name}" if ok else ""
        mosaic_cache[cache_key] = (rel, eff_z)
        return rel, eff_z, used_layers

    # Global fallback relief backdrop
    global_backdrop_rel, global_eff_z = _fetch_layer_mosaic_once(default_layer, center_lat, center_lon, zoom)
    if global_backdrop_rel:
        _record_layer_use(
            default_layer,
            "global",
            global_backdrop_rel,
            f"zoom={global_eff_z}, center=({center_lat}, {center_lon})",
        )

    def _matches_global_view(v_lat: float, v_lon: float, eff_z: int) -> bool:
        return (
            abs(v_lat - center_lat) < 1e-3
            and abs(v_lon - center_lon) < 1e-3
            and eff_z == global_eff_z
        )

    target_place = str(script_data.get("target_place") or "")
    verification_totals = {
        "total_markers": 0,
        "snapped_count": 0,
        "warnings": [],
    }
    coastline_reports: list[dict[str, Any]] = []

    scenes_geo: dict[str, Any] = {}
    for scene in script_data.get("scenes", []):
        scene_id = scene["scene_id"]
        vspec = scene.get("visual_spec", {})
        vtype = scene.get("visual_type", "map_elevation")
        map_style = _resolve_scene_map_style(scene, default_layer)
        map_view = _resolve_scene_view(scene, center)
        earth_min_zoom = 10
        if vtype == "earth_3d":
            # The LLM often centres a two-city 3D shot on their midpoint (Osaka + Yokohama ->
            # Aichi); the z10 texture then shows neither. Refit so every subject stays on screen.
            fit = fit_earth_3d_view(earth_3d_subject_points(vspec), map_view, gsi_config)
            if fit["refit"]:
                map_view = {**map_view, "lat": fit["lat"], "lon": fit["lon"], "zoom": fit["zoom"]}
                verification_totals["warnings"].extend(f"{scene_id}: {n}" for n in fit["notes"])
            earth_min_zoom = int(fit["min_zoom"])
        v_lat = map_view["lat"]
        v_lon = map_view["lon"]
        v_zoom = map_view["zoom"]

        # 1. Resolve backdrop & exact effective tile zoom (`eff_z`) FIRST
        gsi_layer = STYLE_TO_GSI_LAYER.get(map_style, default_layer)
        backdrop_rel = ""
        backdrop_credit = ""
        eff_z = v_zoom
        night_lights_out: dict[str, Any] | None = None
        compare_before_path = ""
        compare_before_label = "1960〜70年代"
        compare_after_path = ""
        compare_after_label = "現在（最新空中写真）"

        if vtype == "map_choropleth" or map_style == "choropleth_grid":
            backdrop_rel = ""
            backdrop_credit = "地図: Natural Earth / 都道府県境界データをもとに作成"
            eff_z = v_zoom
        elif vtype == "map_night_lights" or map_style == "night_lights":
            eff_z = v_zoom
            night_spec = vspec.get("night_lights") if isinstance(vspec.get("night_lights"), dict) else {}
            use_viirs = bool(night_spec.get("use_viirs_backdrop", True))
            viirs_rel = ""
            viirs_path: Path | None = None
            if enable_network_fetch and use_viirs and v_zoom <= 8:
                viirs_rel, _ = _fetch_layer_mosaic_once(
                    "viirs_black_marble",
                    v_lat,
                    v_lon,
                    v_zoom,
                    min_cov=0.01,
                    bg_rgba=(4, 7, 14, 255),
                )
                if viirs_rel:
                    viirs_path = assets_dir.parent / viirs_rel

            nl_name = f"nightlights_{scene_id}.png"
            nl_path = maps_dir / nl_name
            build_night_light_texture(
                center_lat=v_lat,
                center_lon=v_lon,
                zoom=eff_z,
                width=width,
                height=height,
                output_path=nl_path,
                viirs_backdrop_path=viirs_path,
                highlight_prefectures=night_spec.get("highlight_prefectures"),
                dim_non_highlighted=bool(night_spec.get("dim_non_highlighted", False)),
            )
            backdrop_rel = f"04_assets/maps/{nl_name}"
            if viirs_path is not None:
                backdrop_credit = "夜間光: NASA GIBS VIIRS Black Marble / 人口: 総務省統計局 国勢調査 / 境界: Natural Earth"
                _record_layer_use("viirs_black_marble", scene_id, viirs_rel or backdrop_rel, "VIIRS Black Marble mosaic")
            else:
                backdrop_credit = "夜間光イメージ: 総務省統計局 国勢調査 都市人口データをもとに作成 / 境界: Natural Earth"
            _record_layer_use("census_city_lights", scene_id, backdrop_rel, "Census city population night-light texture")
            _record_layer_use("natural_earth_japan", scene_id, "04_assets/map_data.json", "Night-light prefecture boundaries")

            night_lights_out = build_night_light_scene_data(
                night_spec=night_spec,
                center_lat=v_lat,
                center_lon=v_lon,
                zoom=eff_z,
                width=width,
                height=height,
                texture_rel_path=backdrop_rel,
                used_viirs=viirs_path is not None,
            )
        elif vtype == "earth_3d":
            eff_z = resolve_earth_3d_zoom(v_zoom, gsi_config, min_zoom=earth_min_zoom)
        elif vtype == "map_historical_compare":
            raw_cmp_z = min(max(v_zoom, 11), 15)
            after_rel, after_eff_z = _fetch_layer_mosaic_once("seamlessphoto", v_lat, v_lon, raw_cmp_z, min_cov=0.1)
            eff_z = after_eff_z
            before_rel, _ = _fetch_layer_mosaic_once("ort_old10", v_lat, v_lon, eff_z, min_cov=0.25)
            if before_rel:
                compare_before_path = before_rel
                compare_before_label = "1961〜1969年 空中写真"
                _record_layer_use("ort_old10", scene_id, before_rel)
            else:
                before_gazo, _ = _fetch_layer_mosaic_once("gazo1", v_lat, v_lon, eff_z, min_cov=0.25)
                if before_gazo:
                    compare_before_path = before_gazo
                    compare_before_label = "1974〜1978年 国土画像情報"
                    _record_layer_use("gazo1", scene_id, before_gazo)
                else:
                    compare_before_path, _ = _fetch_layer_mosaic_once("pale", v_lat, v_lon, eff_z)
                    compare_before_label = "地形・街区ベース（淡色地図）"
                    if compare_before_path:
                        _record_layer_use("pale", scene_id, compare_before_path)

            if after_rel:
                compare_after_path = after_rel
                _record_layer_use("seamlessphoto", scene_id, after_rel)
                backdrop_credit = "衛星・空中写真: 国土地理院 地理院タイル"
            elif _matches_global_view(v_lat, v_lon, eff_z):
                compare_after_path = global_backdrop_rel
        else:
            if gsi_layer == "shaded_relief_hydro":
                backdrop_rel, eff_z, used_hydro = _fetch_hydro_composite_once(v_lat, v_lon, v_zoom)
                if backdrop_rel:
                    backdrop_credit = "地図: 国土地理院 地理院タイル（陰影起伏図・淡色地図）"
                    for ul in used_hydro:
                        _record_layer_use(ul, scene_id, backdrop_rel, "Shaded relief hydrology composite")
            else:
                bg_rgba = (10, 24, 52, 255) if gsi_layer == "esri_imagery" else (18, 42, 82, 255)
                backdrop_rel, eff_z = _fetch_layer_mosaic_once(
                    gsi_layer, v_lat, v_lon, v_zoom, bg_rgba=bg_rgba
                )
                if not backdrop_rel and gsi_layer == "esri_imagery":
                    backdrop_rel, eff_z = _fetch_layer_mosaic_once(
                        "seamlessphoto", v_lat, v_lon, v_zoom, bg_rgba=bg_rgba
                    )
                    if backdrop_rel:
                        gsi_layer = "seamlessphoto"
                if not backdrop_rel and gsi_layer not in {"pale", "none"}:
                    fallback_layer = (
                        "pale"
                        if gsi_layer in {"ort_old10", "gazo1", "seamlessphoto", "esri_imagery", "shaded_relief_hydro"}
                        else default_layer
                    )
                    backdrop_rel, eff_z = _fetch_layer_mosaic_once(fallback_layer, v_lat, v_lon, v_zoom)
                    if backdrop_rel:
                        gsi_layer = fallback_layer
                if backdrop_rel:
                    spec = get_layer_spec(gsi_config, gsi_layer)
                    if gsi_layer == "esri_imagery":
                        backdrop_credit = "衛星画像: Esri, Maxar, Earthstar Geographics"
                    else:
                        backdrop_credit = f"地図: 国土地理院 地理院タイル（{spec.get('label', gsi_layer)}）"
                    _record_layer_use(gsi_layer, scene_id, backdrop_rel)
                else:
                    # Clamp eff_z to target layer spec even offline so projections stay deterministic
                    if gsi_layer not in {"none", "shaded_relief_hydro"}:
                        eff_z = clamp_zoom_for_layer(v_zoom, get_layer_spec(gsi_config, gsi_layer))

        view_key = f"{v_lat:.4f}_{v_lon:.4f}_{eff_z}"
        view_bbox = canvas_bbox_latlon(v_lat, v_lon, eff_z, width, height, pad_px=140.0)

        # 2. Verify, snap if needed, and project markers using exact `eff_z`
        markers, mk_diag = verify_scene_markers(
            vspec.get("markers", []),
            scene_id=scene_id,
            view_lat=v_lat,
            view_lon=v_lon,
            eff_z=eff_z,
            target_place=target_place,
            gsi_config=gsi_config,
            tile_cache_dir=tile_cache_dir,
            vector_cache_dir=vector_cache_dir,
            enable_network=enable_network_fetch,
            width=width,
            height=height,
        )
        verification_totals["total_markers"] += mk_diag["marker_count"]
        verification_totals["snapped_count"] += mk_diag["snapped_count"]
        verification_totals["warnings"].extend(mk_diag["warnings"])

        # 3. Resolve & project routes using exact `eff_z` + Douglas-Peucker simplification
        # Coastline lines are ONLY emitted when explicitly requested via map_overlay.show_coastline_highlight.
        map_overlay_raw = vspec.get("map_overlay") if isinstance(vspec.get("map_overlay"), dict) else {}
        show_coastline_highlight = bool(map_overlay_raw.get("show_coastline_highlight", False))
        routes = []
        coast_checks: list[tuple[dict[str, Any], list[list[dict[str, float]]], str]] = []
        simp_eps = 1.5 if eff_z >= 10 else 2.0
        stroke_scale = round(max(0.75, min(1.5, eff_z / 10.0)), 2)

        for rt in vspec.get("routes", []):
            if str(rt.get("kind", "")) == "coastline" and not show_coastline_highlight:
                continue
            polylines_ll, geom_src = resolve_route_geometry(
                rt,
                view_bbox,
                eff_z,
                enable_network=enable_network_fetch,
                cache_dir=vector_cache_dir,
                timeout_sec=timeout_sec,
            )
            if geom_src in {"osm_overpass", "gsi_vector_tile", "natural_earth_japan"}:
                _record_layer_use(geom_src, scene_id, "04_assets/map_data.json", f"Route: {rt.get('label', '')}")
            elif geom_src.startswith("gsi_coastline"):
                _record_layer_use("gsi_coastline", scene_id, "04_assets/map_data.json", f"Coastline: {rt.get('label', '')}")

            is_coast = str(rt.get("kind", "")) == "coastline"
            projected_polys: list[list[dict[str, float]]] = []
            for poly_ll in polylines_ll:
                raw_pts = []
                for lat_val, lon_val in poly_ll:
                    px, py = project_to_canvas(lat_val, lon_val, v_lat, v_lon, eff_z, width, height)
                    raw_pts.append({"lat": round(lat_val, 6), "lon": round(lon_val, 6), "x": px, "y": py})
                if is_coast:
                    # Keep sub-pixel detail at close zooms (the exact shape is the point), but drop
                    # rock/breakwater hairs below the backdrop's own generalisation at wide zooms.
                    from src.assets.coastline_tracer import despike_pixels

                    raw_pts = despike_pixels(raw_pts, max_spike_px=4.0 if eff_z >= 13 else 9.0)
                    simp_pts = douglas_peucker_pixels(raw_pts, epsilon_px=0.5 if eff_z >= 12 else 0.9)
                    if len(simp_pts) >= 2 and sum(
                        math.hypot(b["x"] - a["x"], b["y"] - a["y"]) for a, b in zip(simp_pts, simp_pts[1:])
                    ) < 12.0:
                        simp_pts = []  # sub-12px crumbs (piers, rocks) only add noise
                else:
                    simp_pts = douglas_peucker_pixels(raw_pts, epsilon_px=simp_eps)
                if len(simp_pts) >= 2:
                    projected_polys.append(simp_pts)

            if is_coast and (not projected_polys or geom_src == "waypoints_fallback"):
                verification_totals["warnings"].append(
                    f"{scene_id} coastline '{rt.get('label', '')}': no coastline data along the waypoints; line omitted "
                    "(check that the waypoints lie on the shore)"
                )
                continue
            if not projected_polys:
                # Fallback to raw waypoints if everything filtered out
                raw_pts = []
                for wp in rt.get("waypoints", []):
                    px, py = project_to_canvas(float(wp["lat"]), float(wp["lon"]), v_lat, v_lon, eff_z, width, height)
                    raw_pts.append({"lat": float(wp["lat"]), "lon": float(wp["lon"]), "x": px, "y": py})
                if raw_pts:
                    projected_polys.append(raw_pts)

            primary_pts = projected_polys[0] if projected_polys else []
            route_entry: dict[str, Any] = {
                "label": rt["label"],
                "kind": rt["kind"],
                "mode_label": rt.get("mode_label", ""),
                "points": primary_pts,
                "geometry_source": geom_src,
                "stroke_scale": stroke_scale,
            }
            if len(projected_polys) > 1:
                route_entry["sub_paths"] = projected_polys[1:]
            if "curved" in rt:
                route_entry["curved"] = bool(rt["curved"])
            if "highlight_band" in rt:
                route_entry["highlight_band"] = bool(rt["highlight_band"])
            if is_coast:
                coast_checks.append((rt, projected_polys, geom_src))
            routes.append(route_entry)

        # 4. Secondary tributary network for hydrological maps
        tributaries: list[list[list[float]]] = []
        if vtype == "map_hydrology" and enable_network_fetch:
            raw_tribs = fetch_gsi_tributaries(
                view_bbox,
                eff_z,
                cache_dir=vector_cache_dir,
                timeout_sec=timeout_sec,
            )
            trib_src = "gsi_vector_tile"
            if not raw_tribs:
                raw_tribs = fetch_overpass_feature(
                    "tributary",
                    "",
                    view_bbox,
                    cache_dir=vector_cache_dir,
                    timeout_sec=timeout_sec,
                )
                trib_src = "osm_overpass"
            if raw_tribs:
                _record_layer_use(trib_src, scene_id, "04_assets/map_data.json", "Hydrology tributaries")
                for trib in raw_tribs[:36]:
                    xy_pts = [
                        project_to_canvas(lat_v, lon_v, v_lat, v_lon, eff_z, width, height)
                        for lat_v, lon_v in trib
                    ]
                    simp_xy = douglas_peucker_xy(xy_pts, epsilon_px=1.8)
                    if len(simp_xy) >= 2:
                        span_px = sum(
                            ((simp_xy[i + 1][0] - simp_xy[i][0]) ** 2 + (simp_xy[i + 1][1] - simp_xy[i][1]) ** 2) ** 0.5
                            for i in range(len(simp_xy) - 1)
                        )
                        if span_px >= 42.0:
                            tributaries.append([[round(px, 2), round(py, 2)] for px, py in simp_xy])

        # 5. Map overlay extensions (regions, info_cards, choropleth)
        map_overlay = vspec.get("map_overlay") if isinstance(vspec.get("map_overlay"), dict) else {}
        regions: list[dict[str, Any]] = []
        for reg in map_overlay.get("highlight_regions", []) or []:
            reg_name = str(reg.get("name") or "").strip()
            if not reg_name:
                continue
            pref_hint = str(reg.get("prefecture") or "").strip()
            muni_code = str(reg.get("municipality_code") or "").strip()
            req_admin_level = str(reg.get("admin_level") or "auto").strip()
            parsed_reg = parse_japanese_admin_name(reg_name, prefecture_hint=pref_hint)
            eff_admin_level = (
                req_admin_level
                if req_admin_level in {"prefecture", "municipality"}
                else (parsed_reg["admin_level"] if parsed_reg["admin_level"] in {"prefecture", "municipality"} else "auto")
            )

            fb_center: tuple[float, float] | None = None
            if reg.get("lat") is not None and reg.get("lon") is not None:
                fb_center = (float(reg["lat"]), float(reg["lon"]))
            else:
                muni_clean = parsed_reg["municipality"] or parsed_reg["clean"]
                for mk in markers:
                    mk_name = str(mk.get("name") or "")
                    if muni_clean and (muni_clean in mk_name or mk_name in muni_clean):
                        fb_center = (float(mk["lat"]), float(mk["lon"]))
                        break
                if fb_center is None and muni_clean:
                    city_hit = lookup_city(muni_clean)
                    if city_hit is not None:
                        fb_center = (float(city_hit["lat"]), float(city_hit["lon"]))

            polys_ll, reg_src = resolve_region_polygons(
                reg_name,
                view_bbox,
                enable_network=enable_network_fetch,
                cache_dir=vector_cache_dir,
                timeout_sec=timeout_sec,
                prefecture_hint=pref_hint,
                municipality_code=muni_code,
                admin_level=eff_admin_level,
                n03_dir=n03_dir,
                n03_url_template=n03_url_template,
                allow_approximate_fallback=True,
                fallback_center=fb_center,
                fallback_radius_km=reg.get("fallback_radius_km"),
            )
            if reg_src in {"natural_earth_japan", "osm_overpass", "mlit_n03", "osm_nominatim"}:
                _record_layer_use(reg_src, scene_id, "04_assets/map_data.json", f"Region: {reg_name}")
            proj_rings: list[list[list[float]]] = []
            for ring in polys_ll:
                xy_ring = [
                    project_to_canvas(lat_v, lon_v, v_lat, v_lon, eff_z, width, height)
                    for lat_v, lon_v in ring
                ]
                simp_ring = douglas_peucker_xy(xy_ring, epsilon_px=1.2)
                if len(simp_ring) >= 4:
                    proj_rings.append([[round(px, 2), round(py, 2)] for px, py in simp_ring])
            if proj_rings:
                largest_ring = max(proj_rings, key=len)
                rcx = round(sum(pt[0] for pt in largest_ring) / len(largest_ring), 2)
                rcy = round(sum(pt[1] for pt in largest_ring) / len(largest_ring), 2)
                reg_out: dict[str, Any] = {
                    "name": reg_name,
                    "admin_level": eff_admin_level,
                    "geometry_source": reg_src,
                    "is_approximate": reg_src == "approximate_fallback",
                    "label": str(reg.get("label") or reg_name).strip(),
                    "show_label": bool(reg.get("show_label", False)),
                    "centroid_x": rcx,
                    "centroid_y": rcy,
                    "style": reg.get("style", "coral_contour"),
                    "fill_color": reg.get("fill_color", ""),
                    "stroke_color": reg.get("stroke_color", ""),
                    "polygons": proj_rings,
                }
                regions.append(reg_out)

        info_cards: list[dict[str, Any]] = []
        for card in map_overlay.get("info_cards", []) or []:
            c_lat = card.get("lat")
            c_lon = card.get("lon")
            pref_name = str(card.get("prefecture") or "").strip()
            if (c_lat is None or c_lon is None) and pref_name:
                pref_rec = get_prefecture_record(pref_name)
                if pref_rec:
                    c_lat, c_lon = pref_rec["centroid"]
            card_out: dict[str, Any] = {
                "title": str(card.get("title") or ""),
                "stat_value": str(card.get("stat_value") or ""),
                "subtext": str(card.get("subtext") or ""),
                "accent_color": str(card.get("accent_color") or "orange"),
                "side": str(card.get("side") or "auto"),
            }
            if c_lat is not None and c_lon is not None:
                cx, cy = project_to_canvas(float(c_lat), float(c_lon), v_lat, v_lon, eff_z, width, height)
                card_out["lat"] = float(c_lat)
                card_out["lon"] = float(c_lon)
                card_out["x"] = cx
                card_out["y"] = cy
            info_cards.append(card_out)

        choropleth_out: dict[str, Any] | None = None
        if vtype == "map_choropleth" or isinstance(map_overlay.get("choropleth_data"), dict):
            choro_spec = map_overlay.get("choropleth_data") if isinstance(map_overlay.get("choropleth_data"), dict) else {}
            raw_items = choro_spec.get("items") or []
            by_pref: dict[str, dict[str, Any]] = {}
            all_values: list[float] = []
            for item in raw_items:
                p_name = normalize_prefecture_name(str(item.get("prefecture") or ""))
                if not p_name:
                    continue
                val = float(item.get("value", 0))
                all_values.append(val)
                by_pref[p_name] = {
                    "prefecture": p_name,
                    "value": val,
                    "rank": item.get("rank"),
                    "note": str(item.get("note") or ""),
                    "highlight": bool(item.get("highlight", False)),
                    "side": str(item.get("side") or "auto"),
                }

            raw_scope = str(choro_spec.get("scope") or "")
            raw_reg_name = str(choro_spec.get("region_name") or "")
            raw_focus = [str(p) for p in (choro_spec.get("focus_prefectures") or []) if str(p).strip()]
            show_context = bool(choro_spec.get("show_context_prefectures", True))
            req_okinawa = choro_spec.get("show_okinawa_inset")
            eff_scope, focus_set, default_scope_label, eff_okinawa = resolve_choropleth_scope(
                scope=raw_scope,
                region_name=raw_reg_name,
                focus_prefectures=raw_focus,
                show_okinawa_inset=req_okinawa if isinstance(req_okinawa, bool) else None,
            )
            scope_label = str(choro_spec.get("scope_label") or "").strip() or (
                default_scope_label if eff_scope != "japan" else ""
            )

            pref_geoms = project_prefectures_for_choropleth(
                width,
                height,
                scope=eff_scope,
                region_name=raw_reg_name,
                focus_prefectures=raw_focus,
                show_context_prefectures=show_context,
                show_okinawa_inset=eff_okinawa,
            )
            _record_layer_use(
                "natural_earth_japan",
                scene_id,
                "04_assets/map_data.json",
                f"Choropleth ({eff_scope}: {scope_label or '全国'})",
            )
            merged_prefs: list[dict[str, Any]] = []
            in_scope_values: list[float] = []
            for pg in pref_geoms:
                matched = by_pref.get(pg["name"])
                is_in_scope = bool(pg.get("in_scope", True))
                if matched and is_in_scope:
                    in_scope_values.append(matched["value"])
                merged_prefs.append(
                    {
                        **pg,
                        "value": matched["value"] if (matched and is_in_scope) else None,
                        "rank": matched["rank"] if (matched and is_in_scope) else None,
                        "note": matched["note"] if (matched and is_in_scope) else "",
                        "highlight": matched["highlight"] if (matched and is_in_scope) else False,
                        "side": matched["side"] if (matched and is_in_scope) else "auto",
                    }
                )
            range_vals = in_scope_values if in_scope_values else all_values
            min_v = min(range_vals) if range_vals else 0.0
            max_v = max(range_vals) if range_vals else 100.0
            choropleth_out = {
                "unit": str(choro_spec.get("unit") or ""),
                "value_label": str(choro_spec.get("value_label") or ""),
                "min_value": min_v,
                "max_value": max_v,
                "scope": eff_scope,
                "region_name": raw_reg_name,
                "scope_label": scope_label,
                "focus_prefectures": sorted(focus_set),
                "show_okinawa_inset": eff_okinawa,
                "map_bounds": compute_projected_choropleth_bounds(merged_prefs),
                "prefectures": merged_prefs,
            }

        # 7. Google Earth-style 3D assets
        earth_texture_path = ""
        earth_texture_size = 2560
        earth_kml_path = ""
        earth_video_path = ""
        if vtype == "earth_3d":
            kml_out = earth_dir / f"{scene_id}.kml"
            generate_google_earth_kml(
                scene_id=scene_id,
                title=vspec.get("headline") or scene.get("chapter_title") or scene_id,
                target_lat=v_lat,
                target_lon=v_lon,
                zoom=eff_z,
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
                zoom=eff_z,
                gsi_config=gsi_config,
                tile_cache_dir=tile_cache_dir,
                output_path=tex_path,
                enable_network_fetch=enable_network_fetch,
                timeout_sec=timeout_sec,
                size=earth_texture_size,
                min_zoom=earth_min_zoom,
            )
            if ok_tex:
                earth_texture_path = f"04_assets/maps/{tex_name}"
                for ul in used_tex_layers:
                    _record_layer_use(ul, scene_id, earth_texture_path, "3D Earth texture blend")
            elif tex_path.exists() and tex_path.stat().st_size > 0:
                earth_texture_path = f"04_assets/maps/{tex_name}"
            else:
                if _matches_global_view(v_lat, v_lon, eff_z):
                    backdrop_rel = global_backdrop_rel

        # 8. Real GSI DEM elevation profile
        elevation_profile: dict[str, Any] | None = None
        if vtype == "terrain_profile":
            if routes and len(routes[0]["points"]) >= 2:
                p_start = routes[0]["points"][0]
                p_end = routes[0]["points"][-1]
                s_lat, s_lon = float(p_start["lat"]), float(p_start["lon"])
                e_lat, e_lon = float(p_end["lat"]), float(p_end["lon"])
                start_label, end_label = resolve_profile_endpoint_labels(
                    s_lat, s_lon, e_lat, e_lon, route=routes[0], markers=markers
                )
            elif len(markers) >= 2:
                s_lat, s_lon = float(markers[0]["lat"]), float(markers[0]["lon"])
                e_lat, e_lon = float(markers[1]["lat"]), float(markers[1]["lon"])
                start_label, end_label = markers[0]["name"], markers[1]["name"]
            else:
                s_lat, s_lon = v_lat - 0.08, v_lon - 0.12
                e_lat, e_lon = v_lat + 0.08, v_lon + 0.12
                start_label, end_label = _compass_pair(s_lat, s_lon, e_lat, e_lon)

            elevation_profile = extract_elevation_profile(
                start_lat=s_lat,
                start_lon=s_lon,
                end_lat=e_lat,
                end_lon=e_lon,
                zoom=eff_z,
                gsi_config=gsi_config,
                tile_cache_dir=tile_cache_dir,
                enable_network_fetch=enable_network_fetch,
                timeout_sec=timeout_sec,
            )
            elevation_profile["start_label"] = start_label
            elevation_profile["end_label"] = end_label
            if elevation_profile.get("is_real_dem"):
                _record_layer_use("dem_png", scene_id, "04_assets/map_data.json", "標高断面サンプリング")

        safe_backdrop = backdrop_rel
        if not safe_backdrop and vtype not in {"map_choropleth", "earth_3d"} and map_style != "choropleth_grid":
            if _matches_global_view(v_lat, v_lon, eff_z):
                safe_backdrop = global_backdrop_rel

        # Coastline verification: scope vs. the waypoints and registration vs. the real backdrop.
        for rt, polys, geom_src in coast_checks:
            wps_px = [
                project_to_canvas(float(wp["lat"]), float(wp["lon"]), v_lat, v_lon, eff_z, width, height)
                for wp in rt.get("waypoints", [])
                if isinstance(wp, dict) and "lat" in wp and "lon" in wp
            ]
            backdrop_file = assets_dir.parent / safe_backdrop if safe_backdrop else None
            check = verify_coastline(polys, wps_px, backdrop=backdrop_file, width=width, height=height)
            check.update({"scene_id": scene_id, "label": rt.get("label", ""), "geometry_source": geom_src, "effective_zoom": eff_z})
            coastline_reports.append(check)
            for msg in check["warnings"]:
                verification_totals["warnings"].append(f"{scene_id} coastline '{rt.get('label', '')}': {msg}")

        smooth_land_polygons: list[list[list[float]]] = []
        if not safe_backdrop and vtype not in {"map_choropleth", "earth_3d", "map_night_lights"} and map_style != "choropleth_grid":
            smooth_land_polygons = _project_smooth_land_for_view(v_lat, v_lon, eff_z, width, height)

        scene_entry: dict[str, Any] = {
            "map_style": map_style,
            "map_view": map_view,
            "effective_zoom": eff_z,
            "view_key": view_key,
            "backdrop_path": "" if (vtype == "map_choropleth" or map_style == "choropleth_grid") else safe_backdrop,
            "backdrop_credit": backdrop_credit,
            "show_coastline_highlight": show_coastline_highlight,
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
        if smooth_land_polygons:
            scene_entry["smooth_land_polygons"] = smooth_land_polygons
        if earth_texture_path:
            scene_entry["earth_texture_size"] = earth_texture_size
            scene_entry["earth_texture_zoom"] = eff_z
        if tributaries:
            scene_entry["tributaries"] = tributaries
        if regions:
            scene_entry["regions"] = regions
        if info_cards:
            scene_entry["info_cards"] = info_cards
        if choropleth_out is not None:
            scene_entry["choropleth"] = choropleth_out
        if night_lights_out is not None:
            scene_entry["night_lights"] = night_lights_out
        if map_overlay.get("eyebrow"):
            scene_entry["eyebrow"] = str(map_overlay["eyebrow"])
        if map_overlay.get("banner_text"):
            scene_entry["banner_text"] = str(map_overlay["banner_text"])

        scenes_geo[scene_id] = scene_entry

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
        "verification": {
            "total_markers": verification_totals["total_markers"],
            "snapped_count": verification_totals["snapped_count"],
            "warning_count": len(verification_totals["warnings"]),
            "warnings": verification_totals["warnings"],
        },
    }
    if coastline_reports:
        from src.file_lock import atomic_write_text
        import json as _json

        atomic_write_text(
            assets_dir / "coastline_check.json",
            _json.dumps({"scenes": coastline_reports}, ensure_ascii=False, indent=2),
        )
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
