"""Japanese municipality (市・区・町・村) boundary resolution, MLIT N03 GeoJSON cache, and offline fallback."""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import requests

from src.assets.japan_geo import get_prefecture_record, load_japan_prefectures

_PREF_PREFIX_PATTERN = re.compile(
    r"^(北海道|東京都|京都府|大阪府|[^\s都道県府]{1,4}県)(.*)$"
)
_COUNTY_PREFIX_PATTERN = re.compile(r"^([^\s郡]{1,6}郡)(.+)$")
_DESIGNATED_CITY_WARD_PATTERN = re.compile(r"^(.+?市)(.+?区)$")

_PREFECTURE_CANONICAL_NAMES = {"東京都", "北海道", "京都府", "大阪府"}


def _clean_admin_text(raw: str) -> str:
    clean = " ".join((raw or "").split()).strip()
    clean = re.split(r"[（(\[【・/]", clean, maxsplit=1)[0].strip()
    return clean


def parse_japanese_admin_name(name: str, prefecture_hint: str = "") -> dict[str, str]:
    """Parse a Japanese administrative area name into prefecture, municipality, ward, and code."""
    clean = _clean_admin_text(name)
    hint_rec = get_prefecture_record(prefecture_hint) if prefecture_hint else None

    pref_name = ""
    pref_code = ""
    rest = clean

    if clean in _PREFECTURE_CANONICAL_NAMES or (clean.endswith("県") and get_prefecture_record(clean)):
        rec = get_prefecture_record(clean)
        if rec:
            return {
                "raw": name,
                "clean": clean,
                "admin_level": "prefecture",
                "prefecture": str(rec["name"]),
                "pref_code": str(rec["code"]).zfill(2),
                "municipality": "",
                "city": "",
                "ward": "",
            }

    m_pref = _PREF_PREFIX_PATTERN.match(clean)
    if m_pref:
        cand_pref = m_pref.group(1)
        tail = m_pref.group(2).strip()
        rec = get_prefecture_record(cand_pref)
        if rec:
            pref_name = str(rec["name"])
            pref_code = str(rec["code"]).zfill(2)
            rest = tail

    if not pref_name and hint_rec:
        pref_name = str(hint_rec["name"])
        pref_code = str(hint_rec["code"]).zfill(2)

    if not rest:
        return {
            "raw": name,
            "clean": clean,
            "admin_level": "prefecture" if pref_name else "unknown",
            "prefecture": pref_name,
            "pref_code": pref_code,
            "municipality": "",
            "city": "",
            "ward": "",
        }

    m_county = _COUNTY_PREFIX_PATTERN.match(rest)
    if m_county and m_county.group(2).strip().endswith(("町", "村")):
        rest = m_county.group(2).strip()

    city_part = rest
    ward_part = ""
    m_ward = _DESIGNATED_CITY_WARD_PATTERN.match(rest)
    if m_ward:
        city_part = m_ward.group(1).strip()
        ward_part = m_ward.group(2).strip()

    is_muni = rest.endswith(("市", "区", "町", "村"))
    return {
        "raw": name,
        "clean": clean,
        "admin_level": "municipality" if is_muni else "unknown",
        "prefecture": pref_name,
        "pref_code": pref_code,
        "municipality": rest,
        "city": city_part,
        "ward": ward_part,
    }


def _geojson_geom_to_rings(geom: dict[str, Any] | None) -> list[list[tuple[float, float]]]:
    if not isinstance(geom, dict):
        return []
    gtype = geom.get("type")
    coords = geom.get("coordinates") or []
    rings: list[list[tuple[float, float]]] = []
    if gtype == "Polygon" and coords:
        outer = [(float(pt[1]), float(pt[0])) for pt in coords[0] if isinstance(pt, (list, tuple)) and len(pt) >= 2]
        if len(outer) >= 4:
            if outer[0] != outer[-1]:
                outer.append(outer[0])
            rings.append(outer)
    elif gtype == "MultiPolygon" and coords:
        for poly in coords:
            if poly and len(poly[0]) >= 4:
                outer = [
                    (float(pt[1]), float(pt[0]))
                    for pt in poly[0]
                    if isinstance(pt, (list, tuple)) and len(pt) >= 2
                ]
                if len(outer) >= 4:
                    if outer[0] != outer[-1]:
                        outer.append(outer[0])
                    rings.append(outer)
    return rings


def _feature_matches_municipality(
    props: dict[str, Any],
    *,
    municipality_name: str,
    city_part: str,
    ward_part: str,
    prefecture_name: str,
    municipality_code: str,
) -> bool:
    if not isinstance(props, dict):
        return False

    code_val = str(props.get("N03_007") or props.get("code") or props.get("jis_code") or "").strip()
    if municipality_code and code_val and code_val == municipality_code.strip():
        return True

    n03_pref = str(props.get("N03_001") or props.get("prefecture") or "").strip()
    if prefecture_name and n03_pref and n03_pref != prefecture_name:
        return False

    n03_city = str(props.get("N03_003") or "").strip()
    n03_muni = str(props.get("N03_004") or props.get("name") or props.get("city") or "").strip()

    if ward_part:
        if n03_city == city_part and n03_muni == ward_part:
            return True
        if n03_muni == municipality_name or f"{n03_city}{n03_muni}" == municipality_name:
            return True
        return False

    # Non-ward target: match direct municipality (N03_004) OR aggregate all wards of a designated city (N03_003)
    if n03_muni == municipality_name:
        return True
    if n03_city == municipality_name and not municipality_name.endswith("郡"):
        return True
    if f"{n03_city}{n03_muni}" == municipality_name:
        return True
    return False


