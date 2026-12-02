"""National Diet Library (NDL) Digital Collections fetcher (public-domain IIIF images).

Why this is not NDL Search OpenSearch any more: OpenSearch cannot filter by access
level, and almost every hit is "国立国会図書館内限定" (``permission.rule: ndl_only``),
whose IIIF manifest answers 404 ``checkResult: NG``. In 60+ runs not a single NDL image
was fetched. The Digital Collections item search (``POST /api/item/search``) takes a
``permission_facet: ["internet"]`` filter and returns each item's ``rights.code``
(``pdm`` = 保護期間満了), so we keep only internet-public, commercially usable items,
rank them by how well their *title* matches the scene, and pull the page image via IIIF.
"""

from __future__ import annotations

import re
import time
from typing import Any

import requests

DEFAULT_SEARCH_URL = "https://dl.ndl.go.jp/api/item/search"
DEFAULT_MANIFEST_TEMPLATE = "https://dl.ndl.go.jp/api/iiif/{pid}/manifest.json"
# pdm = Public Domain Mark (保護期間満了). Items published online *by permission*
# (rights code empty) are not cleared for commercial reuse and are skipped.
DEFAULT_ALLOWED_RIGHTS = ["pdm", "cc0", "ccby", "cc-by", "cc_by"]
VISUAL_TITLE_MARKERS = ("図", "絵", "写真", "地図", "画", "鳥瞰", "名所")
VISUAL_MATERIAL_TYPES = {"Map", "StillImage", "Picture", "Image"}

_CJK = re.compile(r"[㐀-鿿゠-ヿー々]+")
_MIN_INTERVAL_SEC = 1.0
_last_call = [0.0]


def _polite_wait() -> None:
    wait = _MIN_INTERVAL_SEC - (time.monotonic() - _last_call[0])
    if wait > 0:
        time.sleep(wait)
    _last_call[0] = time.monotonic()


def _extract_year(text: str) -> str:
    m = re.search(r"\b(1[6-9]\d\d|20\d\d)\b", text or "")
    return m.group(1) if m else ""


def _bigrams(text: str) -> set[str]:
    grams: set[str] = set()
    for run in _CJK.findall(text or ""):
        if len(run) == 1:
            continue
        grams.update(run[i : i + 2] for i in range(len(run) - 1))
    return grams


def search_keywords(*texts: str) -> list[str]:
    """Kanji/katakana runs (≥2 chars) usable as NDL keywords, longest first, deduplicated."""
    words: list[str] = []
    for text in texts:
        for part in re.split(r"[のとやへにでをがは・、。（）()「」『』\s:：]+", text or ""):
            for run in _CJK.findall(part):
                if len(run) >= 2 and run not in words and not run.endswith("イメージ"):
                    words.append(run)
    return words


def score_ndl_title(title: str, reference: str, material_type: str = "") -> float:
    """Share of the reference's kanji bigrams found in the item title (+ bonus for maps/figures)."""
    ref = _bigrams(reference)
    if not ref:
        return 0.0
    score = len(ref & _bigrams(title)) / len(ref)
    if material_type in VISUAL_MATERIAL_TYPES or any(m in (title or "") for m in VISUAL_TITLE_MARKERS):
        score += 0.15
    return round(score, 3)


def is_rights_allowed(code: str | None, allowed: list[str]) -> bool:
    norm = (code or "").strip().lower()
    if not norm or "nc" in norm.replace("ccby", "").replace("cc-by", "").replace("cc_by", ""):
        return False
    return norm in {a.lower() for a in allowed}


def _search_items(search_url: str, keyword: str, headers: dict[str, str], timeout_sec: int, size: int) -> list[dict]:
    body = {
        "keyword": keyword,
        "searchCode": "SIMPLE",
        "sortKey": "SCORE",
        "order": "DESC",
        "excludeVolumeNum": True,
        "pageNum": 0,
        "pageSize": size,
        "permission_facet": ["internet"],
    }
    _polite_wait()
    resp = requests.post(search_url, json=body, headers={**headers, "Content-Type": "application/json"}, timeout=timeout_sec)
    resp.raise_for_status()
    return [h.get("content") or {} for h in (resp.json().get("searchHits") or [])]


