"""Commercial-use / license-tracked free image & historical document fetcher."""

from __future__ import annotations

import html
import os
import re
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
from PIL import Image, ImageDraw, ImageFont

from src.assets.image_relevance import caption_keywords, is_acceptable, score_candidate
from src.assets.ndl_fetcher import search_ndl_digital
from src.assets.text_layout import estimate_text_em, fit_text

JST = timezone(timedelta(hours=9))


def _strip_html(value: str) -> str:
    text = re.sub(r"<[^>]+>", "", value or "")
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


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


def _extract_year(text: str) -> str:
    m = re.search(r"\b(1[6-9]\d\d|20\d\d)\b", text or "")
    return m.group(1) if m else ""


_WARD_TOKEN_RE = re.compile(r"^[A-Za-z]+-ku$", re.IGNORECASE)


def _build_query_variants(query: str, caption: str = "") -> list[str]:
    """Generate progressively simpler search queries for Wikimedia Commons / NDL."""
    variants: list[str] = []
    words = [w for w in query.strip().split() if w]
    if words:
        variants.append(" ".join(words))
        # Ward tokens ("Kita-ku") lure unrelated ward facilities ("Okayama Kita police station").
        no_ward = [w for w in words if not _WARD_TOKEN_RE.match(w)]
        if no_ward and len(no_ward) < len(words):
            variants.append(" ".join(no_ward))
        if len(words) > 3:
            variants.append(" ".join(words[:3]))
        if len(words) > 2:
            variants.append(" ".join(words[:2]))
    jp_kws = caption_keywords(caption)
    if jp_kws:
        jp_short = " ".join(jp_kws[:3])
        if jp_short not in variants:
            variants.append(jp_short)
    if caption and caption.strip() and caption.strip() not in variants:
        variants.append(caption.strip()[:40])
    seen: set[str] = set()
    return [v for v in variants if not (v in seen or seen.add(v))]


