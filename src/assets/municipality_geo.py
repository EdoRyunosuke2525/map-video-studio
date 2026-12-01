"""Japanese municipality (市・区・町・村) boundary resolution, MLIT N03 GeoJSON cache, and offline fallback."""

from __future__ import annotations

from collections import Counter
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


def _signed_area_lonlat(ring: list[tuple[float, float]]) -> float:
    """Signed shoelace area in (lon, lat) space; positive means counter-clockwise."""
    if len(ring) < 3:
        return 0.0
    total = 0.0
    for i in range(len(ring) - 1):
        lat0, lon0 = ring[i]
        lat1, lon1 = ring[i + 1]
        total += lon0 * lat1 - lon1 * lat0
    return 0.5 * total


def _point_on_segment_t(
    pt: tuple[float, float],
    a: tuple[float, float],
    b: tuple[float, float],
    tol: float = 1.5e-5,
) -> float | None:
    """Return parameter t in (0, 1) if pt lies strictly on segment a->b within tol."""
    min_y, max_y = (a[0], b[0]) if a[0] <= b[0] else (b[0], a[0])
    min_x, max_x = (a[1], b[1]) if a[1] <= b[1] else (b[1], a[1])
    if pt[0] < min_y - tol or pt[0] > max_y + tol or pt[1] < min_x - tol or pt[1] > max_x + tol:
        return None
    dy = b[0] - a[0]
    dx = b[1] - a[1]
    len_sq = dy * dy + dx * dx
    if len_sq <= 1e-16:
        return None
    t = ((pt[0] - a[0]) * dy + (pt[1] - a[1]) * dx) / len_sq
    if t <= 1e-4 or t >= 1.0 - 1e-4:
        return None
    proj_y = a[0] + t * dy
    proj_x = a[1] + t * dx
    if math.hypot(pt[0] - proj_y, pt[1] - proj_x) <= tol:
        return t
    return None


