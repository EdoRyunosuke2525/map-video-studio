"""Generate @tochinoriyuu-style YouTube description text (out/description.txt)."""

from __future__ import annotations

from typing import Any


def _format_timestamp(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    mins, secs = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def _clean_single_line(text: str) -> str:
    return " ".join((text or "").split())


def _format_source_line(src: dict[str, Any]) -> str:
    pub = _clean_single_line(src.get("publisher_or_institution", ""))
    title = _clean_single_line(src.get("title", ""))
    year = _clean_single_line(src.get("year", ""))
    url = _clean_single_line(src.get("url", ""))
    lic = _clean_single_line(src.get("license", ""))
    notes = _clean_single_line(src.get("notes", ""))
    citation_text = _clean_single_line(src.get("citation_text", ""))
    scenes = [s for s in src.get("scene_ids", []) if s and s != "global"]

    head = f"・{pub}『{title}』" if pub and pub != title else f"・{title}"
    if year:
        head += f"（{year}）"
    meta_parts: list[str] = []
    if notes and notes not in head:
        meta_parts.append(notes)
    elif citation_text and title not in citation_text:
        meta_parts.append(citation_text)
    if lic:
        meta_parts.append(lic)
    if scenes:
        meta_parts.append(f"使用シーン: {', '.join(scenes)}")
    if meta_parts:
        head += f" [{' / '.join(meta_parts)}]"
    if url:
        head += f"\n  {url}"
    return head


def build_youtube_description(
    plan_data: dict[str, Any] | None,
    script_data: dict[str, Any],
    timings_data: dict[str, Any] | None,
    sources_data: dict[str, Any],
    credits_data: dict[str, Any] | None = None,
) -> str:
    """Format a documentary YouTube description with chapters, caveats, and grouped sources."""
    lines: list[str] = []
    title = script_data.get("video_title", "")
    lines.append(title)
    lines.append("")

    if plan_data:
        theme = plan_data.get("theme", {})
        if theme.get("hook_paradox"):
            lines.append(theme["hook_paradox"])
        if theme.get("yardstick_rule"):
            lines.append(f"【検証の物差し】{theme['yardstick_rule']}")
        lines.append("")

    # Chapter timestamps
    lines.append("■ チャプター（目次）")
    fps = float((timings_data or {}).get("fps") or 30)
    timing_by_scene = {
        s["scene_id"]: s for s in (timings_data or {}).get("scenes", [])
    }
    seen_chapters: set[int] = set()
    for sc in script_data.get("scenes", []):
        ch_no = int(sc.get("chapter_no", 0))
        if ch_no in seen_chapters:
            continue
        seen_chapters.add(ch_no)
        t_info = timing_by_scene.get(sc["scene_id"])
        ts = _format_timestamp((t_info["start_frame"] / fps) if t_info else 0.0)
        ch_title = sc.get("chapter_title") or ("導入" if ch_no == 0 else "まとめ")
        lines.append(f"{ts} {ch_title}")
    lines.append("")

    if plan_data and plan_data.get("epistemic_caveats"):
        lines.append("■ 検証上の注記・資料の限界")
        for caveat in plan_data["epistemic_caveats"]:
            lines.append(f"・{caveat}")
        lines.append("")

    sources = sources_data.get("sources", [])
    groups = [
        ("■ 地図・航空写真・標高データ", {"modern_map", "aerial_photo", "historical_map"}),
        ("■ 公文書・統計・一次資料", {"primary_document", "statistics"}),
        ("■ 自治体史・研究文献・その他資料", {"local_history", "academic_paper", "other"}),
        ("■ 写真・歴史資料クレジット", {"archival_photo"}),
        ("■ イラスト・図解クレジット", {"ai_illustration"}),
        ("■ BGM・効果音クレジット", {"audio"}),
    ]
    for heading, cats in groups:
        items = [s for s in sources if s.get("category") in cats]
        if not items:
            continue
        lines.append(heading)
        for item in items:
            lines.append(_format_source_line(item))
        lines.append("")

    # Also note any fallback-generated images or audio not already listed
    if credits_data:
        fallback_items = [
            img
            for img in credits_data.get("images", [])
            if img.get("status") not in {"downloaded", "ai_generated"}
            and img.get("media_kind") != "illustration"
        ]
        if fallback_items:
            lines.append("■ 参考図版（ローカル模式生成）")
            for img in fallback_items:
                lines.append(f"・{img.get('scene_id')}: {img.get('title')} ({img.get('attribution_text')})")
            lines.append("")
        fallback_audio = [
            aud for aud in credits_data.get("audio", []) if aud.get("status") != "downloaded"
        ]
        if fallback_audio:
            lines.append("■ BGM・効果音（ローカル生成音源）")
            for aud in fallback_audio:
                lines.append(f"・{aud.get('role')}: {aud.get('title')} ({aud.get('attribution_text')})")
            lines.append("")

    return "\n".join(lines).rstrip() + "\n"
