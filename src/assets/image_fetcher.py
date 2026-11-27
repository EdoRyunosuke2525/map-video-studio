"""Commercial-use / license-tracked free image fetcher (Wikimedia Commons, Pexels, Unsplash)."""

from __future__ import annotations

import html
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
from PIL import Image, ImageDraw, ImageFont


def _strip_html(value: str) -> str:
    text = re.sub(r"<[^>]+>", "", value or "")
    return html.unescape(text).strip()


def _is_license_allowed(license_name: str, allowed_prefixes: list[str]) -> bool:
    normalized = (license_name or "").strip().lower()
    if not normalized:
        return False
    return any(prefix.lower() in normalized for prefix in allowed_prefixes)


def _guess_extension(url: str, mime: str = "") -> str:
    if "png" in mime.lower():
        return ".png"
    if "webp" in mime.lower():
        return ".webp"
    path_ext = Path(urlparse(url).path).suffix.lower()
    if path_ext in {".jpg", ".jpeg", ".png", ".webp"}:
        return path_ext
    return ".jpg"


def _build_query_variants(query: str, caption: str = "") -> list[str]:
    """Generate progressively simpler search queries for Wikimedia Commons."""
    variants: list[str] = []
    words = [w for w in query.strip().split() if w]
    if words:
        variants.append(" ".join(words))
        if len(words) > 3:
            variants.append(" ".join(words[:3]))
        if len(words) > 2:
            variants.append(" ".join(words[:2]))
    if caption and caption.strip() and caption.strip() not in variants:
        variants.append(caption.strip()[:40])
    # Deduplicate while preserving order
    seen: set[str] = set()
    return [v for v in variants if not (v in seen or seen.add(v))]


