"""Structured YouTube upload metadata (out/youtube_metadata.json) and copy-paste helper (out/youtube_post.txt)."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.assets.description_builder import (
    build_youtube_description,
    detect_tts_credit,
    extract_chapters,
)
from src.config import PipelineConfig
from src.run_manager import RunPaths
from src.schema_validator import assert_valid_json

JST = timezone(timedelta(hours=9))

DEFAULT_CHANNEL_TAGS = [
    "地理",
    "歴史",
    "日本地理",
    "都市地理",
    "地図解説",
    "土地の理由",
    "地形",
    "歴史解説",
    "雑学",
    "教養",
    "ドキュメンタリー",
    "地方都市",
    "インフラ",
    "統計",
]


def _clamp_title(text: str, max_len: int = 100) -> str:
    clean = " ".join((text or "").split()).strip()
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1].rstrip("、・ ") + "…"


def generate_title_candidates(
    plan_data: dict[str, Any] | None,
    script_data: dict[str, Any],
    thumbnail_spec: dict[str, Any] | None = None,
) -> tuple[str, list[str]]:
    """Build primary CTR-optimized YouTube title and 3 title variations."""
    theme = (plan_data or {}).get("theme", {}) if isinstance(plan_data, dict) else {}
    base_title = str(theme.get("title") or script_data.get("video_title") or "なぜこの街は発展したのか").strip()
    target_place = str(theme.get("target_place") or script_data.get("target_place") or "").strip()
    region = str(theme.get("region") or "").strip()
    short_place = re.sub(r"[市町村区県都]$", "", target_place) if target_place else ""

    hook = str((thumbnail_spec or {}).get("top_hook") or "").strip()
    impact = str((thumbnail_spec or {}).get("bottom_impact") or "").strip()
    num_match = re.search(r"[0-9０-９.,]+(?:万人|億人|千人|人|km²|km|m|%|倍|年)", base_title + " " + impact)
    stat_str = num_match.group(0) if num_match else ""

    candidates: list[str] = [_clamp_title(base_title)]

    # Variant 2: Thumb hook combo + place
    if hook and impact:
        q_suffix = "？" if (thumbnail_spec or {}).get("question_mark_accent") and not impact.endswith(("？", "?")) else ""
        combo = f"{hook}{impact}{q_suffix}"
        if target_place and target_place not in combo and (short_place and short_place not in combo):
            combo = f"{combo}｜{target_place}の歴史と地形"
        else:
            combo = f"{combo}【土地の理由】"
        candidates.append(_clamp_title(combo))

    # Variant 3: Paradox + place/region framing
    if target_place:
        place_tag = f"{region}・{target_place}" if region and region not in target_place else target_place
        if stat_str:
            alt = f"なぜ{place_tag}に{stat_str}？地図と一次資料で辿る都市形成の理由"
        else:
            alt = f"なぜ{place_tag}は選ばれたのか？地形と歴史資料から紐解く街の成り立ち"
        candidates.append(_clamp_title(alt))

    # Variant 4: Analytical documentary phrasing
    if short_place:
        candidates.append(_clamp_title(f"【地理解説】{target_place or short_place}の謎を地形図と統計で徹底検証"))

    dedup: list[str] = []
    seen: set[str] = set()
    for c in candidates:
        if len(c) >= 5 and c not in seen:
            seen.add(c)
            dedup.append(c)

    # Guarantee at least 3 distinct candidates
    fallbacks = [
        _clamp_title(f"{base_title}【地図解説】"),
        _clamp_title(f"【地形と歴史】{target_place or '日本の都市'}が発展した本当の理由"),
        _clamp_title("なぜそこに街ができたのか？地理・歴史ドキュメンタリー"),
    ]
    for fb in fallbacks:
        if len(dedup) >= 3:
            break
        if fb not in seen:
            seen.add(fb)
            dedup.append(fb)

    return dedup[0], dedup[:3]


def generate_youtube_tags(
    plan_data: dict[str, Any] | None,
    script_data: dict[str, Any],
    thumbnail_spec: dict[str, Any] | None = None,
    *,
    default_tags: list[str] | None = None,
    max_tags: int = 24,
    max_total_chars: int = 460,
) -> list[str]:
    """Generate 15-25 relevant Japanese YouTube search tags respecting YouTube's character limit."""
    theme = (plan_data or {}).get("theme", {}) if isinstance(plan_data, dict) else {}
    target_place = str(theme.get("target_place") or script_data.get("target_place") or "").strip()
    region = str(theme.get("region") or "").strip()

    raw_candidates: list[str] = []
    if target_place:
        raw_candidates.append(target_place)
        stripped = re.sub(r"[市町村区]$", "", target_place).strip()
        if stripped and stripped != target_place:
            raw_candidates.append(stripped)
        raw_candidates.append(f"{stripped or target_place} 歴史")
        raw_candidates.append(f"{stripped or target_place} 地形")
    if region:
        raw_candidates.append(region)
        raw_candidates.append(f"{region} 地理")

    # Prioritize core channel discovery tags early before scene-level detail tokens
    for tag in (default_tags if default_tags is not None else DEFAULT_CHANNEL_TAGS)[:6]:
        raw_candidates.append(str(tag).strip())

    if thumbnail_spec:
        badge = str(thumbnail_spec.get("badge_text") or "").strip()
        callout = str(thumbnail_spec.get("map_callout") or "").strip()
        if 2 <= len(badge) <= 18:
            raw_candidates.append(badge)
        if 2 <= len(callout) <= 18:
            raw_candidates.append(callout)

    # Extract meaningful non-numeric topical tokens & region names from scenes
    numeric_unit_re = re.compile(
        r"^[約第]?[0-9０-９.,]+(?:\s*(?:%|％|パーセント|万人|億人|千人|人|km²|平方キロメートル|km|m|メートル|度|度以上|年|世紀|倍|件|選))?$"
    )
    for sc in script_data.get("scenes", [])[:24]:
        for tok in sc.get("highlight_tokens") or []:
            clean_tok = " ".join(str(tok).split()).strip("「」『』()（）・")
            if (
                2 <= len(clean_tok) <= 16
                and not clean_tok.isdigit()
                and not numeric_unit_re.match(clean_tok)
            ):
                raw_candidates.append(clean_tok)
        h_reg = str(sc.get("visual_spec", {}).get("highlight_region_name") or "").strip()
        if 2 <= len(h_reg) <= 16:
            raw_candidates.append(h_reg)

    for tag in (default_tags if default_tags is not None else DEFAULT_CHANNEL_TAGS)[6:]:
        raw_candidates.append(str(tag).strip())

    # Append curated secondary topical tags so count safely hits >= 15 even on minimal stub scripts
    for extra in (
        "日本の地形",
        "都市の歴史",
        "郷土史",
        "地理歴史",
        "防災",
        "交通網",
        "ゆっくり解説",
        "歴史ミステリー",
    ):
        raw_candidates.append(extra)

    tags: list[str] = []
    seen_lower: set[str] = set()
    total_chars = 0
    for item in raw_candidates:
        clean = " ".join((item or "").split()).strip()
        if not clean or len(clean) > 40:
            continue
        key = clean.lower()
        if key in seen_lower:
            continue
        added_cost = len(clean) + (1 if tags else 0)
        if total_chars + added_cost > max_total_chars:
            continue
        seen_lower.add(key)
        tags.append(clean)
        total_chars += added_cost
        if len(tags) >= max_tags:
            break

    return tags