def _pick_canvas(canvases: list[dict], material_type: str) -> dict:
    # Single sheets (maps, prints) → first canvas; books → skip the plain cover.
    if material_type in VISUAL_MATERIAL_TYPES or len(canvases) <= 3:
        return canvases[0]
    return canvases[min(2, len(canvases) - 1)]


def search_ndl_digital(
    query: str,
    caption: str = "",
    search_url: str = DEFAULT_SEARCH_URL,
    iiif_manifest_template: str = DEFAULT_MANIFEST_TEMPLATE,
    allowed_rights_codes: list[str] | None = None,
    user_agent: str = "MapVideoStudio/1.0",
    timeout_sec: int = 20,
    used_urls: set[str] | None = None,
    min_score: float = 0.4,
    max_searches: int = 2,
) -> dict[str, Any] | None:
    """Find an internet-public, public-domain NDL item whose title matches the scene.

    ``query`` is usually ``document_meta.title`` (Japanese); ``caption`` the scene's
    ``image_caption``. Returns a candidate dict like the Commons fetcher, or ``None``.
    """
    allowed = allowed_rights_codes or DEFAULT_ALLOWED_RIGHTS
    headers = {"User-Agent": user_agent}
    reference = f"{query} {caption}"
    keywords = search_keywords(query, caption)
    searches: list[str] = []
    if keywords:
        searches.append(" ".join(keywords[:3]))
        if len(keywords) > 1:
            searches.append(max(keywords, key=len))
    seen: set[str] = set()
    ranked: list[tuple[float, dict]] = []
    for keyword in [s for s in searches if not (s in seen or seen.add(s))][:max_searches]:
        for item in _search_items(search_url, keyword, headers, timeout_sec, size=20):
            pid = str(item.get("itemId") or "")
            if not pid or any(pid == str(c.get("itemId")) for _, c in ranked):
                continue
            if (item.get("permission") or {}).get("rule") != "internet":
                continue
            if not is_rights_allowed((item.get("rights") or {}).get("code"), allowed):
                continue
            meta = item.get("meta") or {}
            title = (meta.get("0001Dtct") or [""])[0]
            material = (meta.get("0078Dk") or [""])[0]
            score = score_ndl_title(title, reference, material)
            if score >= min_score:
                ranked.append((score, item))
        if ranked and max(s for s, _ in ranked) >= 0.8:
            break

    for score, item in sorted(ranked, key=lambda pair: -pair[0])[:4]:
        pid = str(item["itemId"])
        meta = item.get("meta") or {}
        material = (meta.get("0078Dk") or [""])[0]
        try:
            _polite_wait()
            m_resp = requests.get(iiif_manifest_template.format(pid=pid), headers=headers, timeout=timeout_sec)
            if m_resp.status_code != 200:
                continue
            manifest = m_resp.json()
        except Exception:  # noqa: BLE001
            continue
        canvases = ((manifest.get("sequences") or [{}])[0] or {}).get("canvases") or []
        if not canvases:
            continue
        images = _pick_canvas(canvases, material).get("images") or []
        if not images:
            continue
        resource = images[0].get("resource") or {}
        service = resource.get("service") or {}
        service_id = service.get("@id") if isinstance(service, dict) else ""
        download_url = f"{service_id.rstrip('/')}/full/1600,/0/default.jpg" if service_id else str(resource.get("@id") or "")
        if not download_url or (used_urls and download_url in used_urls):
            continue

        title = (meta.get("0001Dtct") or [""])[0] or str(manifest.get("label") or f"NDL PID {pid}")
        publisher = (meta.get("0010Dtct") or meta.get("0020Dtct") or ["国立国会図書館"])[0]
        year = (
            _extract_year((meta.get("0059Dk") or [""])[0])
            or _extract_year(str((item.get("sindex") or {}).get("sortTemporal") or ""))
        )
        return {
            "source_platform": "国立国会図書館デジタルコレクション",
            "title": title,
            "page_url": f"https://dl.ndl.go.jp/pid/{pid}",
            "download_url": download_url,
            "author": publisher,
            "year": year,
            "license": "国立国会図書館デジタルコレクション（保護期間満了・インターネット公開）",
            "mime": "image/jpeg",
            "attribution_text": f"資料: {title}（国立国会図書館デジタルコレクション）",
            "relevance_score": score,
        }
    return None