@lru_cache(maxsize=64)
def _load_jp_font(size: int) -> ImageFont.ImageFont | ImageFont.FreeTypeFont:
    candidates = [
        Path(r"C:\Windows\Fonts\YuGothB.ttc"),
        Path(r"C:\Windows\Fonts\meiryo.ttc"),
        Path(r"C:\Windows\Fonts\msgothic.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"),
        Path("/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"),
    ]
    for font_path in candidates:
        if font_path.exists():
            try:
                return ImageFont.truetype(str(font_path), size=size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # Pillow < 10.1
        return ImageFont.load_default()


def _measure_with_font(text: str, size: int) -> float:
    font = _load_jp_font(size)
    try:
        return float(font.getlength(text))
    except AttributeError:  # pragma: no cover - bitmap default font
        return estimate_text_em(text) * size


def _verify_image_bytes(content: bytes) -> bool:
    if not content or len(content) < 32:
        return False
    try:
        with Image.open(BytesIO(content)) as img:
            img.verify()
        return True
    except Exception:  # noqa: BLE001
        return False


_COMMONS_MIN_INTERVAL_SEC = 1.0
_commons_last_call = [0.0]


def _commons_api_get(api_url: str, params: dict[str, Any], headers: dict[str, str], timeout_sec: int) -> dict[str, Any]:
    """GET the Commons API politely: ≥1 s between calls, honouring 429 + Retry-After."""
    resp = None
    for attempt in range(4):
        wait = _COMMONS_MIN_INTERVAL_SEC - (time.monotonic() - _commons_last_call[0])
        if wait > 0:
            time.sleep(wait)
        resp = requests.get(api_url, params=params, headers=headers, timeout=timeout_sec)
        _commons_last_call[0] = time.monotonic()
        if getattr(resp, "status_code", 200) != 429:
            break
        retry_after = str(getattr(resp, "headers", {}).get("Retry-After", "") or "")
        time.sleep(min(30.0, float(retry_after)) if retry_after.isdigit() else 3.0 * (attempt + 1) ** 2)
    resp.raise_for_status()
    return resp.json()


def search_wikimedia_commons(
    query: str,
    api_url: str,
    user_agent: str,
    allowed_licenses: list[str],
    timeout_sec: int = 20,
    caption: str = "",
    used_urls: set[str] | None = None,
    min_score: float = 0.34,
    early_accept_score: float = 0.8,
    rejected: list[dict[str, Any]] | None = None,
    media_kind: str = "",
) -> dict[str, Any] | None:
    """Query Wikimedia Commons for a commercial-use compatible, *relevant* image.

    Every hit of every query variant is scored against the full query and caption
    (`src/assets/image_relevance.py`); the best acceptable hit wins. Wrong-place /
    foreign hits and hits covering too little of the query are never returned —
    the caller then tries the next source or renders a reference plate. Rejected hits
    are appended to ``rejected`` (title + reason) for the assets log.
    """
    headers = {"User-Agent": user_agent}
    best: dict[str, Any] | None = None
    seen_titles: set[str] = set()
    for sub_query in _build_query_variants(query, caption=caption):
        params = {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": sub_query,
            "gsrnamespace": 6,
            "gsrlimit": 15,
            "prop": "imageinfo",
            "iiprop": "url|extmetadata|mime|size",
            "iiurlwidth": 1600,
        }
        payload = _commons_api_get(api_url, params, headers, timeout_sec)
        pages = payload.get("query", {}).get("pages", {})
        if not pages:
            continue

        for page in sorted(pages.values(), key=lambda p: p.get("index", 999)):
            if page.get("title", "") in seen_titles:
                continue
            seen_titles.add(page.get("title", ""))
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
            download_url = info.get("thumburl") or info.get("url") or ""
            page_url = info.get("descriptionurl") or f"https://commons.wikimedia.org/wiki/{page.get('title', '')}"
            if not download_url or (used_urls and (download_url in used_urls or page_url in used_urls)):
                continue

            artist = _strip_html(extmeta.get("Artist", {}).get("value", "")) or "Unknown"
            date_orig = _strip_html(extmeta.get("DateTimeOriginal", {}).get("value", ""))
            year = _extract_year(date_orig) or _extract_year(page.get("title", ""))
            title = page.get("title", "").replace("File:", "")
            scored = score_candidate(
                query,
                title=title,
                description=_strip_html(extmeta.get("ImageDescription", {}).get("value", "")),
                categories=_strip_html(extmeta.get("Categories", {}).get("value", "")),
                object_name=_strip_html(extmeta.get("ObjectName", {}).get("value", "")),
                caption=caption,
                width=width,
                height=int(info.get("height") or 0),
                media_kind=media_kind,
            )
            if not is_acceptable(scored, min_score):
                if rejected is not None:
                    rejected.append(
                        {"title": title, "score": scored["score"], "reason": scored["reject"] or "low_relevance"}
                    )
                continue
            hit = {
                "source_platform": "Wikimedia Commons",
                "title": title,
                "page_url": page_url,
                "download_url": download_url,
                "author": artist,
                "year": year,
                "license": license_short,
                "mime": mime,
                "attribution_text": f"資料・写真: {artist} / Wikimedia Commons ({license_short})",
                "relevance_score": scored["score"],
            }
            if best is None or hit["relevance_score"] > best["relevance_score"]:
                best = hit
        if best is not None and best["relevance_score"] >= early_accept_score:
            break
    return best


def search_pexels(
    query: str,
    api_key: str,
    timeout_sec: int = 20,
    used_urls: set[str] | None = None,
) -> dict[str, Any] | None:
    """Query Pexels API when PEXELS_API_KEY is configured."""
    resp = requests.get(
        "https://api.pexels.com/v1/search",
        headers={"Authorization": api_key},
        params={"query": query, "per_page": 5, "orientation": "landscape"},
        timeout=timeout_sec,
    )
    resp.raise_for_status()
    photos = resp.json().get("photos") or []
    for photo in photos:
        download_url = photo.get("src", {}).get("large2x") or photo.get("src", {}).get("large", "")
        page_url = photo.get("url", "")
        if not download_url or (used_urls and download_url in used_urls):
            continue
        photographer = photo.get("photographer") or "Pexels Contributor"
        return {
            "source_platform": "Pexels",
            "title": photo.get("alt") or query,
            "page_url": page_url,
            "download_url": download_url,
            "author": photographer,
            "year": "",
            "license": "Pexels License (Commercial use allowed)",
            "mime": "image/jpeg",
            "attribution_text": f"Photo: {photographer} / Pexels",
        }
    return None


def search_unsplash(
    query: str,
    access_key: str,
    timeout_sec: int = 20,
    used_urls: set[str] | None = None,
) -> dict[str, Any] | None:
    """Query Unsplash API when UNSPLASH_ACCESS_KEY is configured."""
    resp = requests.get(
        "https://api.unsplash.com/search/photos",
        headers={"Authorization": f"Client-ID {access_key}"},
        params={"query": query, "per_page": 5, "orientation": "landscape"},
        timeout=timeout_sec,
    )
    resp.raise_for_status()
    results = resp.json().get("results") or []
    for item in results:
        download_url = item.get("urls", {}).get("regular", "")
        page_url = item.get("links", {}).get("html", "")
        if not download_url or (used_urls and download_url in used_urls):
            continue
        user_name = item.get("user", {}).get("name") or "Unsplash Photographer"
        return {
            "source_platform": "Unsplash",
            "title": item.get("alt_description") or query,
            "page_url": page_url,
            "download_url": download_url,
            "author": user_name,
            "year": _extract_year(item.get("created_at", "")),
            "license": "Unsplash License (Commercial use allowed)",
            "mime": "image/jpeg",
            "attribution_text": f"Photo: {user_name} / Unsplash",
        }
    return None


# Plate geometry: text is confined to a central "card-safe" column so that even when the
# 16:9 plate is shown inside a narrow comparison card (or centre-cropped to ~4:3) nothing
# touches the frame edge.
PLATE_W, PLATE_H = 1280, 720
PLATE_SAFE_X0, PLATE_SAFE_X1 = 176, 1104


def layout_placeholder_text(
    title: str,
    publisher_line: str,
    query_line: str,
) -> dict[str, Any]:
    """Compute fitted font sizes and wrapped lines for a reference plate (pure, testable)."""
    max_w = PLATE_SAFE_X1 - PLATE_SAFE_X0
    title_fit = fit_text(title, max_width=max_w, max_lines=3, max_size=46, min_size=26, measure_at=_measure_with_font)
    pub_fit = fit_text(publisher_line, max_width=max_w, max_lines=2, max_size=26, min_size=20, measure_at=_measure_with_font)
    query_fit = fit_text(query_line, max_width=max_w, max_lines=2, max_size=22, min_size=18, measure_at=_measure_with_font)
    return {"title": title_fit, "publisher": pub_fit, "query": query_fit, "max_width": max_w}


def create_schematic_placeholder(
    output_path: Path,
    caption: str,
    query: str,
    document_meta: dict[str, Any] | None = None,
    media_kind: str = "photo",
) -> dict[str, Any]:
    """Generate a clean editorial archival plate card when offline or no licensed match is found."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (PLATE_W, PLATE_H), (245, 243, 238))
    draw = ImageDraw.Draw(img)

    for radius in (120, 220, 320, 440):
        draw.ellipse(
            (640 - radius, 360 - int(radius * 0.65), 640 + radius, 360 + int(radius * 0.65)),
            outline=(215, 211, 202),
            width=2,
        )
    draw.rectangle((48, 48, PLATE_W - 48, PLATE_H - 48), outline=(203, 210, 217), width=3)
    draw.rectangle((64, 64, PLATE_W - 64, PLATE_H - 64), outline=(148, 163, 184), width=1)

    doc_title = str((document_meta or {}).get("title") or caption or query or "参考図版")
    doc_pub = str((document_meta or {}).get("publisher") or "")
    doc_year = str((document_meta or {}).get("year") or "")
    badge_text = "参考資料（イメージ）" if doc_pub else "参考イメージ"
    pub_line = f"機関・資料: {doc_pub} ({doc_year})".strip() if (doc_pub or doc_year) else ""
    query_line = ""  # the romaji search query is an internal detail, never shown on screen

    layout = layout_placeholder_text(doc_title, pub_line, query_line)

    # Badge: measured, centred inside the safe column.
    badge_size = 22
    badge_w = _measure_with_font(badge_text, badge_size)
    badge_x0 = (PLATE_W - badge_w) / 2 - 20
    draw.rectangle((badge_x0, 112, badge_x0 + badge_w + 40, 158), fill=(22, 32, 44))
    draw.text((badge_x0 + 20, 135), badge_text, fill=(229, 179, 36), font=_load_jp_font(badge_size), anchor="lm")

    blocks: list[tuple[list[str], int, tuple[int, int, int], float]] = []
    t = layout["title"]
    blocks.append((t.lines, t.size, (22, 32, 44), 1.32))
    if layout["publisher"].lines:
        blocks.append((layout["publisher"].lines, layout["publisher"].size, (43, 95, 143), 1.35))
    if layout["query"].lines:
        blocks.append((layout["query"].lines, layout["query"].size, (71, 85, 105), 1.35))

    gap = 26
    total_h = sum(len(lines) * size * lh for lines, size, _, lh in blocks) + gap * (len(blocks) - 1)
    y = max(190.0, (PLATE_H - total_h) / 2 + 40)
    for lines, size, color, lh in blocks:
        font = _load_jp_font(size)
        for line in lines:
            draw.text((PLATE_W / 2, y + size / 2), line, fill=color, font=font, anchor="mm")
            y += size * lh
        y += gap
    img.save(output_path, format="PNG")

    return {
        "source_platform": "Local Archival Plate",
        "title": doc_title,
        "page_url": "",
        "download_url": "",
        "author": doc_pub or "map-video-studio",
        "year": doc_year,
        "license": "Generated local archival reference",
        "attribution_text": "参考図版（模式）: 一次資料書誌に基づくローカル生成",
        "retrieved_at": datetime.now(JST).strftime("%Y-%m-%d"),
        "status": "fallback_generated",
        "media_kind": media_kind,
        "is_ai_generated": False,
    }


def fetch_scene_image(
    scene_id: str,
    query: str,
    caption: str,
    images_dir: Path,
    assets_config: dict[str, Any],
    role: str = "primary",
    prefer_documents: bool = False,
    document_meta: dict[str, Any] | None = None,
    used_urls: set[str] | None = None,
    media_kind: str = "photo",
) -> dict[str, Any]:
    """Search configured free image / archival document sources, download, and return credit record."""
    images_dir.mkdir(parents=True, exist_ok=True)
    timeout_sec = int(assets_config.get("request_timeout_sec", 20))
    enable_network = bool(assets_config.get("enable_network_fetch", True))
    retrieved_today = datetime.now(JST).strftime("%Y-%m-%d")
    stem_name = scene_id if role == "primary" else f"{scene_id}_{role}"

    source_order = (
        assets_config.get("document_sources", ["ndl", "wikimedia"])
        if prefer_documents
        else assets_config.get("image_sources", ["wikimedia", "pexels", "unsplash"])
    )

    candidate: dict[str, Any] | None = None
    rejected: list[dict[str, Any]] = []
    relevance_cfg = assets_config.get("image_relevance", {}) or {}
    min_score = float(relevance_cfg.get("min_score", 0.34))
    early_accept = float(relevance_cfg.get("early_accept_score", 0.8))
    if enable_network:
        wiki_cfg = assets_config.get("wikimedia", {})
        ndl_cfg = assets_config.get("ndl", {})
        user_agent = str(wiki_cfg.get("user_agent", "MapVideoStudio/1.0"))

        for source in source_order:
            try:
                if source == "ndl":
                    ndl_query = (document_meta or {}).get("title") or query
                    candidate = search_ndl_digital(
                        query=ndl_query,
                        caption=caption,
                        search_url=str(ndl_cfg.get("search_url", "https://dl.ndl.go.jp/api/item/search")),
                        iiif_manifest_template=str(
                            ndl_cfg.get("iiif_manifest_template", "https://dl.ndl.go.jp/api/iiif/{pid}/manifest.json")
                        ),
                        allowed_rights_codes=list(ndl_cfg.get("allowed_rights_codes", []) or []) or None,
                        user_agent=user_agent,
                        timeout_sec=timeout_sec,
                        used_urls=used_urls,
                        min_score=float(ndl_cfg.get("min_score", 0.4)),
                    )
                elif source == "wikimedia":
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
                        used_urls=used_urls,
                        min_score=min_score,
                        early_accept_score=early_accept,
                        rejected=rejected,
                        media_kind=media_kind,
                    )
                elif source == "pexels":
                    key = os.environ.get(assets_config.get("pexels", {}).get("api_key_env", "PEXELS_API_KEY"), "")
                    if key:
                        candidate = search_pexels(query, key, timeout_sec=timeout_sec, used_urls=used_urls)
                elif source == "unsplash":
                    key = os.environ.get(
                        assets_config.get("unsplash", {}).get("api_key_env", "UNSPLASH_ACCESS_KEY"), ""
                    )
                    if key:
                        candidate = search_unsplash(query, key, timeout_sec=timeout_sec, used_urls=used_urls)

                if candidate and candidate.get("download_url"):
                    img_resp = requests.get(
                        candidate["download_url"],
                        headers={"User-Agent": user_agent},
                        timeout=timeout_sec,
                    )
                    img_resp.raise_for_status()
                    if not _verify_image_bytes(img_resp.content):
                        candidate = None
                        continue

                    ext = _guess_extension(candidate["download_url"], candidate.get("mime", ""))
                    out_file = images_dir / f"{stem_name}{ext}"
                    out_file.write_bytes(img_resp.content)
                    if used_urls is not None:
                        used_urls.add(candidate["download_url"])
                        if candidate.get("page_url"):
                            used_urls.add(candidate["page_url"])
                    return {
                        "scene_id": scene_id,
                        "role": role,
                        "query": query,
                        "local_path": f"04_assets/images/{out_file.name}",
                        "source_platform": candidate["source_platform"],
                        "title": candidate["title"],
                        "page_url": candidate["page_url"],
                        "download_url": candidate["download_url"],
                        "author": candidate["author"],
                        "year": candidate.get("year", ""),
                        "license": candidate["license"],
                        "attribution_text": candidate["attribution_text"],
                        "retrieved_at": retrieved_today,
                        "status": "downloaded",
                        "media_kind": media_kind,
                        "is_ai_generated": False,
                        **(
                            {"relevance_score": float(candidate["relevance_score"])}
                            if "relevance_score" in candidate
                            else {}
                        ),
                        "rejected_candidates": len(rejected),
                    }
            except Exception:  # noqa: BLE001
                candidate = None
                continue

    fallback_path = images_dir / f"{stem_name}_schematic.png"
    meta = create_schematic_placeholder(
        fallback_path,
        caption=caption,
        query=query,
        document_meta=document_meta,
        media_kind=media_kind,
    )
    return {
        "scene_id": scene_id,
        "role": role,
        "query": query,
        "local_path": f"04_assets/images/{fallback_path.name}",
        **meta,
        "rejected_candidates": len(rejected),
    }