def build_youtube_metadata(
    *,
    run_paths: RunPaths,
    plan_data: dict[str, Any] | None,
    script_data: dict[str, Any],
    timings_data: dict[str, Any] | None,
    sources_data: dict[str, Any],
    credits_data: dict[str, Any] | None = None,
    thumbnail_spec: dict[str, Any] | None = None,
    cfg: PipelineConfig | None = None,
) -> dict[str, Any]:
    """Assemble structured YouTube Data API v3 compatible upload metadata."""
    yt_cfg = cfg.raw.get("youtube", {}) if cfg is not None and isinstance(cfg.raw, dict) else {}
    category_id = str(yt_cfg.get("category_id") or "27")
    default_lang = str(yt_cfg.get("default_language") or "ja")
    default_audio_lang = str(yt_cfg.get("default_audio_language") or default_lang)
    privacy = str(yt_cfg.get("privacy_status") or "private")
    if privacy not in {"private", "unlisted", "public"}:
        privacy = "private"
    default_tags = yt_cfg.get("default_tags") if isinstance(yt_cfg.get("default_tags"), list) else None
    sw_credit = str(yt_cfg.get("software_credit") or "動画生成・モーショングラフィックス: Remotion / map-video-studio")

    voice_log = run_paths.logs_dir / "voice_log.json"
    description = build_youtube_description(
        plan_data=plan_data,
        script_data=script_data,
        timings_data=timings_data,
        sources_data=sources_data,
        credits_data=credits_data,
        cfg=cfg,
        voice_log_path=voice_log,
    )
    chapters = extract_chapters(script_data, timings_data)
    title, title_candidates = generate_title_candidates(plan_data, script_data, thumbnail_spec)
    tags = generate_youtube_tags(
        plan_data,
        script_data,
        thumbnail_spec,
        default_tags=default_tags,
    )
    tts_engine, tts_voice = detect_tts_credit(timings_data, cfg, voice_log_path=voice_log)

    map_sources: list[str] = []
    seen_map: set[str] = set()
    for src in sources_data.get("sources", []):
        if src.get("category") in {"modern_map", "aerial_photo", "historical_map"}:
            t = str(src.get("title") or "").strip()
            if t and t not in seen_map:
                seen_map.add(t)
                map_sources.append(t)

    return {
        "generated_at": datetime.now(JST).isoformat(),
        "run_id": run_paths.run_id,
        "title": title,
        "title_candidates": title_candidates,
        "description": description,
        "tags": tags,
        "category_id": category_id,
        "default_language": default_lang,
        "default_audio_language": default_audio_lang,
        "privacy_status": privacy,
        "chapters": chapters,
        "video_path": "out/video.mp4",
        "thumbnail_path": "out/thumbnail.png",
        "ai_disclosure": True,
        "credits_summary": {
            "tts_engine": tts_engine,
            "tts_voice": tts_voice,
            "map_sources": map_sources,
            "software": sw_credit,
        },
    }