def dissolve_adjacent_polygon_rings(
    rings: list[list[tuple[float, float]]],
    snap_decimals: int = 5,
) -> list[list[tuple[float, float]]]:
    """Merge adjacent ward/sub-polygon rings into unified outer boundary rings by canceling shared internal edges."""
    if len(rings) <= 1:
        return rings

    q_rings: list[list[tuple[float, float]]] = []
    all_verts: set[tuple[float, float]] = set()

    for raw in rings:
        if len(raw) < 4:
            continue
        closed = list(raw)
        if closed[0] != closed[-1]:
            closed.append(closed[0])
        if _signed_area_lonlat(closed) < 0:
            closed = list(reversed(closed))
        q_ring: list[tuple[float, float]] = []
        for lat, lon in closed:
            q = (round(float(lat), snap_decimals), round(float(lon), snap_decimals))
            if not q_ring or q != q_ring[-1]:
                q_ring.append(q)
        if len(q_ring) >= 2 and q_ring[0] == q_ring[-1]:
            q_ring.pop()
        if len(q_ring) >= 3:
            q_ring.append(q_ring[0])
            q_rings.append(q_ring)
            all_verts.update(q_ring[:-1])

    if len(q_rings) <= 1:
        return rings

    # Split any segment that passes strictly through another ring's vertex (T-junction handling)
    verts_list = list(all_verts)
    split_rings: list[list[tuple[float, float]]] = []
    for qr in q_rings:
        new_r: list[tuple[float, float]] = []
        for i in range(len(qr) - 1):
            a = qr[i]
            b = qr[i + 1]
            new_r.append(a)
            mids: list[tuple[float, tuple[float, float]]] = []
            min_y = min(a[0], b[0]) - 2e-5
            max_y = max(a[0], b[0]) + 2e-5
            min_x = min(a[1], b[1]) - 2e-5
            max_x = max(a[1], b[1]) + 2e-5
            for v in verts_list:
                if v == a or v == b:
                    continue
                if min_y <= v[0] <= max_y and min_x <= v[1] <= max_x:
                    t = _point_on_segment_t(v, a, b)
                    if t is not None:
                        mids.append((t, v))
            if mids:
                mids.sort(key=lambda item: item[0])
                for _, mv in mids:
                    if mv != new_r[-1]:
                        new_r.append(mv)
        if new_r:
            new_r.append(new_r[0])
            split_rings.append(new_r)

    edge_counts: Counter[tuple[tuple[float, float], tuple[float, float]]] = Counter()
    for sr in split_rings:
        for i in range(len(sr) - 1):
            u, v = sr[i], sr[i + 1]
            if u != v:
                edge_counts[(u, v)] += 1

    # Cancel opposite internal half-edges (u->v against v->u)
    remaining: Counter[tuple[tuple[float, float], tuple[float, float]]] = Counter()
    for (u, v), cnt in edge_counts.items():
        if cnt <= 0:
            continue
        opp = edge_counts.get((v, u), 0)
        net = cnt - opp
        if net > 0:
            remaining[(u, v)] = net

    if not remaining:
        return rings

    adj: dict[tuple[float, float], list[tuple[float, float]]] = {}
    for (u, v), cnt in remaining.items():
        adj.setdefault(u, []).extend([v] * cnt)

    def _pick_outermost_next(
        prev: tuple[float, float],
        curr: tuple[float, float],
        cands: list[tuple[float, float]],
    ) -> int:
        if len(cands) == 1:
            return 0
        in_ang = math.atan2(curr[0] - prev[0], curr[1] - prev[1])
        best_i = 0
        best_turn = -1e9
        for idx, nxt in enumerate(cands):
            out_ang = math.atan2(nxt[0] - curr[0], nxt[1] - curr[1])
            # Relative right-most turn in (-pi, pi] keeps CCW outer boundary maximal
            diff = (out_ang - in_ang + math.pi) % math.tau - math.pi
            if diff > best_turn:
                best_turn = diff
                best_i = idx
        return best_i

    dissolved: list[list[tuple[float, float]]] = []
    while adj:
        start = min(adj.keys())
        nxt_list = adj.get(start)
        if not nxt_list:
            adj.pop(start, None)
            continue
        nxt = nxt_list.pop(0)
        if not nxt_list:
            adj.pop(start, None)

        walk: list[tuple[float, float]] = [start, nxt]
        prev = start
        curr = nxt
        guard = 0
        closed_ok = False
        while guard < 100000:
            guard += 1
            if curr == start:
                closed_ok = True
                break
            cands = adj.get(curr)
            if not cands:
                break
            pick_idx = _pick_outermost_next(prev, curr, cands)
            nx = cands.pop(pick_idx)
            if not cands:
                adj.pop(curr, None)
            walk.append(nx)
            prev, curr = curr, nx

        if closed_ok and len(walk) >= 4:
            # Remove strictly collinear vertices along dissolved straight boundaries
            pts = walk[:-1]
            pruned: list[tuple[float, float]] = []
            n_pts = len(pts)
            for idx in range(n_pts):
                a = pts[(idx - 1) % n_pts]
                b = pts[idx]
                c = pts[(idx + 1) % n_pts]
                v1y, v1x = b[0] - a[0], b[1] - a[1]
                v2y, v2x = c[0] - b[0], c[1] - b[1]
                cross = abs(v1x * v2y - v1y * v2x)
                dot = v1x * v2x + v1y * v2y
                if cross <= 1e-11 and dot > 0:
                    continue
                pruned.append(b)
            if len(pruned) >= 3:
                pruned.append(pruned[0])
                dissolved.append(pruned)
            else:
                dissolved.append(walk)

    if not dissolved:
        return rings

    scored = [(abs(_signed_area_lonlat(r)), r) for r in dissolved]
    scored.sort(key=lambda item: item[0], reverse=True)
    max_area = scored[0][0] if scored else 0.0
    filtered = [r for area, r in scored if max_area <= 0 or area >= max_area * 0.002]
    return (filtered or [r for _, r in scored])[:12]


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

    if len(rings) > 1 and not ward_part:
        rings = dissolve_adjacent_polygon_rings(rings)

    rings.sort(key=lambda r: abs(_signed_area_lonlat(r)) or len(r), reverse=True)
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
        # Match the code as its own token: a bare `*10*` glob also hits `N03-21_02_210101.json`
        # (the 2021-01-01 date suffix contains "10"), silently loading the wrong prefecture.
        token_re = re.compile(rf"(?:^|[^0-9]){re.escape(pref_code)}(?:[^0-9]|$)")
        for hit in sorted(n03_dir.glob("*.json")) + sorted(n03_dir.glob("*.geojson")):
            stem = re.sub(r"^N03-?\d{2}", "N03", hit.stem).replace("210101", "")
            if token_re.search(stem) and hit.is_file() and hit.stat().st_size > 0:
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
