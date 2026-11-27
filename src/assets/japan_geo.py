"""Japan archipelago simplified coastline coordinates (lat, lon) and Web Mercator helpers."""

from __future__ import annotations

import math

# Simplified real-world coastline polygons (lat, lon) for major Japanese islands
# Used as vector base layer and crisp overlay aligned with Web Mercator GSI tiles.
JAPAN_ISLANDS: list[dict[str, object]] = [
    {
        "name": "Hokkaido",
        "points": [
            (45.52, 141.94), (45.25, 142.30), (44.80, 142.65), (44.35, 143.35),
            (44.02, 144.27), (44.34, 145.33), (43.38, 145.82), (43.00, 144.38),
            (42.75, 143.65), (41.93, 143.24), (42.16, 142.77), (42.62, 141.60),
            (42.32, 140.98), (41.77, 140.73), (41.42, 140.09), (42.10, 139.88),
            (42.78, 140.23), (43.20, 140.48), (43.32, 141.00), (43.92, 141.65),
            (44.95, 141.72), (45.52, 141.94),
        ],
    },
    {
        "name": "Honshu",
        "points": [
            (41.54, 140.91), (41.25, 141.40), (40.51, 141.50), (39.64, 141.95),
            (38.90, 141.65), (38.27, 141.02), (37.82, 140.95), (36.98, 140.92),
            (36.32, 140.60), (35.73, 140.87), (35.15, 140.32), (34.92, 139.82),
            (35.30, 139.75), (35.63, 139.78), (35.44, 139.65), (35.12, 139.13),
            (34.68, 138.95), (35.02, 138.51), (34.62, 138.23), (34.68, 137.60),
            (34.72, 136.88), (35.07, 136.88), (34.48, 136.84), (33.45, 135.76),
            (34.23, 135.17), (34.69, 135.43), (34.65, 135.10), (34.55, 134.05),
            (34.38, 132.45), (33.95, 130.95), (34.42, 131.40), (34.90, 132.08),
            (35.47, 133.05), (35.50, 134.23), (35.65, 135.18), (35.78, 136.05),
            (36.56, 136.55), (37.40, 136.90), (36.78, 137.05), (36.97, 137.65),
            (37.17, 138.25), (37.92, 139.04), (38.90, 139.84), (39.72, 140.05),
            (40.00, 139.70), (40.82, 140.30), (41.20, 140.38), (41.54, 140.91),
        ],
    },
    {
        "name": "Shikoku",
        "points": [
            (34.34, 134.05), (34.18, 134.62), (33.83, 134.74), (33.24, 134.18),
            (33.55, 133.53), (32.73, 133.02), (33.22, 132.56), (33.44, 132.10),
            (33.85, 132.75), (34.12, 133.65), (34.34, 134.05),
        ],
    },
    {
        "name": "Kyushu",
        "points": [
            (33.95, 130.95), (33.60, 131.65), (33.24, 131.61), (32.58, 131.70),
            (31.91, 131.45), (31.38, 131.05), (31.02, 130.66), (31.60, 130.56),
            (31.32, 130.20), (32.05, 130.18), (32.75, 129.87), (33.17, 129.62),
            (33.59, 130.40), (33.95, 130.95),
        ],
    },
    {
        "name": "Okinawa",
        "points": [
            (26.87, 128.26), (26.58, 128.14), (26.15, 127.78), (26.08, 127.66),
            (26.35, 127.74), (26.66, 127.88), (26.87, 128.26),
        ],
    },
]


def latlon_to_world_pixel(lat: float, lon: float, zoom: int) -> tuple[float, float]:
    """Convert WGS84 (lat, lon) to Web Mercator global pixel coordinates (256px tiles)."""
    lat_clamped = max(-85.05112878, min(85.05112878, lat))
    sin_lat = math.sin(math.radians(lat_clamped))
    scale = 256.0 * (2**zoom)
    x = ((lon + 180.0) / 360.0) * scale
    y = (0.5 - math.log((1.0 + sin_lat) / (1.0 - sin_lat)) / (4.0 * math.pi)) * scale
    return x, y


def latlon_to_tile(lat: float, lon: float, zoom: int) -> tuple[int, int]:
    """Convert (lat, lon) to slippy-map XYZ tile indices (tx, ty)."""
    px, py = latlon_to_world_pixel(lat, lon, zoom)
    return int(px // 256), int(py // 256)


def project_to_canvas(
    lat: float,
    lon: float,
    center_lat: float,
    center_lon: float,
    zoom: int,
    canvas_width: int = 1920,
    canvas_height: int = 1080,
) -> tuple[float, float]:
    """Project (lat, lon) to 1920x1080 canvas coordinates centered on (center_lat, center_lon)."""
    cx, cy = latlon_to_world_pixel(center_lat, center_lon, zoom)
    px, py = latlon_to_world_pixel(lat, lon, zoom)
    return round((canvas_width / 2.0) + (px - cx), 2), round((canvas_height / 2.0) + (py - cy), 2)