def format_youtube_post_text(metadata: dict[str, Any]) -> str:
    """Render a copy-paste-ready human posting sheet combining title, tags, and description."""
    lines: list[str] = [
        "========================================",
        "YouTube 投稿用メタデータ（自動生成）",
        "========================================",
        "",
        "【推奨タイトル】",
        str(metadata.get("title", "")),
        "",
        "【タイトル候補（A/Bテスト・検討用）】",
    ]
    for idx, cand in enumerate(metadata.get("title_candidates", []), start=1):
        lines.append(f"{idx}. {cand}")

    lines.extend(
        [
            "",
            "【投稿設定】",
            f"・公開設定: {metadata.get('privacy_status', 'private')}",
            f"・カテゴリID: {metadata.get('category_id', '27')} / 言語: {metadata.get('default_language', 'ja')}",
            f"・動画ファイル: {metadata.get('video_path', 'out/video.mp4')}",
            f"・サムネイル: {metadata.get('thumbnail_path', 'out/thumbnail.png')}",
            "",
            "【タグ（カンマ区切り・YouTube Studio貼り付け用）】",
            ", ".join(metadata.get("tags", [])),
            "",
            "========================================",
            "【概要欄（そのままコピー＆ペースト可）】",
            "========================================",
            "",
            str(metadata.get("description", "")).rstrip(),
            "",
        ]
    )
    return "\n".join(lines)


def _read_json_if_exists(path: Path) -> dict[str, Any] | None:
    if path.is_file():
        return json.loads(path.read_text(encoding="utf-8"))
    return None


def write_youtube_metadata_outputs(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    *,
    plan_data: dict[str, Any] | None = None,
    script_data: dict[str, Any] | None = None,
    timings_data: dict[str, Any] | None = None,
    sources_data: dict[str, Any] | None = None,
    credits_data: dict[str, Any] | None = None,
    thumbnail_spec: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate, validate, and write description.txt, youtube_post.txt, and youtube_metadata.json."""
    script_obj = script_data or _read_json_if_exists(run_paths.script_file)
    if not script_obj:
        raise FileNotFoundError(f"02_script.json not found in {run_paths.root}")

    plan_obj = plan_data if plan_data is not None else _read_json_if_exists(run_paths.plan_file)
    timings_obj = timings_data if timings_data is not None else _read_json_if_exists(run_paths.timings_file)
    sources_obj = sources_data if sources_data is not None else (_read_json_if_exists(run_paths.sources_file) or {"sources": []})
    credits_obj = credits_data if credits_data is not None else _read_json_if_exists(run_paths.credits_file)
    thumb_obj = thumbnail_spec if thumbnail_spec is not None else _read_json_if_exists(run_paths.thumbnail_spec_file)

    metadata = build_youtube_metadata(
        run_paths=run_paths,
        plan_data=plan_obj,
        script_data=script_obj,
        timings_data=timings_obj,
        sources_data=sources_obj,
        credits_data=credits_obj,
        thumbnail_spec=thumb_obj,
        cfg=cfg,
    )

    schema_rel = cfg.schemas.get("youtube_metadata", "schemas/youtube_metadata.schema.json")
    schema_path = cfg.resolve_path(schema_rel)
    if schema_path.is_file():
        assert_valid_json(metadata, schema_path)

    run_paths.out_dir.mkdir(parents=True, exist_ok=True)
    run_paths.assets_dir.mkdir(parents=True, exist_ok=True)

    run_paths.description_file.write_text(metadata["description"], encoding="utf-8")
    run_paths.assets_description_file.write_text(metadata["description"], encoding="utf-8")
    run_paths.youtube_metadata_file.write_text(
        json.dumps(metadata, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    run_paths.youtube_post_file.write_text(
        format_youtube_post_text(metadata),
        encoding="utf-8",
    )
    return metadata
