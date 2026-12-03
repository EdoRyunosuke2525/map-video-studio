"""Real-world coordinate verification, reference snapping, and land/water sanity checks."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from PIL import Image

from src.assets.earth_renderer import haversine_km
from src.assets.gsi_tiles import clamp_zoom_for_layer, fetch_gsi_tile_cached, get_layer_spec
from src.assets.japan_geo import latlon_to_world_pixel, load_japan_prefectures, project_to_canvas
from src.assets.night_lights import load_japan_cities
from src.assets.vector_fetcher import geocode_japan_place

JAPAN_LAT_BOUNDS = (20.0, 46.5)
JAPAN_LON_BOUNDS = (122.0, 154.5)

LAND_BOUND_KINDS = {"city", "station", "castle", "mountain", "peak"}

_COMPOUND_OR_AREA_TOKENS = ("・", "周辺", "方面", "エリア", "中心部", "予定地先", "流域", "湾奥", "斜面", "旧")


def is_in_japan_bounds(lat: float, lon: float) -> bool:
    """Return True if (lat, lon) lies within Japan's geographic bounding box."""
    return (
        JAPAN_LAT_BOUNDS[0] <= lat <= JAPAN_LAT_BOUNDS[1]
        and JAPAN_LON_BOUNDS[0] <= lon <= JAPAN_LON_BOUNDS[1]
    )


def clean_place_name_for_lookup(name: str) -> str:
    """Normalize a marker label by stripping annotations, elevations, and generic area qualifiers."""
    clean = " ".join((name or "").split()).strip()
    if not clean:
        return ""
    clean = re.sub(r"[（(][^）)]*[）)]", "", clean).strip()
    clean = re.sub(r"\s*[0-9]+(?:\.[0-9]+)?\s*(?:m|km|mm/h)\b", "", clean, flags=re.IGNORECASE).strip()
    for suffix in ("方面", "周辺", "エリア", "中心部", "予定地先"):
        if clean.endswith(suffix) and len(clean) > len(suffix) + 1:
            clean = clean[: -len(suffix)].strip()
    return clean


def _strip_muni_suffix(val: str) -> str:
    s = (val or "").strip()
    for suffix in ("特別区部", "都市圏", "市", "区", "町", "村", "港"):
        if s.endswith(suffix) and len(s) > len(suffix) + 1:
            return s[: -len(suffix)]
    return s


def _lookup_exact_city_record(cleaned_name: str) -> dict[str, Any] | None:
    """Match an exact city/municipality name in japan_cities.json without prefecture fallback."""
    if not cleaned_name:
        return None
    if any(tok in cleaned_name for tok in _COMPOUND_OR_AREA_TOKENS):
        return None
    target_norm = _strip_muni_suffix(cleaned_name)
    for city in load_japan_cities():
        cname = str(city.get("name") or "")
        sname = str(city.get("short_name") or "")
        if cname == cleaned_name or sname == cleaned_name:
            return city
        if target_norm and (_strip_muni_suffix(cname) == target_norm or _strip_muni_suffix(sname) == target_norm):
            return city
    return None


def _extract_region_context(target_place: str) -> str:
    clean = clean_place_name_for_lookup(target_place)
    if not clean:
        return ""
    m = re.match(r"^([^都道府県]+[都道府県])", clean)
    return m.group(1) if m else clean


def resolve_reference_coordinate(
    name: str,
    kind: str,
    *,
    target_place: str = "",
    geocoding_url: str = "https://msearch.gsi.go.jp/address-search/AddressSearch",
    cache_dir: Path | None = None,
    enable_network: bool = True,
    timeout_sec: int = 10,
) -> tuple[float, float, str] | None:
    """Resolve a canonical reference (lat, lon, source_tag) for a Japanese place or landmark."""
    cleaned = clean_place_name_for_lookup(name)
    if not cleaned:
        return None

    if kind == "city":
        city_hit = _lookup_exact_city_record(cleaned)
        if city_hit is not None:
            return float(city_hit["lat"]), float(city_hit["lon"]), "japan_cities_db"

    if not enable_network:
        return None

    # Skip overly vague compound labels when querying GSI AddressSearch
    if "・" in cleaned:
        cleaned = cleaned.split("・", 1)[0].strip()
    if len(cleaned) < 2:
        return None

    ctx = _extract_region_context(target_place)
    queries: list[str] = []
    if ctx and ctx not in cleaned and not cleaned.endswith(("市", "区", "町", "村")):
        queries.append(f"{ctx} {cleaned}")
    queries.append(cleaned)

    for q in queries:
        hit = geocode_japan_place(
            q,
            geocoding_url=geocoding_url,
            cache_dir=cache_dir,
            timeout_sec=timeout_sec,
            require_term=cleaned,
        )
        if hit is not None and is_in_japan_bounds(hit[0], hit[1]):
            return float(hit[0]), float(hit[1]), "gsi_geocoder"

    return None