def extract_municipality_polygons_from_geojson(
    geojson_obj: dict[str, Any],
    municipality_name: str,
    *,
    prefecture_name: str = "",
    municipality_code: str = "",
) -> list[list[tuple[float, float]]]:
    """Extract outer (lat, lon) polygon rings for a target municipality from MLIT N03 or generic GeoJSON."""
    parsed = parse_japanese_admin_name(municipality_name, prefecture_hint=prefecture_name)
    muni = parsed["municipality"] or parsed["clean"]
    city_part = parsed["city"]
    ward_part = parsed["ward"]
    eff_pref = parsed["prefecture"] or prefecture_name

    features: list[dict[str, Any]]
    if geojson_obj.get("type") == "FeatureCollection":
        features = [f for f in (geojson_obj.get("features") or []) if isinstance(f, dict)]
    elif geojson_obj.get("type") == "Feature":
        features = [geojson_obj]
    else:
        return []

    rings: list[list[tuple[float, float]]] = []
    for feat in features:
        props = feat.get("properties") or {}
        if _feature_matches_municipality(
            props,
            municipality_name=muni,
            city_part=city_part,
            ward_part=ward_part,
            prefecture_name=eff_pref,
            municipality_code=municipality_code,
        ):
            rings.extend(_geojson_geom_to_rings(feat.get("geometry")))

    rings.sort(key=len, reverse=True)
    return rings[:24]


def _find_local_n03_geojson(
    n03_dir: Path | None,
    pref_code: str,
    municipality_code: str = "",
) -> Path | None:
    if n03_dir is None or not n03_dir.is_dir():
        return None
    candidates: list[Path] = []
    if municipality_code:
        candidates.extend([n03_dir / f"{municipality_code}.geojson", n03_dir / f"{municipality_code}.json"])
    if pref_code:
        candidates.extend(
            [
                n03_dir / f"N03-21_{pref_code}_210101.json",
                n03_dir / f"N03_{pref_code}.geojson",
                n03_dir / f"N03_{pref_code}.json",
                n03_dir / f"{pref_code}.geojson",
                n03_dir / f"{pref_code}.json",
            ]
        )
    for cand in candidates:
        if cand.is_file() and cand.stat().st_size > 0:
            return cand
    if pref_code:
        for hit in sorted(n03_dir.glob(f"*{pref_code}*.json")) + sorted(n03_dir.glob(f"*{pref_code}*.geojson")):
            if hit.is_file() and hit.stat().st_size > 0:
                return hit
    return None


def fetch_mlit_n03_municipality_polygons(
    municipality_name: str,
    *,
    pref_code: str = "",
    prefecture_name: str = "",
    municipality_code: str = "",
    n03_dir: Path | None = None,
    url_template: str = "",
    enable_network: bool = True,
    timeout_sec: int = 20,
) -> list[list[tuple[float, float]]]:
    """Resolve municipality polygons from local MLIT N03 GeoJSON cache or download per-prefecture N03 GeoJSON."""
    parsed = parse_japanese_admin_name(municipality_name, prefecture_hint=prefecture_name)
    eff_pref_code = (pref_code or parsed["pref_code"] or (municipality_code[:2] if len(municipality_code) >= 2 else "")).zfill(2) if (
        pref_code or parsed["pref_code"] or len(municipality_code) >= 2
    ) else ""
    eff_pref_name = prefecture_name or parsed["prefecture"]
    if not eff_pref_name and eff_pref_code:
        for p in load_japan_prefectures():
            if str(p.get("code", "")).zfill(2) == eff_pref_code:
                eff_pref_name = str(p["name"])
                break

    local_path = _find_local_n03_geojson(n03_dir, eff_pref_code, municipality_code=municipality_code)
    geojson_obj: dict[str, Any] | None = None
    if local_path is not None:
        try:
            geojson_obj = json.loads(local_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            geojson_obj = None

    if geojson_obj is None and enable_network and eff_pref_code and url_template:
        url = url_template.format(pref_code=eff_pref_code)
        try:
            resp = requests.get(
                url,
                headers={"User-Agent": "MapVideoStudio/1.0"},
                timeout=min(25, max(8, timeout_sec)),
            )
            if resp.status_code == 200 and resp.content:
                geojson_obj = resp.json()
                if n03_dir is not None and isinstance(geojson_obj, dict):
                    n03_dir.mkdir(parents=True, exist_ok=True)
                    cache_target = n03_dir / f"N03-21_{eff_pref_code}_210101.json"
                    cache_target.write_text(json.dumps(geojson_obj, ensure_ascii=False), encoding="utf-8")
        except Exception:  # noqa: BLE001
            geojson_obj = None

    if isinstance(geojson_obj, dict):
        rings = extract_municipality_polygons_from_geojson(
            geojson_obj,
            municipality_name,
            prefecture_name=eff_pref_name,
            municipality_code=municipality_code,
        )
        if rings:
            return rings
    return []


def build_approximate_municipality_polygon(
    center_lat: float,
    center_lon: float,
    radius_km: float = 6.5,
    vertices: int = 24,
) -> list[list[tuple[float, float]]]:
    """Construct a deterministic approximate circular boundary ring around (center_lat, center_lon) for offline fallback."""
    n = max(12, int(vertices))
    r_km = max(0.5, float(radius_km))
    d_lat = r_km / 111.32
    cos_lat = max(0.2, math.cos(math.radians(center_lat)))
    d_lon = r_km / (111.32 * cos_lat)
    ring: list[tuple[float, float]] = []
    for i in range(n):
        ang = (i / float(n)) * math.tau
        lat = round(center_lat + math.sin(ang) * d_lat, 5)
        lon = round(center_lon + math.cos(ang) * d_lon, 5)
        ring.append((lat, lon))
    ring.append(ring[0])
    return [ring]
