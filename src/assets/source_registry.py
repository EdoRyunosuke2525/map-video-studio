"""Structured bibliographic & asset source registry builder (04_assets/sources.json)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

JST = timezone(timedelta(hours=9))

VALID_CATEGORIES = {
    "primary_document",
    "statistics",
    "historical_map",
    "modern_map",
    "aerial_photo",
    "archival_photo",
    "academic_paper",
    "local_history",
    "ai_illustration",
    "audio",
    "other",
}


def _normalize_category(raw: str, default: str = "other") -> str:
    val = (raw or "").strip().lower()
    return val if val in VALID_CATEGORIES else default


def _infer_geo_category(layer: str) -> str:
    if layer in {"ort_old10", "gazo1"}:
        return "historical_map"
    if layer in {"seamlessphoto", "esri_imagery", "viirs_black_marble"}:
        return "aerial_photo"
    if layer == "census_city_lights":
        return "statistics"
    return "modern_map"


def build_sources_registry(
    plan_data: dict[str, Any] | None,
    script_data: dict[str, Any],
    image_records: list[dict[str, Any]],
    geo_sources: list[dict[str, Any]],
    audio_records: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Consolidate and deduplicate all sources across plan, script, GIS, and downloaded assets."""
    now_iso = datetime.now(JST).isoformat()
    today_str = datetime.now(JST).strftime("%Y-%m-%d")

    merged: dict[tuple[str, str], dict[str, Any]] = {}

    def _add_entry(
        *,
        category: str,
        title: str,
        publisher: str,
        year: str,
        url: str,
        license_str: str,
        retrieved_at: str,
        scene_id: str | None = None,
        scene_ids: list[str] | None = None,
        local_path: str = "",
        notes: str = "",
        citation_text: str = "",
    ) -> None:
        clean_title = (title or "").strip()
        if not clean_title:
            return
        clean_pub = (publisher or "").strip()
        key = (clean_title.lower(), clean_pub.lower())
        existing = merged.get(key)
        incoming_scenes = list(scene_ids or [])
        if scene_id:
            incoming_scenes.append(scene_id)

        clean_citation = (citation_text or "").strip()
        if existing is None:
            dedup_scenes = sorted({s for s in incoming_scenes if s})
            entry_dict: dict[str, Any] = {
                "category": _normalize_category(category),
                "title": clean_title,
                "publisher_or_institution": clean_pub or "機関・発行元未記載",
                "year": (year or "").strip(),
                "url": (url or "").strip(),
                "license": (license_str or "").strip() or "出典明記・利用規約確認済み",
                "retrieved_at": (retrieved_at or today_str).strip(),
                "scene_ids": dedup_scenes,
                "local_path": local_path,
                "notes": notes.strip(),
            }
            if clean_citation:
                entry_dict["citation_text"] = clean_citation
            merged[key] = entry_dict
        else:
            for s in incoming_scenes:
                if s and s not in existing["scene_ids"]:
                    existing["scene_ids"].append(s)
            existing["scene_ids"].sort()
            if url and not existing["url"]:
                existing["url"] = url.strip()
            if year and not existing["year"]:
                existing["year"] = year.strip()
            if local_path and not existing["local_path"]:
                existing["local_path"] = local_path
            if clean_citation and not existing.get("citation_text"):
                existing["citation_text"] = clean_citation
            if notes and notes.strip() not in existing["notes"]:
                existing["notes"] = "; ".join(part for part in (existing["notes"], notes.strip()) if part)

    # 1. GIS & Map layers
    for gs in geo_sources:
        layer = gs.get("layer", "")
        gs_name = gs.get("name", "")
        if "国土地理院" in gs_name:
            gs_pub = "国土交通省 国土地理院"
        elif "NASA" in gs_name:
            gs_pub = "NASA EOSDIS GIBS"
        elif "総務省" in gs_name:
            gs_pub = "総務省統計局"
        elif "Esri" in gs_name:
            gs_pub = "Esri"
        elif "OpenStreetMap" in gs_name:
            gs_pub = "OpenStreetMap contributors"
        elif "国土数値情報" in gs_name:
            gs_pub = "国土交通省 国土数値情報"
        elif "Natural Earth" in gs_name:
            gs_pub = "Natural Earth"
        else:
            gs_pub = "map-video-studio"
        _add_entry(
            category=_infer_geo_category(layer),
            title=gs_name,
            publisher=gs_pub,
            year="",
            url=gs.get("url", ""),
            license_str=gs.get("license", ""),
            retrieved_at=gs.get("retrieved_at", today_str),
            scene_ids=list(gs.get("scene_ids", [])),
            local_path=gs.get("local_path", ""),
            notes=gs.get("notes", ""),
        )

    # 2. Plan primary_sources
    if plan_data:
        for ps in plan_data.get("primary_sources", []):
            _add_entry(
                category=ps.get("category", "primary_document"),
                title=ps.get("title", ""),
                publisher=ps.get("publisher_or_institution", ""),
                year=ps.get("year", ""),
                url=ps.get("url", ""),
                license_str="公的資料・一次出典参照",
                retrieved_at=today_str,
                notes=ps.get("notes", ""),
            )

    # 3. Script per-scene source_refs (plus fallback source_citation)
    for scene in script_data.get("scenes", []):
        sid = scene.get("scene_id", "")
        vspec = scene.get("visual_spec", {})
        refs = vspec.get("source_refs") or []
        if refs:
            for ref in refs:
                _add_entry(
                    category=ref.get("category", "primary_document"),
                    title=ref.get("title", ""),
                    publisher=ref.get("publisher_or_institution", ""),
                    year=ref.get("year", ""),
                    url=ref.get("url", ""),
                    license_str="一次資料・統計参照",
                    retrieved_at=today_str,
                    scene_id=sid,
                )
        elif vspec.get("source_citation"):
            cit = vspec["source_citation"].replace("出典:", "").replace("出典：", "").strip()
            if cit:
                _add_entry(
                    category="primary_document",
                    title=cit,
                    publisher=cit.split("・")[0].strip(),
                    year="",
                    url="",
                    license_str="一次資料・統計参照",
                    retrieved_at=today_str,
                    scene_id=sid,
                )

        doc_meta = vspec.get("document_meta") or {}
        if doc_meta.get("document_type") not in {None, "", "none"} and doc_meta.get("title"):
            _add_entry(
                category="historical_map" if doc_meta.get("document_type") == "old_map" else "primary_document",
                title=doc_meta["title"],
                publisher=doc_meta.get("publisher", ""),
                year=doc_meta.get("year", ""),
                url="",
                license_str="歴史資料・図版参照",
                retrieved_at=today_str,
                scene_id=sid,
            )

        lit_card = vspec.get("literature_card") or {}
        if isinstance(lit_card, dict) and (lit_card.get("source_title") or "").strip():
            raw_cat = (lit_card.get("source_category") or "").strip().lower()
            lit_cat = "primary_document" if raw_cat == "official_record" else _normalize_category(raw_cat, default="primary_document")
            note_parts = [
                (lit_card.get("page_or_section") or "").strip(),
                (lit_card.get("commentary_focus") or "").strip(),
            ]
            _add_entry(
                category=lit_cat,
                title=lit_card.get("source_title", ""),
                publisher=lit_card.get("author_or_institution", ""),
                year=lit_card.get("publication_year", ""),
                url=lit_card.get("source_url", ""),
                license_str="文献・一次資料引用（出典明記）",
                retrieved_at=(lit_card.get("accessed_year") or today_str),
                scene_id=sid,
                notes=" / ".join(p for p in note_parts if p),
                citation_text=lit_card.get("citation_text", ""),
            )

    # 4. Downloaded archival images / photos & AI/editorial illustrations
    for img in image_records:
        status = img.get("status", "")
        media_kind = img.get("media_kind", "")
        is_ai = bool(img.get("is_ai_generated")) or status == "ai_generated"

        if is_ai:
            gen_model = img.get("generation_model") or "Gemini Image"
            prompt_summary = (img.get("generation_prompt") or img.get("query") or "")[:140]
            _add_entry(
                category="ai_illustration",
                title=img.get("title") or img.get("query") or f"{img.get('scene_id', '')} AI図解",
                publisher=f"AI画像生成 ({gen_model})",
                year=img.get("year", ""),
                url="",
                license_str=img.get("license", "AI Generated Illustration"),
                retrieved_at=img.get("retrieved_at", today_str),
                scene_id=img.get("scene_id"),
                local_path=img.get("local_path", ""),
                notes=f"{img.get('attribution_text', 'イラスト: AI生成')} / プロンプト要約: {prompt_summary}",
            )
            continue

        if media_kind == "illustration" and status == "fallback_generated":
            prompt_summary = (img.get("generation_prompt") or img.get("query") or "")[:140]
            _add_entry(
                category="ai_illustration",
                title=img.get("title") or img.get("query") or f"{img.get('scene_id', '')} 模式図",
                publisher="map-video-studio（模式図生成）",
                year=img.get("year", ""),
                url="",
                license_str=img.get("license", "Generated local schematic illustration"),
                retrieved_at=img.get("retrieved_at", today_str),
                scene_id=img.get("scene_id"),
                local_path=img.get("local_path", ""),
                notes=f"{img.get('attribution_text', '模式図: ローカル図解生成')} / 要約: {prompt_summary}",
            )
            continue

        if status != "downloaded":
            continue

        cat = "ai_illustration" if media_kind == "illustration" else "archival_photo"
        _add_entry(
            category=cat,
            title=img.get("title") or img.get("query", ""),
            publisher=f"{img.get('author', 'Unknown')} ({img.get('source_platform', '')})".strip(),
            year=img.get("year", ""),
            url=img.get("page_url") or img.get("download_url", ""),
            license_str=img.get("license", ""),
            retrieved_at=img.get("retrieved_at", today_str),
            scene_id=img.get("scene_id"),
            local_path=img.get("local_path", ""),
            notes=img.get("attribution_text", ""),
        )

    # 5. Downloaded or user-placed BGM / SE audio credits
    for aud in audio_records or []:
        if aud.get("status") not in {"downloaded", "user_local", "reused_shared"}:
            continue
        _add_entry(
            category="audio",
            title=aud.get("title") or aud.get("query", "") or aud.get("role", ""),
            publisher=f"{aud.get('author', 'Unknown')} ({aud.get('source_platform', '')})".strip(),
            year="",
            url=aud.get("page_url") or aud.get("download_url", ""),
            license_str=aud.get("license", ""),
            retrieved_at=aud.get("retrieved_at", today_str),
            scene_id="global",
            local_path=aud.get("local_path", ""),
            notes=aud.get("attribution_text", ""),
        )

    sources_list = []
    for idx, item in enumerate(merged.values(), start=1):
        sources_list.append({"source_id": f"SRC-{idx:03d}", **item})

    return {
        "generated_at": now_iso,
        "video_title": script_data.get("video_title", ""),
        "target_place": script_data.get("target_place", ""),
        "sources": sources_list,
    }