def _load_jp_font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    """Load a system Japanese TrueType font when available, falling back to default."""
    candidates = [
        Path(r"C:\Windows\Fonts\YuGothB.ttc"),
        Path(r"C:\Windows\Fonts\meiryo.ttc"),
        Path(r"C:\Windows\Fonts\msgothic.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
    ]
    for font_path in candidates:
        if font_path.exists():
            try:
                return ImageFont.truetype(str(font_path), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def search_wikimedia_commons(
    query: str,
    api_url: str,
    user_agent: str,
    allowed_licenses: list[str],
    timeout_sec: int = 20,
    caption: str = "",
) -> dict[str, Any] | None:
    """Query Wikimedia Commons for a commercial-use compatible image."""
    headers = {"User-Agent": user_agent}
    for sub_query in _build_query_variants(query, caption=caption):
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": sub_query,
            "gsrnamespace": 6,
            "gsrlimit": 8,
            "prop": "imageinfo",
            "iiprop": "url|extmetadata|mime|size",
            "iiurlwidth": 1600,
        }
        resp = requests.get(api_url, params=params, headers=headers, timeout=timeout_sec)
        resp.raise_for_status()
        payload = resp.json()
        pages = payload.get("query", {}).get("pages", {})
        if not pages:
            continue

        for page in sorted(pages.values(), key=lambda p: p.get("index", 999)):
            infos = page.get("imageinfo") or []
            if not infos:
                continue
            info = infos[0]
            mime = info.get("mime", "")
            if mime not in {"image/jpeg", "image/png", "image/webp"}:
                continue
            width = int(info.get("width") or 0)
            if width < 400:
                continue
            extmeta = info.get("extmetadata", {})
            license_short = _strip_html(extmeta.get("LicenseShortName", {}).get("value", ""))
            if not _is_license_allowed(license_short, allowed_licenses):
                continue
            artist = _strip_html(extmeta.get("Artist", {}).get("value", "")) or "Unknown"
            download_url = info.get("thumburl") or info.get("url") or ""
            page_url = info.get("descriptionurl") or f"https://commons.wikimedia.org/wiki/{page.get('title', '')}"
            title = page.get("title", "").replace("File:", "")
            return {
                "source_platform": "Wikimedia Commons",
                "title": title,
                "page_url": page_url,
                "download_url": download_url,
                "author": artist,
                "license": license_short,
                "mime": mime,
                "attribution_text": f"Photo: {artist} / Wikimedia Commons ({license_short})",
            }
    return None


def search_pexels(query: str, api_key: str, timeout_sec: int = 20) -> dict[str, Any] | None:
    """Query Pexels API when PEXELS_API_KEY is configured."""
    resp = requests.get(
        "https://api.pexels.com/v1/search",
        headers={"Authorization": api_key},
        params={"query": query, "per_page": 3, "orientation": "landscape"},
        timeout=timeout_sec,
    )
    resp.raise_for_status()
    photos = resp.json().get("photos") or []
    if not photos:
        return None
    photo = photos[0]
    photographer = photo.get("photographer") or "Pexels Contributor"
    return {
        "source_platform": "Pexels",
        "title": photo.get("alt") or query,
        "page_url": photo.get("url", ""),
        "download_url": photo.get("src", {}).get("large2x") or photo.get("src", {}).get("large", ""),
        "author": photographer,
        "license": "Pexels License (Commercial use allowed)",
        "mime": "image/jpeg",
        "attribution_text": f"Photo: {photographer} / Pexels",
    }


def search_unsplash(query: str, access_key: str, timeout_sec: int = 20) -> dict[str, Any] | None:
    """Query Unsplash API when UNSPLASH_ACCESS_KEY is configured."""
    resp = requests.get(
        "https://api.unsplash.com/search/photos",
        headers={"Authorization": f"Client-ID {access_key}"},
        params={"query": query, "per_page": 3, "orientation": "landscape"},
        timeout=timeout_sec,
    )
    resp.raise_for_status()
    results = resp.json().get("results") or []
    if not results:
        return None
    item = results[0]
    user_name = item.get("user", {}).get("name") or "Unsplash Photographer"
    return {
        "source_platform": "Unsplash",
        "title": item.get("alt_description") or query,
        "page_url": item.get("links", {}).get("html", ""),
        "download_url": item.get("urls", {}).get("regular", ""),
        "author": user_name,
        "license": "Unsplash License (Commercial use allowed)",
        "mime": "image/jpeg",
        "attribution_text": f"Photo: {user_name} / Unsplash",
    }


def create_schematic_placeholder(
    output_path: Path,
    caption: str,
    query: str,
) -> dict[str, Any]:
    """Generate a dark documentary schematic visual card when offline or no photo matches."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (1280, 720), (16, 30, 48))
    draw = ImageDraw.Draw(img)

    # Subtle contour lines
    for radius in (120, 220, 320, 440):
        draw.ellipse(
            (640 - radius, 360 - int(radius * 0.65), 640 + radius, 360 + int(radius * 0.65)),
            outline=(38, 66, 98),
            width=2,
        )
    draw.rectangle((60, 60, 1220, 660), outline=(250, 204, 21), width=3)
    draw.rectangle((80, 80, 320, 130), fill=(250, 204, 21))

    font_badge = _load_jp_font(22)
    font_title = _load_jp_font(34)
    font_sub = _load_jp_font(22)
    draw.text((96, 92), "SCHEMATIC ARCHIVE", fill=(15, 23, 42), font=font_badge)
    draw.text((96, 310), (caption or query)[:48], fill=(248, 250, 252), font=font_title)
    draw.text((96, 370), f"Query: {query}", fill=(148, 163, 184), font=font_sub)
    img.save(output_path, format="PNG")

    return {
        "source_platform": "Local Schematic Generator",
        "title": caption or query,
        "page_url": "",
        "download_url": "",
        "author": "map-video-studio",
        "license": "Generated local schematic",
        "attribution_text": "イメージ（模式図）: 自動生成",
        "status": "fallback_generated",
    }


def fetch_scene_image(
    scene_id: str,
    query: str,
    caption: str,
    images_dir: Path,
    assets_config: dict[str, Any],
) -> dict[str, Any]:
    """Search configured free image sources, download image, and return credits record."""
    images_dir.mkdir(parents=True, exist_ok=True)
    timeout_sec = int(assets_config.get("request_timeout_sec", 20))
    enable_network = bool(assets_config.get("enable_network_fetch", True))

    candidate: dict[str, Any] | None = None
    if enable_network:
        wiki_cfg = assets_config.get("wikimedia", {})
        user_agent = str(wiki_cfg.get("user_agent", "MapVideoStudio/1.0"))
        for source in assets_config.get("image_sources", ["wikimedia"]):
            try:
                if source == "wikimedia":
                    candidate = search_wikimedia_commons(
                        query=query,
                        api_url=str(wiki_cfg.get("api_url", "https://commons.wikimedia.org/w/api.php")),
                        user_agent=user_agent,
                        allowed_licenses=list(
                            wiki_cfg.get(
                                "allowed_licenses",
                                ["Public domain", "PD", "CC0", "CC BY", "CC-BY", "CC BY-SA", "CC-BY-SA"],
                            )
                        ),
                        timeout_sec=timeout_sec,
                        caption=caption,
                    )
                elif source == "pexels":
                    key = os.environ.get(assets_config.get("pexels", {}).get("api_key_env", "PEXELS_API_KEY"), "")
                    if key:
                        candidate = search_pexels(query, key, timeout_sec=timeout_sec)
                elif source == "unsplash":
                    key = os.environ.get(
                        assets_config.get("unsplash", {}).get("api_key_env", "UNSPLASH_ACCESS_KEY"), ""
                    )
                    if key:
                        candidate = search_unsplash(query, key, timeout_sec=timeout_sec)
                if candidate and candidate.get("download_url"):
                    ext = _guess_extension(candidate["download_url"], candidate.get("mime", ""))
                    out_file = images_dir / f"{scene_id}{ext}"
                    img_resp = requests.get(
                        candidate["download_url"],
                        headers={"User-Agent": user_agent},
                        timeout=timeout_sec,
                    )
                    img_resp.raise_for_status()
                    out_file.write_bytes(img_resp.content)
                    return {
                        "scene_id": scene_id,
                        "query": query,
                        "local_path": f"04_assets/images/{out_file.name}",
                        "source_platform": candidate["source_platform"],
                        "title": candidate["title"],
                        "page_url": candidate["page_url"],
                        "download_url": candidate["download_url"],
                        "author": candidate["author"],
                        "license": candidate["license"],
                        "attribution_text": candidate["attribution_text"],
                        "status": "downloaded",
                    }
            except Exception:  # noqa: BLE001
                candidate = None
                continue

    fallback_path = images_dir / f"{scene_id}_schematic.png"
    meta = create_schematic_placeholder(fallback_path, caption=caption, query=query)
    return {
        "scene_id": scene_id,
        "query": query,
        "local_path": f"04_assets/images/{fallback_path.name}",
        **meta,
    }
