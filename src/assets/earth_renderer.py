"""Google Earth-style 3D terrain textures, KML tour export, and GSI DEM elevation profiles."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from PIL import Image

from src.assets.gsi_tiles import (
    clamp_zoom_for_layer,
    fetch_gsi_tile_cached,
    fetch_gsi_tile_mosaic,
    get_layer_spec,
)
from src.assets.japan_geo import latlon_to_world_pixel


def decode_gsi_dem_rgb(r: int, g: int, b: int) -> float | None:
    """Decode a GSI DEM PNG RGB pixel into elevation in meters (or None for NoData)."""
    x = (int(r) << 16) + (int(g) << 8) + int(b)
    if x == 8388608:  # 2**23 -> invalid / sea NoData
        return None
    if x > 8388608:
        return round((x - 16777216) * 0.01, 2)
    return round(x * 0.01, 2)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance between two WGS84 coordinates in kilometers."""
    r_km = 6371.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return r_km * (2.0 * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a))))


def extract_elevation_profile(
    start_lat: float,
    start_lon: float,
    end_lat: float,
    end_lon: float,
    zoom: int,
    gsi_config: dict[str, Any],
    tile_cache_dir: Path | None,
    enable_network_fetch: bool = True,
    timeout_sec: int = 15,
    samples: int = 48,
) -> dict[str, Any]:
    """Sample real GSI DEM elevation along a line transect (or deterministic fallback offline)."""
    samples = max(8, samples)
    total_dist_km = max(0.1, haversine_km(start_lat, start_lon, end_lat, end_lon))
    dem_spec = get_layer_spec(gsi_config, "dem_png")
    dem_zoom = clamp_zoom_for_layer(zoom, dem_spec)
    tile_url_template = str(
        gsi_config.get("tile_url_template", "https://cyberjapandata.gsi.go.jp/xyz/{layer}/{z}/{x}/{y}.{ext}")
    )

    tile_cache_mem: dict[tuple[int, int], Image.Image | None] = {}
    points: list[dict[str, float]] = []
    valid_dem_hits = 0

    for i in range(samples):
        t = i / float(samples - 1)
        lat = start_lat + (end_lat - start_lat) * t
        lon = start_lon + (end_lon - start_lon) * t
        dist_km = round(total_dist_km * t, 2)
        elev_m: float | None = None

        if enable_network_fetch:
            wx, wy = latlon_to_world_pixel(lat, lon, dem_zoom)
            tx = int(wx // 256)
            ty = int(wy // 256)
            px_x = min(255, max(0, int(wx) % 256))
            px_y = min(255, max(0, int(wy) % 256))
            key = (tx, ty)
            if key not in tile_cache_mem:
                tile_cache_mem[key] = fetch_gsi_tile_cached(
                    layer="dem_png",
                    zoom=dem_zoom,
                    tx=tx,
                    ty=ty,
                    ext=str(dem_spec.get("ext", "png")),
                    tile_url_template=tile_url_template,
                    tile_cache_dir=tile_cache_dir,
                    timeout_sec=timeout_sec,
                )
            tile_img = tile_cache_mem[key]
            if tile_img is not None:
                r, g, b, _ = tile_img.getpixel((px_x, px_y))
                elev_m = decode_gsi_dem_rgb(r, g, b)
                if elev_m is not None:
                    valid_dem_hits += 1

        points.append(
            {
                "dist_km": dist_km,
                "elevation_m": 0.0 if elev_m is None else elev_m,
                "lat": round(lat, 5),
                "lon": round(lon, 5),
            }
        )

    is_real_dem = valid_dem_hits >= max(3, samples // 6)
    if not is_real_dem:
        # Clean deterministic schematic profile when offline or over open ocean
        for i, pt in enumerate(points):
            t = i / float(samples - 1)
            ridge = math.sin(t * math.pi) ** 1.3 * 180.0 + math.sin(t * 3.0 * math.pi) * 28.0
            pt["elevation_m"] = round(max(0.0, ridge), 1)

    elevs = [p["elevation_m"] for p in points]
    return {
        "total_dist_km": round(total_dist_km, 2),
        "dem_zoom": dem_zoom,
        "source": "国土地理院 標高タイル（DEM）" if is_real_dem else "地形断面（オフライン模式）",
        "is_real_dem": is_real_dem,
        "min_elevation_m": round(min(elevs), 1),
        "max_elevation_m": round(max(elevs), 1),
        "points": points,
    }


EARTH_3D_DETAIL_MIN_ZOOM = 10
EARTH_3D_MAX_ZOOM = 15


def earth_3d_wide_min_zoom(gsi_config: dict[str, Any]) -> int:
    """Lowest zoom an auto-fitted earth_3d scene may use (GSI seamlessphoto serves z2+)."""
    return max(2, min(EARTH_3D_DETAIL_MIN_ZOOM, int(gsi_config.get("earth_3d_min_zoom", 6))))


def resolve_earth_3d_zoom(zoom: int, gsi_config: dict[str, Any], *, min_zoom: int = EARTH_3D_DETAIL_MIN_ZOOM) -> int:
    """Resolve the exact clamped tile zoom shared by Earth3D texture generation and vector projection.

    Close-ups keep the z10 detail floor; `fit_earth_3d_view` passes a lower `min_zoom` when the
    scene's subjects (e.g. Osaka and Yokohama, 360 km apart) cannot share a z10 frame.
    """
    photo_spec = get_layer_spec(gsi_config, "seamlessphoto")
    floor = max(int(min_zoom), earth_3d_wide_min_zoom(gsi_config))
    base_zoom = min(max(int(zoom), floor), EARTH_3D_MAX_ZOOM)
    if base_zoom >= int(photo_spec.get("min_zoom", 8)):
        return clamp_zoom_for_layer(base_zoom, photo_spec)
    return min(base_zoom, int(photo_spec.get("max_zoom", 17)))


# Screen box where earth_3d subjects must stay visible (mirrors EARTH_3D_BOUNDS in Earth3DView.tsx).
EARTH_3D_VISIBLE_BOX = (84.0, 152.0, 1836.0, 838.0)


def earth_3d_camera_states(view: dict[str, Any], samples: int = 9) -> list[dict[str, float]]:
    """Sample the camera path of `computeEarth3DCamera` (remotion/src/utils/earthProjection.ts).

    Easing only changes *when* a state is reached, not which states occur, so sampling the
    linear parameter path covers every frame of the scene. Keep both in sync.
    """
    motion = str(view.get("camera_motion") or "fly_in")
    pitch = min(64.0, max(22.0, float(view.get("pitch", 50.0) or 50.0)))
    b0 = float(view.get("bearing_start", -18.0))
    b1 = float(view.get("bearing_end", 18.0))

    def lerp(a: float, b: float, t: float) -> float:
        return a + (b - a) * t

    n = max(2, samples)
    out: list[dict[str, float]] = []
    for i in range(n):
        t = i / (n - 1)
        if motion == "fly_in":
            st = {"tilt": lerp(18, pitch, t), "scale": lerp(1.02, 1.38, t), "pan_x": 0.0, "pan_y": lerp(10, 90, t), "bearing": lerp(b0, b1, t)}
        elif motion == "zoom_out":
            st = {"tilt": lerp(pitch, 18, t), "scale": lerp(1.36, 1.02, t), "pan_x": 0.0, "pan_y": lerp(90, 12, t), "bearing": lerp(b0, b1, t)}
        elif motion == "orbit":
            st = {"tilt": pitch, "scale": lerp(1.22, 1.28, t), "pan_x": 0.0, "pan_y": 72.0, "bearing": lerp(b0, b1, t)}
        elif motion == "pan":
            st = {"tilt": pitch, "scale": lerp(1.22, 1.26, t), "pan_x": lerp(36, -36, t), "pan_y": lerp(56, 68, t), "bearing": lerp(b0, b1, t)}
        elif motion == "static":
            st = {"tilt": pitch, "scale": 1.24, "pan_x": 0.0, "pan_y": 60.0, "bearing": b0}
        else:
            st = {"tilt": lerp(pitch - 6, pitch, t), "scale": lerp(1.14, 1.3, t), "pan_x": 0.0, "pan_y": lerp(46, 68, t), "bearing": lerp(b0, b1, t)}
        out.append(st)
    return out


def earth_3d_points_visible(
    points: list[tuple[float, float]],
    *,
    center_lat: float,
    center_lon: float,
    zoom: int,
    view: dict[str, Any],
    texture_size: int = 2560,
    box: tuple[float, float, float, float] = EARTH_3D_VISIBLE_BOX,
    margin_px: float = 40.0,
) -> bool:
    """True when every (lat, lon) stays inside `box` for the whole camera move."""
    from src.assets.japan_geo import project_to_canvas

    x0, y0, x1, y1 = box
    eff_scale_k = 2400.0 / float(texture_size)
    canvas = [project_to_canvas(lat, lon, center_lat, center_lon, zoom, 1920, 1080) for lat, lon in points]
    for st in earth_3d_camera_states(view):
        for cx, cy in canvas:
            sp = project_earth_3d_point_to_screen(
                cx,
                cy,
                tilt_deg=st["tilt"],
                bearing_deg=st["bearing"],
                scale=st["scale"] * eff_scale_k,
                pan_y=st["pan_y"],
                pan_x=st["pan_x"],
            )
            if not sp["visible"]:
                return False
            if not (x0 + margin_px <= sp["x"] <= x1 - margin_px and y0 + margin_px <= sp["y"] <= y1 - margin_px):
                return False
    return True


def fit_earth_3d_view(
    points: list[tuple[float, float]],
    view: dict[str, Any],
    gsi_config: dict[str, Any],
    *,
    texture_size: int = 2560,
) -> dict[str, Any]:
    """Keep every subject of an earth_3d scene on screen for the whole camera move.

    Returns {"lat", "lon", "zoom", "min_zoom", "refit", "notes"}. When the requested centre and
    z10+ detail zoom already show every subject the view is unchanged; otherwise the centre moves
    to the subjects' bounding-box centre and the zoom steps down (to `gsi.earth_3d_min_zoom`).
    Two cities 360 km apart therefore share one shot instead of the empty midpoint between them.
    """
    lat0, lon0 = float(view["lat"]), float(view["lon"])
    start_z = resolve_earth_3d_zoom(int(view.get("zoom", 10)), gsi_config)
    result: dict[str, Any] = {
        "lat": lat0,
        "lon": lon0,
        "zoom": start_z,
        "min_zoom": EARTH_3D_DETAIL_MIN_ZOOM,
        "refit": False,
        "notes": [],
    }
    pts = [(float(a), float(b)) for a, b in points]
    if not pts or earth_3d_points_visible(
        pts, center_lat=lat0, center_lon=lon0, zoom=start_z, view=view, texture_size=texture_size
    ):
        return result

    from src.assets.japan_geo import world_pixel_to_latlon

    def _bbox_center(z: int) -> tuple[float, float]:
        xs, ys = zip(*(latlon_to_world_pixel(lat, lon, z) for lat, lon in pts))
        return world_pixel_to_latlon((min(xs) + max(xs)) / 2.0, (min(ys) + max(ys)) / 2.0, z)

    floor = earth_3d_wide_min_zoom(gsi_config)
    chosen: tuple[float, float, int] | None = None
    for z in range(start_z, floor - 1, -1):
        c_lat, c_lon = _bbox_center(z)
        if earth_3d_points_visible(pts, center_lat=c_lat, center_lon=c_lon, zoom=z, view=view, texture_size=texture_size):
            chosen = (c_lat, c_lon, z)
            break
    if chosen is None:
        c_lat, c_lon = _bbox_center(floor)
        chosen = (c_lat, c_lon, floor)
        result["notes"].append(f"subjects span wider than an earth_3d frame even at zoom {floor}")
    result.update(
        lat=round(chosen[0], 5),
        lon=round(chosen[1], 5),
        zoom=chosen[2],
        min_zoom=min(chosen[2], EARTH_3D_DETAIL_MIN_ZOOM),
        refit=True,
    )
    result["notes"].append(
        f"earth_3d refit: ({lat0:.3f},{lon0:.3f}) z{start_z} -> ({chosen[0]:.3f},{chosen[1]:.3f}) z{chosen[2]}"
        f" to keep {len(pts)} subject(s) on screen"
    )
    return result


def project_earth_3d_point_to_screen(
    canvas_x: float,
    canvas_y: float,
    *,
    tilt_deg: float,
    bearing_deg: float,
    scale: float,
    pan_y: float,
    pan_x: float = 0.0,
    perspective_px: float = 1150.0,
    perspective_origin_x: float | None = None,
    perspective_origin_y: float | None = None,
    viewport_width: int = 1920,
    viewport_height: int = 1080,
) -> dict[str, Any]:
    """Mirror Earth3DView CSS 3D projection from 1920x1080 ground canvas to 2D screen coordinates."""
    ox = perspective_origin_x if perspective_origin_x is not None else viewport_width * 0.5
    oy = perspective_origin_y if perspective_origin_y is not None else viewport_height * 0.42

    u = canvas_x - viewport_width * 0.5
    v = canvas_y - viewport_height * 0.5

    x1 = u * scale
    y1 = v * scale

    b_rad = math.radians(bearing_deg)
    cos_b = math.cos(b_rad)
    sin_b = math.sin(b_rad)
    x2 = x1 * cos_b - y1 * sin_b
    y2 = x1 * sin_b + y1 * cos_b

    t_rad = math.radians(tilt_deg)
    cos_t = math.cos(t_rad)
    sin_t = math.sin(t_rad)
    x3 = x2
    y3 = y2 * cos_t
    z3 = y2 * sin_t

    vx = viewport_width * 0.5 + x3 + pan_x
    vy = viewport_height * 0.5 + y3 + pan_y
    vz = z3

    denom = perspective_px - vz
    if denom <= 40.0:
        return {"x": ox, "y": oy, "depth_scale": 0.0, "visible": False}
    depth_scale = perspective_px / denom
    return {
        "x": round(ox + (vx - ox) * depth_scale, 2),
        "y": round(oy + (vy - oy) * depth_scale, 2),
        "depth_scale": round(depth_scale, 4),
        "visible": True,
    }


def build_earth_3d_texture(
    center_lat: float,
    center_lon: float,
    zoom: int,
    gsi_config: dict[str, Any],
    tile_cache_dir: Path | None,
    output_path: Path,
    enable_network_fetch: bool = True,
    timeout_sec: int = 20,
    size: int = 2560,
    min_zoom: int = EARTH_3D_DETAIL_MIN_ZOOM,
) -> tuple[bool, list[str]]:
    """Build a 2560x2560 aerial + subtle hillshade texture for Remotion 3D Earth camera rigs."""
    if not enable_network_fetch:
        return False, []

    tile_url_template = str(
        gsi_config.get("tile_url_template", "https://cyberjapandata.gsi.go.jp/xyz/{layer}/{z}/{x}/{y}.{ext}")
    )
    photo_spec = get_layer_spec(gsi_config, "seamlessphoto")
    hill_spec = get_layer_spec(gsi_config, "hillshademap")
    eff_zoom = resolve_earth_3d_zoom(zoom, gsi_config, min_zoom=min_zoom)

    photo_tmp = output_path.with_name(f".tmp_{output_path.stem}_photo.png")
    hill_tmp = output_path.with_name(f".tmp_{output_path.stem}_hill.png")

    used_layers: list[str] = []
    ok_photo, _ = fetch_gsi_tile_mosaic(
        center_lat=center_lat,
        center_lon=center_lon,
        zoom=eff_zoom,
        layer="seamlessphoto",
        tile_url_template=tile_url_template,
        output_path=photo_tmp,
        width=size,
        height=size,
        timeout_sec=timeout_sec,
        ext=str(photo_spec.get("ext", "jpg")),
        tile_cache_dir=tile_cache_dir,
        min_coverage_ratio=0.1,
    )
    if not ok_photo:
        return False, []

    used_layers.append("seamlessphoto")
    hill_zoom = clamp_zoom_for_layer(eff_zoom, hill_spec)
    ok_hill = False
    # A hillshade mosaic at another zoom covers a different area; blending it would misregister.
    if hill_zoom == eff_zoom:
        ok_hill, _ = fetch_gsi_tile_mosaic(
            center_lat=center_lat,
            center_lon=center_lon,
            zoom=hill_zoom,
            layer="hillshademap",
            tile_url_template=tile_url_template,
            output_path=hill_tmp,
            width=size,
            height=size,
            timeout_sec=timeout_sec,
            ext=str(hill_spec.get("ext", "png")),
            tile_cache_dir=tile_cache_dir,
            min_coverage_ratio=0.05,
        )

    try:
        base_img = Image.open(photo_tmp).convert("RGBA")
        if ok_hill and hill_tmp.exists():
            hill_img = Image.open(hill_tmp).convert("RGBA")
            blended = Image.blend(base_img, hill_img, alpha=0.22)
            blended.save(output_path, format="PNG")
            used_layers.append("hillshademap")
        else:
            base_img.save(output_path, format="PNG")
    finally:
        for tmp in (photo_tmp, hill_tmp):
            if tmp.exists():
                tmp.unlink(missing_ok=True)

    return output_path.exists(), used_layers


def _zoom_to_earth_range_m(zoom: int) -> int:
    # Approximate Google Earth camera slant range in meters matching Web Mercator zoom
    return int(max(1200, min(450000, 40075000.0 / (2**max(4, min(16, zoom))) * 0.6)))


def generate_google_earth_kml(
    scene_id: str,
    title: str,
    target_lat: float,
    target_lon: float,
    zoom: int,
    pitch: float,
    bearing_start: float,
    bearing_end: float,
    camera_motion: str,
    markers: list[dict[str, Any]],
    output_path: Path,
    duration_sec: float = 12.0,
) -> Path:
    """Export a Google Earth Pro / Studio compatible <gx:Tour> KML file for an earth_3d scene."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    base_range = _zoom_to_earth_range_m(zoom)
    if camera_motion == "fly_in":
        r_start, r_mid, r_end = int(base_range * 2.8), int(base_range * 1.45), base_range
        t_start, t_mid, t_end = max(12.0, pitch * 0.45), max(25.0, pitch * 0.8), pitch
    elif camera_motion == "zoom_out":
        r_start, r_mid, r_end = base_range, int(base_range * 1.6), int(base_range * 2.5)
        t_start, t_mid, t_end = pitch, max(25.0, pitch * 0.75), max(15.0, pitch * 0.5)
    else:
        r_start, r_mid, r_end = int(base_range * 1.15), base_range, int(base_range * 0.95)
        t_start, t_mid, t_end = pitch, pitch, pitch

    b_mid = (bearing_start + bearing_end) / 2.0
    step_dur = max(2.0, round(duration_sec / 3.0, 2))

    placemarks_xml = []
    for mk in markers:
        placemarks_xml.append(
            f"""    <Placemark>
      <name>{escape(str(mk.get("name", "")))}</name>
      <Point>
        <coordinates>{float(mk.get("lon", target_lon))},{float(mk.get("lat", target_lat))},0</coordinates>
      </Point>
    </Placemark>"""
        )

    kml_text = f"""<?xml version="1.0" encoding="UTF-8"?>
<kml xmlns="http://www.opengis.net/kml/2.2" xmlns:gx="http://www.google.com/kml/ext/2.2">
  <Document>
    <name>{escape(f"{scene_id}: {title}")}</name>
    <gx:Tour>
      <name>{escape(f"Tour_{scene_id}")}</name>
      <gx:Playlist>
        <gx:FlyTo>
          <gx:duration>{step_dur}</gx:duration>
          <gx:flyToMode>smooth</gx:flyToMode>
          <LookAt>
            <longitude>{target_lon}</longitude>
            <latitude>{target_lat}</latitude>
            <altitude>0</altitude>
            <heading>{bearing_start % 360.0:.1f}</heading>
            <tilt>{t_start:.1f}</tilt>
            <range>{r_start}</range>
            <altitudeMode>relativeToGround</altitudeMode>
          </LookAt>
        </gx:FlyTo>
        <gx:FlyTo>
          <gx:duration>{step_dur}</gx:duration>
          <gx:flyToMode>smooth</gx:flyToMode>
          <LookAt>
            <longitude>{target_lon}</longitude>
            <latitude>{target_lat}</latitude>
            <altitude>0</altitude>
            <heading>{b_mid % 360.0:.1f}</heading>
            <tilt>{t_mid:.1f}</tilt>
            <range>{r_mid}</range>
            <altitudeMode>relativeToGround</altitudeMode>
          </LookAt>
        </gx:FlyTo>
        <gx:FlyTo>
          <gx:duration>{step_dur}</gx:duration>
          <gx:flyToMode>smooth</gx:flyToMode>
          <LookAt>
            <longitude>{target_lon}</longitude>
            <latitude>{target_lat}</latitude>
            <altitude>0</altitude>
            <heading>{bearing_end % 360.0:.1f}</heading>
            <tilt>{t_end:.1f}</tilt>
            <range>{r_end}</range>
            <altitudeMode>relativeToGround</altitudeMode>
          </LookAt>
        </gx:FlyTo>
      </gx:Playlist>
    </gx:Tour>
{chr(10).join(placemarks_xml)}
  </Document>
</kml>
"""
    output_path.write_text(kml_text, encoding="utf-8")
    return output_path
