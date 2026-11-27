"""National Diet Library (NDL) Digital Collections OpenSearch & IIIF public-domain fetcher."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from typing import Any

import requests

DEFAULT_ALLOWED_MARKERS = [
    "iiif_license",
    "publicdomain",
    "creativecommons.org/publicdomain",
    "保護期間満了",
]


def _extract_pid(text: str) -> str | None:
    if not text:
        return None
    m = re.search(r"(?:dl\.ndl\.go\.jp/(?:info:ndljp/)?pid/|info:ndljp/pid/)(\d+)", text)
    if m:
        return m.group(1)
    return None


def _is_ndl_license_allowed(license_val: str, allowed_markers: list[str]) -> bool:
    if not license_val:
        return False
    lowered = license_val.lower()
    return any(marker.lower() in lowered for marker in allowed_markers)


def _extract_year(text: str) -> str:
    m = re.search(r"\b(1[6-9]\d\d|20\d\d)\b", text or "")
    return m.group(1) if m else ""


def search_ndl_digital(
    query: str,
    opensearch_url: str = "https://ndlsearch.ndl.go.jp/api/opensearch",
    iiif_manifest_template: str = "https://www.dl.ndl.go.jp/api/iiif/{pid}/manifest.json",
    allowed_license_markers: list[str] | None = None,
    user_agent: str = "MapVideoStudio/1.0",
    timeout_sec: int = 20,
    used_urls: set[str] | None = None,
) -> dict[str, Any] | None:
    """Search NDL Digital Collections for public-domain / IIIF-open historical documents."""
    markers = allowed_license_markers or DEFAULT_ALLOWED_MARKERS
    headers = {"User-Agent": user_agent}
    params = {"cnt": 8, "mediatype": "digital", "any": query}

    resp = requests.get(opensearch_url, params=params, headers=headers, timeout=timeout_sec)
    resp.raise_for_status()
    root = ET.fromstring(resp.content)

    pids: list[tuple[str, str, str, str]] = []
    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        author = (item.findtext("author") or "").strip()
        pub_date = (item.findtext("pubDate") or "").strip()
        pid = _extract_pid(link)
        if not pid:
            for elem in item.iter():
                if elem.text:
                    pid = _extract_pid(elem.text)
                    if pid:
                        break
        if pid and all(p[0] != pid for p in pids):
            pids.append((pid, title, author, pub_date))

    for pid, item_title, item_author, pub_date in pids[:5]:
        manifest_url = iiif_manifest_template.format(pid=pid)
        try:
            m_resp = requests.get(manifest_url, headers=headers, timeout=timeout_sec)
            if m_resp.status_code != 200:
                continue
            manifest = m_resp.json()
        except Exception:  # noqa: BLE001
            continue

        license_str = str(manifest.get("license") or "")
        if not _is_ndl_license_allowed(license_str, markers):
            continue

        sequences = manifest.get("sequences") or []
        if not sequences:
            continue
        canvases = sequences[0].get("canvases") or []
        if not canvases:
            continue

        # Prefer interior page (2nd or 3rd canvas) to avoid plain covers when multi-page
        pick_idx = 1 if len(canvases) >= 3 else 0
        canvas = canvases[pick_idx]
        images = canvas.get("images") or []
        if not images:
            continue
        resource = images[0].get("resource") or {}
        service = resource.get("service") or {}
        service_id = service.get("@id") if isinstance(service, dict) else ""
        if service_id:
            download_url = f"{service_id.rstrip('/')}/full/1600,/0/default.jpg"
        else:
            download_url = str(resource.get("@id") or "")

        if not download_url or (used_urls and download_url in used_urls):
            continue

        page_url = f"https://dl.ndl.go.jp/pid/{pid}"
        title = str(manifest.get("label") or item_title or f"NDL PID {pid}")
        year = _extract_year(pub_date)
        metadata_entries = manifest.get("metadata") or []
        publisher = item_author or "国立国会図書館"
        for md in metadata_entries:
            lbl = str(md.get("label") or "")
            val = str(md.get("value") or "")
            if not year and ("出版年" in lbl or "Date" in lbl):
                year = _extract_year(val)
            if ("出版者" in lbl or "Publisher" in lbl or "作成者" in lbl) and val:
                publisher = val

        return {
            "source_platform": "国立国会図書館デジタルコレクション",
            "title": title,
            "page_url": page_url,
            "download_url": download_url,
            "author": publisher,
            "year": year,
            "license": "国立国会図書館デジタルコレクション（パブリックドメイン / IIIF自由利用）",
            "mime": "image/jpeg",
            "attribution_text": f"資料: {title}（国立国会図書館デジタルコレクション）",
        }

    return None