def _point_in_ring(lat: float, lon: float, ring: list[list[float]] | list[tuple[float, float]]) -> bool:
    inside = False
    n = len(ring)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        yi, xi = float(ring[i][0]), float(ring[i][1])
        yj, xj = float(ring[j][0]), float(ring[j][1])
        if ((yi > lat) != (yj > lat)) and (lon < (xj - xi) * (lat - yi) / ((yj - yi) or 1e-12) + xi):
            inside = not inside
        j = i
    return inside


def classify_land_water(
    lat: float,
    lon: float,
    zoom: int,
    gsi_config: dict[str, Any],
    tile_cache_dir: Path | None,
    *,
    enable_network: bool = True,
    timeout_sec: int = 12,
) -> str:
    """Classify (lat, lon) as 'land', 'water', or 'unknown' using GSI pale tile or prefecture polygons."""
    pale_spec = get_layer_spec(gsi_config, "pale")
    sample_z = clamp_zoom_for_layer(min(14, max(8, int(zoom))), pale_spec)
    ext = str(pale_spec.get("ext", "png"))
    tile_tpl = str(
        gsi_config.get("tile_url_template")
        or "https://cyberjapandata.gsi.go.jp/xyz/{layer}/{z}/{x}/{y}.{ext}"
    )

    wx, wy = latlon_to_world_pixel(lat, lon, sample_z)
    tx = int(wx // 256)
    ty = int(wy // 256)
    px_x = min(255, max(0, int(wx) % 256))
    px_y = min(255, max(0, int(wy) % 256))

    tile_img: Image.Image | None = None
    if tile_cache_dir is not None:
        cache_path = tile_cache_dir / "pale" / str(sample_z) / str(tx) / f"{ty}.{ext}"
        if cache_path.is_file() and cache_path.stat().st_size > 0:
            try:
                with Image.open(cache_path) as cached:
                    tile_img = cached.convert("RGBA")
            except Exception:  # noqa: BLE001
                tile_img = None

    if tile_img is None and enable_network:
        tile_img = fetch_gsi_tile_cached(
            layer="pale",
            zoom=sample_z,
            tx=tx,
            ty=ty,
            ext=ext,
            tile_url_template=tile_tpl,
            tile_cache_dir=tile_cache_dir,
            timeout_sec=timeout_sec,
        )

    if tile_img is not None:
        water_votes = 0
        total_votes = 0
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                sx = min(255, max(0, px_x + dx))
                sy = min(255, max(0, px_y + dy))
                r, _g, b, a = tile_img.getpixel((sx, sy))
                total_votes += 1
                if a < 16 or (int(b) - int(r)) >= 14:
                    water_votes += 1
        return "water" if water_votes >= (total_votes // 2 + 1) else "land"

    # Offline fallback without pale tile: check bundled prefecture land polygons
    for pref in load_japan_prefectures():
        for ring in pref.get("polygons", []):
            if _point_in_ring(lat, lon, ring):
                return "land"
    return "unknown"


# A reference point far from the LLM coordinate is almost always a homonym (GSI AddressSearch is an
# address search: 「小郡駅」→ 福岡県小郡市 110 km away, 「馬関」→ 高知県 220 km away), not a fix.
# Measured on 27 runs: genuine LLM drift is < 6 km; 15 runs had wrong snaps of 12–365 km.
MAX_SNAP_KM_DETAIL = 6.0  # eff_z >= 11 (city close-ups)
MAX_SNAP_KM_WIDE = 20.0  # wider views
MAX_SNAP_KM_CITY_DB = 30.0  # exact municipality record (japan_cities_db) is trusted further


def snap_rejection(
    lat: float,
    lon: float,
    ref_lat: float,
    ref_lon: float,
    ref_src: str,
    *,
    view_lat: float,
    view_lon: float,
    eff_z: int,
    gsi_config: dict[str, Any] | None = None,
    width: int = 1920,
    height: int = 1080,
) -> str | None:
    """Why snapping (lat, lon) → ref would be wrong; None when the snap is a plausible correction."""
    cfg = gsi_config or {}
    drift = haversine_km(lat, lon, ref_lat, ref_lon)
    if ref_src == "japan_cities_db":
        cap = float(cfg.get("max_snap_km_city_db", MAX_SNAP_KM_CITY_DB))
    elif eff_z >= 11:
        cap = float(cfg.get("max_snap_km_detail", MAX_SNAP_KM_DETAIL))
    else:
        cap = float(cfg.get("max_snap_km_wide", MAX_SNAP_KM_WIDE))
    if drift > cap:
        return f"reference {drift:.1f} km away (> {cap:g} km cap; likely a homonym)"

    def on_screen(a: float, b: float) -> bool:
        x, y = project_to_canvas(a, b, view_lat, view_lon, eff_z, width, height)
        return -40.0 <= x <= width + 40.0 and -40.0 <= y <= height + 40.0

    if on_screen(lat, lon) and not on_screen(ref_lat, ref_lon):
        return "reference is off screen while the scripted point is on screen"
    return None


def verify_scene_markers(
    markers: list[dict[str, Any]],
    *,
    scene_id: str,
    view_lat: float,
    view_lon: float,
    eff_z: int,
    target_place: str,
    gsi_config: dict[str, Any],
    tile_cache_dir: Path | None,
    vector_cache_dir: Path | None,
    enable_network: bool,
    width: int = 1920,
    height: int = 1080,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Validate marker bounds, snap drifted markers to verified coordinates, and audit land/water placement."""
    geocoding_url = str(
        gsi_config.get("geocoding_url") or "https://msearch.gsi.go.jp/address-search/AddressSearch"
    )
    snap_threshold_km = 1.5 if eff_z >= 11 else 4.0
    sanity_radius_km = 80.0 if eff_z >= 11 else 350.0

    verified_list: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    snapped_count = 0

    for mk in markers:
        name = str(mk.get("name") or "")
        kind = str(mk.get("kind") or "city")
        lat = float(mk["lat"])
        lon = float(mk["lon"])
        coord_status = "verified"

        if not is_in_japan_bounds(lat, lon):
            coord_status = "out_of_japan_bounds"
            warnings.append(
                {
                    "scene_id": scene_id,
                    "marker": name,
                    "issue": "out_of_japan_bounds",
                    "lat": lat,
                    "lon": lon,
                }
            )

        ref = resolve_reference_coordinate(
            name,
            kind,
            target_place=target_place,
            geocoding_url=geocoding_url,
            cache_dir=vector_cache_dir,
            enable_network=enable_network,
        )
        if ref is not None:
            ref_lat, ref_lon, ref_src = ref
            dist_from_view = haversine_km(ref_lat, ref_lon, view_lat, view_lon)
            drift_km = haversine_km(lat, lon, ref_lat, ref_lon)
            if dist_from_view <= sanity_radius_km and drift_km > snap_threshold_km:
                rejected = snap_rejection(
                    lat, lon, ref_lat, ref_lon, ref_src,
                    view_lat=view_lat, view_lon=view_lon, eff_z=eff_z, gsi_config=gsi_config,
                    width=width, height=height,
                )
                if rejected:
                    warnings.append(
                        {"scene_id": scene_id, "marker": name, "issue": "snap_rejected", "reason": rejected,
                         "ref_lat": ref_lat, "ref_lon": ref_lon}
                    )
                    ref = None  # never reuse a homonym below (land/water fallback)
                else:
                    lat, lon = round(ref_lat, 5), round(ref_lon, 5)
                    coord_status = f"snapped_{ref_src}"
                    snapped_count += 1

        surface = classify_land_water(
            lat,
            lon,
            eff_z,
            gsi_config,
            tile_cache_dir,
            enable_network=enable_network,
        )
        if kind in LAND_BOUND_KINDS and surface == "water":
            # If land-bound marker sits on water and has not already snapped, try snapping to ref
            if ref is not None and not coord_status.startswith("snapped_"):
                ref_lat, ref_lon, ref_src = ref
                if haversine_km(ref_lat, ref_lon, view_lat, view_lon) <= sanity_radius_km and not snap_rejection(
                    lat, lon, ref_lat, ref_lon, ref_src,
                    view_lat=view_lat, view_lon=view_lon, eff_z=eff_z, gsi_config=gsi_config,
                    width=width, height=height,
                ):
                    ref_surface = classify_land_water(
                        ref_lat,
                        ref_lon,
                        eff_z,
                        gsi_config,
                        tile_cache_dir,
                        enable_network=enable_network,
                    )
                    if ref_surface != "water":
                        lat, lon = round(ref_lat, 5), round(ref_lon, 5)
                        coord_status = f"snapped_{ref_src}"
                        snapped_count += 1
                        surface = ref_surface

            if surface == "water":
                warnings.append(
                    {
                        "scene_id": scene_id,
                        "marker": name,
                        "kind": kind,
                        "issue": "land_marker_on_water",
                        "lat": lat,
                        "lon": lon,
                    }
                )

        px, py = project_to_canvas(lat, lon, view_lat, view_lon, eff_z, width, height)
        if not (-40.0 <= px <= width + 40.0 and -40.0 <= py <= height + 40.0):
            warnings.append(
                {
                    "scene_id": scene_id,
                    "marker": name,
                    "issue": "out_of_viewport",
                    "x": px,
                    "y": py,
                }
            )

        verified_list.append(
            {
                "name": name,
                "kind": kind,
                "lat": lat,
                "lon": lon,
                "x": px,
                "y": py,
                "coord_status": coord_status,
            }
        )

    return verified_list, {
        "marker_count": len(verified_list),
        "snapped_count": snapped_count,
        "warnings": warnings,
    }
