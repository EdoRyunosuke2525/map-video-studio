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
from src.assets.title_optimizer import PATTERN_LABELS, select_titles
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
    *,
    max_candidates: int = 4,
) -> tuple[str, list[str]]:
    """Recommended CTR-optimized YouTube title and 3-5 candidates (see src/assets/title_optimizer.py)."""
    title, candidates, _ = select_titles(plan_data, script_data, thumbnail_spec, max_candidates=max_candidates)
    return title, candidates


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


def _split_compound_place(place: str) -> list[str]:
    """Split compound target_place strings (e.g. '山口県山口市・下関市', '北九州市と福岡市') into clean places."""
    clean = " ".join((place or "").split()).strip()
    if not clean:
        return []
    parts = [p.strip() for p in re.split(r"[・、,／/]|(?<=[\u4e00-\u9fff])と(?=[\u4e00-\u9fff])", clean) if p.strip()]
    if len(parts) >= 2 and all(len(p) >= 2 for p in parts):
        return parts
    return [clean]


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

    clean_places: list[str] = []
    if target_place and not re.search(r"[0-9０-９]+選", target_place):
        for part in _split_compound_place(target_place):
            if _is_valid_core_tag(part) and part not in clean_places:
                clean_places.append(part)
    for fp in featured_places[:4]:
        for part in _split_compound_place(fp):
            if _is_valid_core_tag(part) and part not in clean_places:
                clean_places.append(part)

    raw_place_candidates: list[str] = []
    topic_suffix_tags: list[str] = []
    bare_city_tags: list[str] = []
    for place in clean_places[:2]:
        raw_place_candidates.append(place)
        no_pref = re.sub(r"^.{2,3}?[都道府県](?=.)", "", place).strip()
        if no_pref and no_pref != place and _is_valid_core_tag(no_pref):
            raw_place_candidates.append(no_pref)
        city_base = no_pref or place
        bare_city = re.sub(r"[市町村区郡]$", "", city_base).strip()
        if bare_city and bare_city != city_base and len(bare_city) >= 2 and _is_valid_core_tag(bare_city):
            bare_city_tags.append(bare_city)
        if not re.search(r"[・と]", city_base):
            topic_suffix_tags.append(f"{city_base} 地理")
            topic_suffix_tags.append(f"{city_base} 歴史")
    for place in clean_places[2:4]:
        raw_place_candidates.append(place)
    raw_place_candidates.extend(bare_city_tags[:2])
    fmt = str(theme.get("format_type") or script_data.get("format_type") or "").strip()
    if fmt == "versus_compare":
        raw_place_candidates.extend(["人口逆転", "都市比較"])
    raw_place_candidates.extend(topic_suffix_tags[:2])

    for rtag in region_tags[:2]:
        if _is_valid_core_tag(rtag):
            raw_place_candidates.append(rtag)

    # Pick up to 2 genuine geographic markers/phenomena from early scenes (avoid generic phrases)
    geo_bonus: list[str] = []
    for sc in script_data.get("scenes", [])[:8]:
        for mk in sc.get("visual_spec", {}).get("markers") or []:
            mname = re.split(r"[（(・\s]", str(mk.get("name") or ""), maxsplit=1)[0].strip()
            if _is_valid_core_tag(mname) and mname not in clean_places:
                geo_bonus.append(mname)
    for gb in list(dict.fromkeys(geo_bonus))[:2]:
        raw_place_candidates.append(gb)

    channel_tags = [str(t).strip() for t in (default_tags if default_tags is not None else DEFAULT_CHANNEL_TAGS) if str(t).strip()]
    fallback_tags = ["日本地理", "都市地理", "日本の地形", "地理", "歴史", "地形"]
    reserve_slots = min(3, max(2, target_max // 3))

    def _can_add(item: str, tags: list[str], seen_lower: set[str], total_chars: int) -> str | None:
        clean = " ".join((item or "").split()).strip()
        if not clean or len(clean) > 30:
            return None
        if any(tok in clean for tok in ("（", "）", "(", ")")):
            return None
        key = clean.lower()
        if key in seen_lower:
            return None
        added_cost = len(clean) + (1 if tags else 0)
        if total_chars + added_cost > max_total_chars:
            return None
        return clean

    tags: list[str] = []
    seen_lower: set[str] = set()
    total_chars = 0

    place_cap = max(1, target_max - reserve_slots)
    for item in raw_place_candidates:
        if len(tags) >= place_cap:
            break
        clean = _can_add(item, tags, seen_lower, total_chars)
        if not clean:
            continue
        total_chars += len(clean) + (1 if tags else 0)
        seen_lower.add(clean.lower())
        tags.append(clean)

    for item in [*channel_tags, *fallback_tags]:
        if len(tags) >= target_max:
            break
        clean = _can_add(item, tags, seen_lower, total_chars)
        if not clean:
            continue
        total_chars += len(clean) + (1 if tags else 0)
        seen_lower.add(clean.lower())
        tags.append(clean)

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
        for part in _split_compound_place(target_place):
            no_pref = re.sub(r"^.{2,3}?[都道府県](?=.)", "", part).strip()
            candidates.append(no_pref or part)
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
    title_count = max(3, min(5, int(yt_cfg.get("title_candidate_count", 4) or 4)))
    title, title_candidates, title_rows = select_titles(
        plan_data, script_data, thumbnail_spec, max_candidates=title_count
    )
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
    pinned_comment = build_pinned_comment_memo(sources_data, credits_data, plan_data=plan_data)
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
    if title_rows:
        payload["title_analysis"] = [
            {
                "title": r["title"],
                "pattern": r["pattern"],
                "score": r["score"],
                "mobile_head": r["head"],
                "source": r.get("source", "rule"),
                "notes": "、".join(r.get("notes") or [])[:200],
                **({"rationale": r["rationale"]} if r.get("rationale") else {}),
            }
            for r in title_rows[:5]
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
    analysis = {row.get("title"): row for row in metadata.get("title_analysis", []) or []}
    for idx, cand in enumerate(metadata.get("title_candidates", []), start=1):
        row = analysis.get(cand)
        if row:
            label = PATTERN_LABELS.get(str(row.get("pattern")), str(row.get("pattern")))
            lines.append(f"{idx}. {cand}  [{label} / スコア {row.get('score')}]")
            lines.append(f"   スマホ一覧の見え方: 「{row.get('mobile_head', '')}…」")
            reason = row.get("rationale") or row.get("notes")
            if reason:
                lines.append(f"   狙い: {reason}")
        else:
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
