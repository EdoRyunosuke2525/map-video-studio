"""Structured YouTube upload metadata (out/youtube_metadata.json) and copy-paste helper (out/youtube_post.txt)."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from src.assets.description_builder import (
    build_pinned_comment_memo,
    build_youtube_description,
    extract_chapters,
    summarize_credits,
)
from src.config import PipelineConfig
from src.run_manager import RunPaths
from src.schema_validator import assert_valid_json

JST = timezone(timedelta(hours=9))

DEFAULT_CHANNEL_TAGS = [
    "見えてくる地理",
    "日本地理",
    "都市地理",
    "日本の地形",
    "地理",
    "歴史",
]

_IGNORED_TAG_TOKENS = {
    "三つの手がかり",
    "二つの物差し",
    "この土地の理由",
    "土地の理由",
    "検証の物差し",
    "導入",
    "まとめ",
    "急斜面",
    "天然の防波堤",
    "ゆっくり解説",
    "歴史ミステリー",
}


def _clamp_title(text: str, max_len: int = 100) -> str:
    clean = " ".join((text or "").split()).strip()
    if len(clean) <= max_len:
        return clean
    return clean[: max_len - 1].rstrip("、・ ") + "…"


def _extract_clean_region_tags(region_raw: str) -> list[str]:
    clean = " ".join((region_raw or "").split()).strip()
    if not clean:
        return []
    out: list[str] = []
    # Extract prefecture/area inside parentheses e.g. "九州地方（長崎県）" -> ["長崎県", "九州"]
    for inner in re.findall(r"[（(]([^）)]+)[）)]", clean):
        part = inner.strip()
        if part:
            out.append(part)
    outer = re.sub(r"[（(][^）)]*[）)]", "", clean).strip()
    outer = re.sub(r"地方$", "", outer).strip()
    if outer:
        out.append(outer)
    return list(dict.fromkeys(out))


def generate_title_candidates(
    plan_data: dict[str, Any] | None,
    script_data: dict[str, Any],
    thumbnail_spec: dict[str, Any] | None = None,
) -> tuple[str, list[str]]:
    """Build primary CTR-optimized YouTube title and 3 title variations."""
    theme = (plan_data or {}).get("theme", {}) if isinstance(plan_data, dict) else {}
    base_title = str(theme.get("title") or script_data.get("video_title") or "なぜこの街は発展したのか").strip()
    target_place = str(theme.get("target_place") or script_data.get("target_place") or "").strip()
    format_type = str(theme.get("format_type") or script_data.get("format_type") or "").strip()
    featured_places = [
        str(p).strip()
        for p in (theme.get("featured_places") or script_data.get("featured_places") or [])
        if str(p).strip()
    ]
    is_listicle = format_type == "multi_city_list" or bool(re.search(r"[0-9０-９]+選", base_title))
    region_parts = _extract_clean_region_tags(str(theme.get("region") or ""))
    clean_region = region_parts[0] if region_parts else ""
    short_place = re.sub(r"[市町村区県都]$", "", target_place) if target_place else ""

    hook = str((thumbnail_spec or {}).get("top_hook") or "").strip()
    impact = str((thumbnail_spec or {}).get("bottom_impact") or "").strip()
    num_match = re.search(r"[0-9０-９.,]+(?:万人|億人|千人|人|km²|km|m|%|倍|年)", base_title + " " + impact)
    stat_str = num_match.group(0) if num_match else ""

    candidates: list[str] = [_clamp_title(base_title)]

    # Variant 2: Thumb hook combo + place (or listicle framing)
    if hook and impact:
        q_suffix = "？" if (thumbnail_spec or {}).get("question_mark_accent") and not impact.endswith(("？", "?")) else ""
        combo = f"{hook}{impact}{q_suffix}"
        if is_listicle:
            places_hint = "・".join(featured_places[:3])
            combo = f"{combo}（{places_hint}ほか）【地理解説】" if places_hint else f"{combo}【日本の都市比較】"
        elif target_place and target_place not in combo and (short_place and short_place not in combo):
            combo = f"{combo}｜{target_place}の歴史と地形"
        else:
            combo = f"{combo}【地理・歴史解説】"
        candidates.append(_clamp_title(combo))

    # Variant 3: Listicle / Paradox framing
    if is_listicle:
        list_n = re.search(r"([0-9０-９]+選)", base_title)
        n_tag = list_n.group(1) if list_n else (f"{len(featured_places)}選" if featured_places else "まとめ")
        places_preview = "・".join(featured_places[:3])
        if places_preview:
            candidates.append(_clamp_title(f"【日本地理{n_tag}】{places_preview}…地図で見える共通の理由"))
        candidates.append(_clamp_title(f"{base_title}｜地形と歴史データで徹底比較"))
    elif target_place:
        place_tag = f"{clean_region}・{target_place}" if clean_region and clean_region not in target_place else target_place
        if stat_str:
            alt = f"なぜ{place_tag}に{stat_str}？地図と一次資料で辿る都市形成の理由"
        else:
            alt = f"なぜ{place_tag}は選ばれたのか？地形と歴史資料から紐解く街の成り立ち"
        candidates.append(_clamp_title(alt))

    # Variant 4: Analytical documentary phrasing
    if not is_listicle and short_place:
        candidates.append(_clamp_title(f"【地理解説】{target_place or short_place}の謎を地形図と統計で徹底検証"))

    dedup: list[str] = []
    seen: set[str] = set()
    for c in candidates:
        if len(c) >= 5 and c not in seen:
            seen.add(c)
            dedup.append(c)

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


def _is_valid_core_tag(token: str) -> bool:
    clean = " ".join((token or "").split()).strip("「」『』()（）・")
    if not clean or len(clean) < 2 or len(clean) > 20:
        return False
    if clean in _IGNORED_TAG_TOKENS:
        return False
    # Reject numbers, percentages, dimensions, survey years, or measurement clauses
    if re.search(r"[0-9０-９%％]", clean):
        return False
    if any(unit in clean for unit in ("メートル", "キロ", "度以上", "万", "億")):
        return False
    return True


def generate_youtube_tags(
    plan_data: dict[str, Any] | None,
    script_data: dict[str, Any],
    thumbnail_spec: dict[str, Any] | None = None,
    *,
    default_tags: list[str] | None = None,
    max_tags: int = 8,
    max_total_chars: int = 300,
) -> list[str]:
    """Generate 5-10 concise, high-signal Japanese YouTube tags without keyword stuffing."""
    target_max = max(5, min(10, int(max_tags)))
    theme = (plan_data or {}).get("theme", {}) if isinstance(plan_data, dict) else {}
    target_place = str(theme.get("target_place") or script_data.get("target_place") or "").strip()
    featured_places = [
        str(p).strip()
        for p in (theme.get("featured_places") or script_data.get("featured_places") or [])
        if str(p).strip()
    ]
    region_tags = _extract_clean_region_tags(str(theme.get("region") or ""))

    raw_candidates: list[str] = []
    if target_place and not re.search(r"[0-9０-９]+選", target_place):
        raw_candidates.append(target_place)
        stripped = re.sub(r"[市町村区]$", "", target_place).strip()
        if stripped and stripped != target_place:
            raw_candidates.append(stripped)
        raw_candidates.append(f"{stripped or target_place} 歴史")
        raw_candidates.append(f"{stripped or target_place} 地形")

    for fp in featured_places[:4]:
        if _is_valid_core_tag(fp):
            raw_candidates.append(fp)

    for rtag in region_tags[:2]:
        if _is_valid_core_tag(rtag):
            raw_candidates.append(rtag)

    # Pick up to 2 genuine geographic markers/phenomena from early scenes (avoid generic phrases)
    geo_bonus: list[str] = []
    for sc in script_data.get("scenes", [])[:8]:
        for mk in sc.get("visual_spec", {}).get("markers") or []:
            mname = re.split(r"[（(・\s]", str(mk.get("name") or ""), maxsplit=1)[0].strip()
            if _is_valid_core_tag(mname) and mname != target_place:
                geo_bonus.append(mname)
    for gb in list(dict.fromkeys(geo_bonus))[:2]:
        raw_candidates.append(gb)

    channel_tags = default_tags if default_tags is not None else DEFAULT_CHANNEL_TAGS
    for tag in channel_tags:
        raw_candidates.append(str(tag).strip())

    # Safety fallback in case a custom minimal script has few place tokens
    for extra in ("日本地理", "都市地理", "日本の地形", "地理", "歴史", "地形"):
        raw_candidates.append(extra)

    tags: list[str] = []
    seen_lower: set[str] = set()
    total_chars = 0
    for item in raw_candidates:
        clean = " ".join((item or "").split()).strip()
        if not clean or len(clean) > 30:
            continue
        if any(tok in clean for tok in ("（", "）", "(", ")")):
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
        if len(tags) >= target_max:
            break

    return tags


def generate_youtube_hashtags(
    plan_data: dict[str, Any] | None,
    script_data: dict[str, Any],
    tags: list[str],
    *,
    max_hashtags: int = 4,
) -> list[str]:
    """Select 3-4 concise space-free hashtags for the bottom of the YouTube description."""
    limit = max(1, min(5, int(max_hashtags)))
    theme = (plan_data or {}).get("theme", {}) if isinstance(plan_data, dict) else {}
    target_place = str(theme.get("target_place") or script_data.get("target_place") or "").strip()

    candidates: list[str] = ["見えてくる地理"]
    if target_place and not re.search(r"[0-9０-９]+選", target_place):
        candidates.append(target_place)
    for t in tags:
        if " " not in t and "　" not in t:
            candidates.append(t)
    for fallback in ("日本地理", "都市地理", "日本の地形"):
        candidates.append(fallback)

    out: list[str] = []
    seen: set[str] = set()
    for cand in candidates:
        clean = re.sub(r"\s+", "", cand).lstrip("#")
        if not clean or clean.lower() in seen:
            continue
        # Hashtags must be short single tokens (schema maxLength 40 incl. '#');
        # skip sentence-like candidates such as long target_place strings.
        if len(clean) > 20 or re.search(r"[（）()・、。,，/／「」『』]", clean):
            continue
        seen.add(clean.lower())
        out.append(f"#{clean}")
        if len(out) >= limit:
            break
    return out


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
    max_tags = int(yt_cfg.get("max_tags", 8) or 8)
    max_hashtags = int(yt_cfg.get("max_hashtags", 4) or 4)

    voice_log = run_paths.logs_dir / "voice_log.json"
    chapters = extract_chapters(script_data, timings_data)
    title, title_candidates = generate_title_candidates(plan_data, script_data, thumbnail_spec)
    tags = generate_youtube_tags(
        plan_data,
        script_data,
        thumbnail_spec,
        default_tags=default_tags,
        max_tags=max_tags,
    )
    hashtags = generate_youtube_hashtags(plan_data, script_data, tags, max_hashtags=max_hashtags)
    description = build_youtube_description(
        plan_data=plan_data,
        script_data=script_data,
        timings_data=timings_data,
        sources_data=sources_data,
        credits_data=credits_data,
        cfg=cfg,
        voice_log_path=voice_log,
        hashtags=hashtags,
    )
    pinned_comment = build_pinned_comment_memo(sources_data, credits_data)
    credit_info = summarize_credits(
        sources_data,
        credits_data,
        timings_data,
        cfg,
        voice_log_path=voice_log,
    )

    payload: dict[str, Any] = {
        "generated_at": datetime.now(JST).isoformat(),
        "run_id": run_paths.run_id,
        "title": title,
        "title_candidates": title_candidates,
        "description": description,
        "tags": tags,
        "hashtags": hashtags,
        "category_id": category_id,
        "default_language": default_lang,
        "default_audio_language": default_audio_lang,
        "privacy_status": privacy,
        "chapters": chapters,
        "video_path": "out/video.mp4",
        "thumbnail_path": "out/thumbnail.png",
        "ai_disclosure": True,
        "credits_summary": {
            "tts_engine": credit_info["tts_engine"],
            "tts_voice": credit_info["tts_voice"],
            "map_sources": credit_info["map_sources"],
            "software": credit_info["software_line"],
        },
    }
    variant_list = [v for v in ((thumbnail_spec or {}).get("variants") or []) if isinstance(v, dict)]
    if variant_list:
        rec_idx = int((thumbnail_spec or {}).get("recommended_index") or 0)
        payload["thumbnail_variants"] = [
            {
                "index": i + 1,
                "path": f"out/thumbnail_{i + 1}.png",
                "concept": str(v.get("concept") or ""),
                "text": f"{v.get('top_hook', '')} / {v.get('bottom_impact', '')}",
                "recommended": i == rec_idx,
            }
            for i, v in enumerate(variant_list)
        ]
    if pinned_comment:
        payload["pinned_comment"] = pinned_comment
    return payload


def format_youtube_post_text(metadata: dict[str, Any]) -> str:
    """Render a copy-paste-ready human posting sheet combining title, tags, and description."""
    lines: list[str] = [
        "========================================",
        "YouTube 投稿用メタデータ（見えてくる地理 / 自動生成）",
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
            *[
                f"  - 案{v['index']}{'（推奨）' if v.get('recommended') else ''}: {v['path']} [{v.get('concept', '')}] {v.get('text', '')}"
                for v in metadata.get("thumbnail_variants", [])
            ],
            "",
            "【タグ（5〜10個・YouTube Studio貼り付け用）】",
            ", ".join(metadata.get("tags", [])),
            "",
            "【ハッシュタグ】",
            " ".join(metadata.get("hashtags", [])),
            "",
            "========================================",
            "【概要欄（そのままコピー＆ペースト可）】",
            "========================================",
            "",
            str(metadata.get("description", "")).rstrip(),
            "",
        ]
    )
    if metadata.get("pinned_comment"):
        lines.extend(
            [
                "========================================",
                "【固定コメント用メモ（詳細出典・CC帰属一覧・任意）】",
                "========================================",
                "",
                str(metadata["pinned_comment"]).rstrip(),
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
