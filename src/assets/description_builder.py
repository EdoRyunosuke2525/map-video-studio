"""Generate concise @tochinoriyuu-style YouTube description, key sources, and credits."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from src.public_text import strip_editorial_notes, strip_editorial_notes_multiline

_KEY_SOURCE_CATEGORIES = {
    "primary_document",
    "statistics",
    "local_history",
    "academic_paper",
    "other",
}

_SKIP_SOURCE_TITLES = {
    "Japan Vector Coastline Projection (WGS84 / Web Mercator)",
    "総務省統計局 国勢調査 都市人口分布データ（夜景可視化ベース）",
}


def _format_timestamp(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    mins, secs = divmod(total, 60)
    hours, mins = divmod(mins, 60)
    if hours > 0:
        return f"{hours}:{mins:02d}:{secs:02d}"
    return f"{mins:02d}:{secs:02d}"


def _clean_single_line(text: str) -> str:
    return " ".join((text or "").split())


_CHAPTER_LABEL_RE = re.compile(
    r"^(?:第\s*[0-9０-９一二三四五六七八九十]+\s*章|(?:導入|起点|分岐点|変貌|決着|比較と別解|通説の検証|まとめ)の章)\s*[：:・|｜\-－ ]*"
)


def public_chapter_title(title: str) -> str:
    """Drop internal structure labels (「起点の章：」「第1章：」) from YouTube chapter titles; a
    bare label falls back to the original text."""
    raw = strip_editorial_notes(title)
    cleaned = _CHAPTER_LABEL_RE.sub("", raw).strip()
    return cleaned or raw


def description_lead_from_script(script_data: dict[str, Any] | None, max_chars: int = 140) -> str:
    """First sentences of the cold-open narration (≤ ``max_chars``), for the description's
    above-the-fold lines. The closing CTA and production notes are never used."""
    scenes = (script_data or {}).get("scenes") or []
    if not isinstance(scenes, list) or not scenes:
        return ""
    opening = [s for s in scenes if isinstance(s, dict) and s.get("story_beat") == "cold_open"]
    if not opening:
        opening = [s for s in scenes[:1] if isinstance(s, dict)]
    text = strip_editorial_notes(" ".join(str(s.get("narration") or "") for s in opening))
    if not text:
        return ""
    out = ""
    for sent in re.findall(r"[^。！？!?]+[。！？!?]?", text):
        sent = sent.strip()
        if not sent:
            continue
        if out and len(out) + len(sent) > max_chars:
            break
        out += sent
        if len(out) >= max_chars:
            break
    return out


def _strip_parentheticals(text: str) -> str:
    cleaned = re.sub(r"[（(][^）)]*[）)]", "", text or "")
    return _clean_single_line(cleaned)


def extract_chapters(
    script_data: dict[str, Any],
    timings_data: dict[str, Any] | None,
) -> list[dict[str, Any]]:
    """Build YouTube chapter entries starting at 00:00 from 05_timings.json."""
    fps = float((timings_data or {}).get("fps") or 30)
    timing_by_scene = {
        s["scene_id"]: s for s in (timings_data or {}).get("scenes", [])
    }
    chapters: list[dict[str, Any]] = []
    seen_chapters: set[int] = set()
    for sc in script_data.get("scenes", []):
        ch_no = int(sc.get("chapter_no", 0))
        if ch_no in seen_chapters:
            continue
        seen_chapters.add(ch_no)
        t_info = timing_by_scene.get(sc.get("scene_id", ""))
        sec = int(round((t_info["start_frame"] / fps) if t_info else 0.0))
        if not chapters:
            sec = 0  # YouTube requires first chapter timestamp to start at 00:00
        ts = _format_timestamp(sec)
        ch_title = public_chapter_title(
            str(sc.get("chapter_title") or ("導入" if ch_no == 0 else "まとめ"))
        )
        chapters.append({"time": ts, "seconds": sec, "title": ch_title})

    if not chapters:
        chapters.append(
            {
                "time": "00:00",
                "seconds": 0,
                "title": _clean_single_line(str(script_data.get("video_title") or "本編")),
            }
        )
    return chapters


def detect_tts_credit(
    timings_data: dict[str, Any] | None,
    cfg: Any | None = None,
    voice_log_path: Path | None = None,
) -> tuple[str, str]:
    """Infer TTS engine and speaker/voice credit from timings, voice log, and config."""
    raw_backend = str((timings_data or {}).get("audio_backend") or "").strip()
    active_backend = raw_backend.split("->")[-1].strip() if raw_backend else ""
    if not active_backend and cfg is not None and isinstance(getattr(cfg, "tts", None), dict):
        active_backend = str(cfg.tts.get("backend") or "aivisspeech")

    voice_id = ""
    if voice_log_path is not None and voice_log_path.is_file():
        try:
            entries = json.loads(voice_log_path.read_text(encoding="utf-8"))
            if isinstance(entries, list):
                for item in entries:
                    if isinstance(item, dict) and item.get("voice_id"):
                        voice_id = str(item["voice_id"])
                        break
        except Exception:  # noqa: BLE001
            pass

    tts_cfg = getattr(cfg, "tts", {}) if cfg is not None else {}
    lower = active_backend.lower()

    if "aivisspeech" in lower or voice_id.startswith("aivis:"):
        a_cfg = tts_cfg.get("aivisspeech", {}) if isinstance(tts_cfg, dict) else {}
        sp_name = str(a_cfg.get("speaker_name") or "阿井田 茂")
        st_name = str(a_cfg.get("style_name") or "Calm")
        lic = str(a_cfg.get("license") or "ACML 1.0")
        if voice_id.startswith("aivis:") and ":" in voice_id:
            parts = voice_id.split(":")
            if len(parts) >= 2 and parts[1]:
                return "AivisSpeech", f"{parts[1]} ({lic})"
        return "AivisSpeech", f"{sp_name}（{st_name} / {lic}）"

    if "gemini" in lower or voice_id.startswith("gemini:"):
        g_cfg = tts_cfg.get("gemini_tts", {}) if isinstance(tts_cfg, dict) else {}
        v_name = voice_id.split(":", 1)[1] if ":" in voice_id else str(g_cfg.get("voice") or "Charon")
        return "Gemini TTS API", f"{v_name}"

    if "edge" in lower:
        e_cfg = tts_cfg.get("edge_tts", {}) if isinstance(tts_cfg, dict) else {}
        v_name = voice_id or str(e_cfg.get("voice") or "ja-JP-KeitaNeural")
        return "Microsoft Edge TTS", v_name

    if "voicevox" in lower:
        vv_cfg = tts_cfg.get("voicevox", {}) if isinstance(tts_cfg, dict) else {}
        return "VOICEVOX", f"speaker_id={vv_cfg.get('speaker_id', 13)}"

    if "sapi" in lower:
        return "Windows SAPI5", voice_id or "Standard Japanese Voice"

    if "tone_stub" in lower:
        return "ローカルテスト音源 (tone_stub)", "確認用プレースホルダー"

    return active_backend or "AI音声合成 (TTS)", voice_id or "標準話者"


def _normalize_publisher_stem(pub: str) -> str:
    clean = _strip_parentheticals(pub)
    clean = re.sub(r"株式会社|役所|中央防災会議.*|原爆被爆対策部.*", "", clean).strip()
    clean = re.split(r"[\s・]", clean)[0].strip()
    return clean or _clean_single_line(pub)


def _normalize_title_stem(title: str) -> str:
    clean = _strip_parentheticals(title)
    clean = re.sub(r"[『』「」]", "", clean)
    clean = re.sub(r"(?:報告書|解説資料|関連資料)$", "", clean).strip()
    clean = re.split(r"[・／/]", clean)[0].strip()
    return clean.lower()


def _is_archival_historical_map(src: dict[str, Any]) -> bool:
    if src.get("category") != "historical_map":
        return False
    title = _clean_single_line(src.get("title", ""))
    pub = _clean_single_line(src.get("publisher_or_institution", ""))
    if "地理院" in pub or "地理院" in title or "ort_old10" in title or "gazo1" in title:
        return False
    return True


def select_key_sources(
    sources_data: dict[str, Any],
    plan_data: dict[str, Any] | None = None,
    max_items: int = 8,
) -> list[dict[str, Any]]:
    """Curate and deduplicate the primary documentary/statistical sources for the description."""
    raw_sources = sources_data.get("sources", []) or []
    plan_titles: set[str] = set()
    if isinstance(plan_data, dict):
        for ps in plan_data.get("primary_sources", []) or []:
            t = _normalize_title_stem(str(ps.get("title") or ""))
            if t:
                plan_titles.add(t)

    candidates: list[tuple[int, dict[str, Any]]] = []
    for src in raw_sources:
        cat = str(src.get("category") or "")
        title = _clean_single_line(str(src.get("title") or ""))
        if not title or title in _SKIP_SOURCE_TITLES:
            continue
        if "Wikimedia" in str(src.get("publisher_or_institution") or "") or "Wikimedia" in title:
            continue
        if cat not in _KEY_SOURCE_CATEGORIES and not _is_archival_historical_map(src):
            continue

        score = 0
        if _normalize_title_stem(title) in plan_titles:
            score += 40
        if src.get("citation_text"):
            score += 25
        if len(src.get("notes") or "") > 35:
            score += 10
        score += min(15, len(src.get("scene_ids") or []) * 3)
        if src.get("url"):
            score += 4
        if cat in {"local_history", "primary_document", "statistics"}:
            score += 5
        candidates.append((score, src))

    candidates.sort(key=lambda item: item[0], reverse=True)

    curated: list[dict[str, Any]] = []
    seen_keys: list[tuple[str, str, str]] = []
    for _score, src in candidates:
        pub = _clean_single_line(str(src.get("publisher_or_institution") or ""))
        title = _clean_single_line(str(src.get("title") or ""))
        pub_stem = _normalize_publisher_stem(pub).lower()
        t_stem = _normalize_title_stem(title)
        t_full = re.sub(r"(?:報告書|解説資料|関連資料)$", "", re.sub(r"[\s『』「」（()）]+", "", title)).lower()

        is_dup = False
        for prev_pub, prev_stem, prev_full in seen_keys:
            same_pub = pub_stem == prev_pub or (pub_stem and (pub_stem in prev_pub or prev_pub in pub_stem))
            same_title = (
                t_stem == prev_stem
                or (len(t_stem) >= 4 and (t_stem in prev_stem or prev_stem in t_stem))
                or (len(t_full) >= 6 and (t_full in prev_full or prev_full in t_full))
            )
            if same_pub and same_title:
                is_dup = True
                break
            if len(t_stem) >= 6 and t_stem == prev_stem:
                is_dup = True
                break
        if is_dup:
            continue

        seen_keys.append((pub_stem, t_stem, t_full))
        if "制作チーム" in pub or "検証メモ" in title or "検証注記" in pub:
            continue
        clean_pub = strip_editorial_notes(_strip_parentheticals(pub) or pub)
        clean_title = strip_editorial_notes(_strip_parentheticals(title) if len(title) > 28 else title)
        if not clean_title:
            continue
        clean_year = strip_editorial_notes(_clean_single_line(str(src.get("year") or "")))
        curated.append(
            {
                "publisher": clean_pub,
                "title": clean_title,
                "year": clean_year,
                "url": _clean_single_line(str(src.get("url") or "")),
            }
        )
        if len(curated) >= max(1, max_items):
            break

    return curated


def _format_concise_source_line(item: dict[str, str]) -> str:
    pub = item.get("publisher", "")
    title = item.get("title", "")
    year = item.get("year", "")
    line = f"・{pub}『{title}』" if pub and pub != title else f"・{title}"
    if year:
        line += f"（{year}）"
    return line


def summarize_credits(
    sources_data: dict[str, Any],
    credits_data: dict[str, Any] | None,
    timings_data: dict[str, Any] | None,
    cfg: Any | None = None,
    voice_log_path: Path | None = None,
    *,
    software_credit: str | None = None,
) -> dict[str, Any]:
    """Build grouped, concise per-category credits (voice, map, photo, archive, illustration, audio, thumbnail)."""
    sources = sources_data.get("sources", []) or []
    yt_cfg = getattr(cfg, "raw", {}).get("youtube", {}) if cfg is not None and isinstance(getattr(cfg, "raw", None), dict) else {}

    # 1. Voice
    tts_engine, tts_voice = detect_tts_credit(timings_data, cfg, voice_log_path=voice_log_path)
    voice_line = f"{tts_engine}（{tts_voice}）"

    # 2. Map & GIS data (grouped concisely by provider)
    map_sources_list: list[str] = []
    has_gsi_tiles = False
    has_gsi_dem = False
    has_gsi_aerial = False
    has_gsi_vector = False
    has_esri = False
    has_viirs = False
    has_natural_earth = False
    has_mlit_n03 = False
    has_osm = False

    for src in sources:
        cat = str(src.get("category") or "")
        title = str(src.get("title") or "")
        pub = str(src.get("publisher_or_institution") or "")
        notes = str(src.get("notes") or "")
        if cat not in {"modern_map", "aerial_photo", "historical_map"}:
            continue
        blob = f"{title} {pub} {notes}"
        if "国土地理院" in blob or "地理院" in blob:
            has_gsi_tiles = True
            if "DEM" in blob or "標高" in blob or "dem_png" in blob:
                has_gsi_dem = True
            if "写真" in blob or "seamlessphoto" in blob or "ort_old10" in blob or "gazo1" in blob:
                has_gsi_aerial = True
            if "ベクトル" in blob or "rvrcl" in blob or "bvmap" in blob:
                has_gsi_vector = True
        elif "国土数値情報" in blob:
            has_mlit_n03 = True
        elif "Esri" in blob:
            has_esri = True
        elif "VIIRS" in blob or "NASA" in blob:
            has_viirs = True
        elif "Natural Earth" in blob:
            has_natural_earth = True
        elif "OpenStreetMap" in blob or "OSM" in blob:
            has_osm = True

    if has_gsi_tiles:
        gsi_parts = ["地理院タイル"]
        if has_gsi_aerial:
            gsi_parts.append("空中写真")
        if has_gsi_dem:
            gsi_parts.append("標高データ")
        if has_gsi_vector:
            gsi_parts.append("河川ベクトル")
        map_sources_list.append(f"国土地理院（{'・'.join(gsi_parts)}）")
    if has_mlit_n03:
        map_sources_list.append("国土数値情報（行政区域）")
    if has_esri:
        map_sources_list.append("Esri World Imagery")
    if has_viirs:
        map_sources_list.append("NASA VIIRS Black Marble")
    if has_natural_earth:
        map_sources_list.append("Natural Earth")
    if has_osm:
        map_sources_list.append("OpenStreetMap contributors")
    if not map_sources_list:
        map_sources_list.append("国土地理院（地理院タイル）")
    map_line = " / ".join(map_sources_list)

    # 3. Photos & archival materials
    images = (credits_data or {}).get("images", []) if isinstance(credits_data, dict) else []
    photo_platforms: list[str] = []
    photo_licenses: list[str] = []
    archive_platforms: list[str] = []
    archive_licenses: list[str] = []
    has_ai_illustration = False
    has_schematic_illustration = False
    has_downloaded_illustration = False

    for img in images:
        status = str(img.get("status") or "")
        media_kind = str(img.get("media_kind") or "photo")
        platform = str(img.get("source_platform") or "").strip()
        lic = str(img.get("license") or "").strip()
        is_ai = bool(img.get("is_ai_generated")) or status == "ai_generated"

        if media_kind == "illustration" or is_ai:
            if is_ai:
                has_ai_illustration = True
            elif status == "downloaded":
                has_downloaded_illustration = True
            elif status == "fallback_generated":
                has_schematic_illustration = True
            continue

        if status != "downloaded":
            continue

        if media_kind == "archive":
            if platform and platform not in archive_platforms:
                archive_platforms.append(platform)
            if lic and lic not in archive_licenses:
                archive_licenses.append(lic)
        else:
            if platform and platform not in photo_platforms:
                photo_platforms.append(platform)
            if lic and lic not in photo_licenses:
                photo_licenses.append(lic)

    # Also check sources.json for archival photos/historical maps when credits_data is omitted
    if not photo_platforms and not archive_platforms:
        for src in sources:
            cat = str(src.get("category") or "")
            pub = str(src.get("publisher_or_institution") or "")
            lic = str(src.get("license") or "")
            if cat == "archival_photo":
                plat = "Wikimedia Commons" if "Wikimedia" in pub else _strip_parentheticals(pub)
                if plat and plat not in photo_platforms:
                    photo_platforms.append(plat)
                if lic and lic not in photo_licenses:
                    photo_licenses.append(lic)
            elif _is_archival_historical_map(src):
                plat = "国立国会図書館デジタルコレクション" if "国立国会図書館" in pub else _strip_parentheticals(pub)
                if plat and plat not in archive_platforms:
                    archive_platforms.append(plat)
            elif cat == "ai_illustration":
                if "AI" in pub or "AI" in lic:
                    has_ai_illustration = True
                elif "模式図" in pub:
                    has_schematic_illustration = True
                else:
                    has_downloaded_illustration = True

    if photo_platforms:
        lic_note = "・".join(photo_licenses[:3]) if photo_licenses else "CC0 / CC BY-SA 等"
        photo_line = f"{' / '.join(photo_platforms)}（{lic_note} ※各画像の詳細は動画内・固定コメント参照）"
    else:
        photo_line = "動画内の各引用元クレジット表記に準拠"

    if archive_platforms:
        lic_note = "・".join(archive_licenses[:3]) if archive_licenses else "パブリックドメイン / 公開資料"
        archive_line = f"{' / '.join(archive_platforms)}（{lic_note}）"
    else:
        archive_line = "国立国会図書館デジタルコレクション・自治体史等（動画内に個別記載）"

    ill_parts: list[str] = []
    if has_ai_illustration:
        ill_parts.append("一部AI生成イラスト使用（動画内に「イメージ」表記あり）")
    if has_schematic_illustration:
        ill_parts.append("模式図イラスト作成（動画内に「イメージ」表記あり）")
    if has_downloaded_illustration:
        ill_parts.append("Wikimedia Commons 図版等")
    illustration_line = " / ".join(ill_parts) if ill_parts else "使用なし（地図・図表中心）"

    # 4. Audio
    audio_list = (credits_data or {}).get("audio", []) if isinstance(credits_data, dict) else []
    licensed_audio = [
        a for a in audio_list if a.get("status") in {"downloaded", "user_local", "reused_shared"}
    ]
    if licensed_audio:
        plats = list(dict.fromkeys(str(a.get("source_platform") or "フリー音源") for a in licensed_audio))
        bgm_entry = next((a for a in licensed_audio if a.get("role") == "bgm"), None)
        if bgm_entry and bgm_entry.get("status") == "user_local":
            bgm_title = str(bgm_entry.get("title") or "").strip()
            bgm_author = str(bgm_entry.get("author") or "").strip()
            bgm_note = f"{bgm_title}（{bgm_author}）" if bgm_title and bgm_author else (bgm_title or "ユーザー配置BGM")
            audio_line = f"{bgm_note} / 効果音: {' / '.join(plats)}"
        else:
            audio_line = f"{' / '.join(plats)}（商用利用可・CC0 / CC BY 等）"
    else:
        audio_line = "ローカル合成BGM・効果音（商用利用可）"

    # 5. Thumbnail & Software
    channel_name = str(yt_cfg.get("channel_name") or "見えてくる地理").strip()
    thumb_credit = str(yt_cfg.get("thumbnail_credit") or "国土地理院 地理院タイル等をもとに独自制作").strip()
    sw_credit = (
        software_credit
        or str(yt_cfg.get("software_credit") or "").strip()
        or "Remotion / map-video-studio"
    )
    sw_credit = sw_credit.replace("動画生成・モーショングラフィックス:", "").strip()

    return {
        "channel_name": channel_name,
        "tts_engine": tts_engine,
        "tts_voice": tts_voice,
        "voice_line": voice_line,
        "map_sources": map_sources_list,
        "map_line": map_line,
        "photo_line": photo_line,
        "archive_line": archive_line,
        "illustration_line": illustration_line,
        "audio_line": audio_line,
        "thumbnail_line": thumb_credit,
        "software_line": sw_credit,
    }


def _resolve_series_playlists(
    plan_data: dict[str, Any] | None,
    script_data: dict[str, Any],
    cfg: Any | None,
) -> list[tuple[str, str]]:
    """Return up to 2 (label, playlist_url) pairs for cross-linking in the description."""
    raw = getattr(cfg, "raw", {}) if cfg is not None and isinstance(getattr(cfg, "raw", None), dict) else {}
    pl_cfg = (raw.get("youtube_upload") or {}).get("playlists") or {}
    mapping = pl_cfg.get("mapping") if isinstance(pl_cfg, dict) else None
    if not isinstance(mapping, dict) or not mapping:
        return []

    label_by_key = {
        "versus_compare": "2都市対比・人口逆転シリーズ",
        "multi_city_list": "徹底比較・ランキング（〇選）",
        "single_deep_dive": "地形・水系・インフラの謎",
        "infrastructure": "地形・水系・インフラの謎",
        "boundary_mystery": "県境・飛び地・境界ミステリー",
    }
    theme = (plan_data or {}).get("theme", {}) if isinstance(plan_data, dict) else {}
    fmt = str(theme.get("format_type") or script_data.get("format_type") or "").strip()
    genre = str(theme.get("genre") or "").strip()
    key = fmt
    if genre in {"versus", "rise_and_fall"} and "versus_compare" in mapping:
        key = "versus_compare"
    elif genre == "border_mystery" and "boundary_mystery" in mapping:
        key = "boundary_mystery"
    elif genre == "ranking_list" and "multi_city_list" in mapping:
        key = "multi_city_list"
    elif genre == "infrastructure_fork" and "infrastructure" in mapping:
        key = "infrastructure"

    out: list[tuple[str, str]] = []
    seen_ids: set[str] = set()
    for cand_key in (key, "versus_compare"):
        pid = str(mapping.get(cand_key) or "").strip()
        if not pid or pid in seen_ids:
            continue
        seen_ids.add(pid)
        label = label_by_key.get(cand_key, "関連シリーズ")
        out.append((label, f"https://www.youtube.com/playlist?list={pid}"))
        if len(out) >= 2:
            break
    return out


def build_pinned_comment_memo(
    sources_data: dict[str, Any],
    credits_data: dict[str, Any] | None = None,
    *,
    plan_data: dict[str, Any] | None = None,
) -> str:
    """Build a pinned-comment note: topic-specific viewer debate question + next-topic request + CC attributions."""
    sections: list[str] = []
    arc = (plan_data or {}).get("narrative_arc") if isinstance(plan_data, dict) else None
    viewer_question = strip_editorial_notes(str((arc or {}).get("viewer_question") or ""))
    if not viewer_question and isinstance(plan_data, dict):
        theme = plan_data.get("theme") or {}
        place = _clean_single_line(str(theme.get("target_place") or ""))
        if place:
            viewer_question = f"{place}について、地元の方ならではの視点や別の指標で見たときの印象はいかがですか？"
    if viewer_question:
        sections.append(
            f"【コメントで教えてください】\n{viewer_question}\n"
            "あなたの地元や実体験、別の視点からの気づきもぜひお聞かせください！\n"
            "「次は〇〇と△△を比べてほしい」といった企画リクエストも大歓迎です。"
        )

    images = (credits_data or {}).get("images", []) if isinstance(credits_data, dict) else []
    cc_images = [
        img
        for img in images
        if img.get("status") == "downloaded"
        and img.get("page_url")
    ]
    if cc_images:
        attr_lines = ["【動画内で使用した写真・図版の詳細クレジット】"]
        for img in cc_images:
            sid = img.get("scene_id", "")
            author = _clean_single_line(str(img.get("author") or "Unknown"))
            lic = _clean_single_line(str(img.get("license") or ""))
            url = _clean_single_line(str(img.get("page_url") or ""))
            attr_lines.append(f"・{sid}: {author} ({lic}) {url}")
        sections.append("\n".join(attr_lines))
    return "\n\n".join(sections).strip()


def build_youtube_description(
    plan_data: dict[str, Any] | None,
    script_data: dict[str, Any],
    timings_data: dict[str, Any] | None,
    sources_data: dict[str, Any],
    credits_data: dict[str, Any] | None = None,
    *,
    cfg: Any | None = None,
    voice_log_path: Path | None = None,
    ai_disclosure_text: str | None = None,
    software_credit: str | None = None,
    hashtags: list[str] | None = None,
    max_key_sources: int | None = None,
) -> str:
    """Format a concise, reader-friendly YouTube description with notes, chapters, key sources, and credits."""
    lines: list[str] = []
    target_place = _clean_single_line(str(script_data.get("target_place") or ""))
    yt_cfg = getattr(cfg, "raw", {}).get("youtube", {}) if cfg is not None and isinstance(getattr(cfg, "raw", None), dict) else {}

    # 1. Brief intro (1-2 sentences). The lead comes from the final cold-open narration (the
    # numbers the viewer actually hears); the plan's hook_paradox is pre-fact-check and only a
    # fallback. Both are stripped of production notes (企画メモ / 照合 / 差し替え …).
    theme = (plan_data or {}).get("theme", {}) if isinstance(plan_data, dict) else {}
    hook_paradox = description_lead_from_script(script_data) or strip_editorial_notes(
        str(theme.get("hook_paradox") or "")
    )
    core_question = strip_editorial_notes(str(theme.get("core_question") or ""))
    if hook_paradox:
        lines.append(hook_paradox)
    if core_question and core_question not in hook_paradox:
        lines.append(core_question)
    if not hook_paradox and not core_question:
        place_label = target_place or "この土地"
        lines.append(
            f"{place_label}に人が集まり、街が形づくられた背景を、地形・歴史資料・統計データから解き明かします。"
        )
    lines.append("")

    # 2. Chapters (00:00 start)
    lines.append("【目次】")
    chapters = extract_chapters(script_data, timings_data)
    for ch in chapters:
        lines.append(f"{ch['time']} {ch['title']}")
    lines.append("")

    # 2.5 Series playlists (binge-watching funnel to lift returning viewers)
    series_links = _resolve_series_playlists(plan_data, script_data, cfg)
    if series_links:
        lines.append("【あわせて見たいシリーズ】")
        for label, url in series_links:
            lines.append(f"▶ {label}: {url}")
        lines.append("")

    # 3. Concise notes (AI assistance, synthetic voice, source/image policy, survey date, correction invite)
    ai_note = (
        ai_disclosure_text
        or str(yt_cfg.get("ai_disclosure_text") or "").strip()
        or "※ 本動画の台本作成には AI の支援を使用し、ナレーションには合成音声を使用しています。"
    )
    policy_note = (
        str(yt_cfg.get("source_policy_note") or "").strip()
        or "※ 地図・写真・資料の出典やイメージ注記は動画内および下記クレジットに記載しています。統計数値は各資料の調査時点に基づいています。"
    )
    correction_note = (
        str(yt_cfg.get("correction_note") or "").strip()
        or "※ 内容に誤りや不足にお気づきの点がありましたら、コメント欄にてお知らせください。"
    )
    lines.append(ai_note)
    lines.append(policy_note)
    lines.append(correction_note)
    lines.append("")

    # 4. Curated Key Sources (5-8 concise bullets)
    source_limit = int(max_key_sources or yt_cfg.get("max_key_sources", 8) or 8)
    key_sources = select_key_sources(sources_data, plan_data, max_items=source_limit)
    if key_sources:
        lines.append("【主な出典】")
        for item in key_sources:
            lines.append(_format_concise_source_line(item))
        lines.append("")

    # 5. Concise categorized credits
    credit_info = summarize_credits(
        sources_data,
        credits_data,
        timings_data,
        cfg,
        voice_log_path=voice_log_path,
        software_credit=software_credit,
    )
    lines.append("【クレジット】")
    lines.append(f"・チャンネル：{credit_info['channel_name']}")
    lines.append(f"・声：{credit_info['voice_line']}")
    lines.append(f"・地図：{credit_info['map_line']}")
    lines.append(f"・写真：{credit_info['photo_line']}")
    lines.append(f"・肖像・資料画像：{credit_info['archive_line']}")
    lines.append(f"・イラスト：{credit_info['illustration_line']}")
    lines.append(f"・BGM・効果音：{credit_info['audio_line']}")
    lines.append(f"・サムネイル：{credit_info['thumbnail_line']}")
    lines.append(f"・制作：{credit_info['software_line']}")

    if hashtags:
        clean_tags = [t if t.startswith("#") else f"#{t}" for t in hashtags if str(t).strip()]
        if clean_tags:
            lines.append("")
            lines.append(" ".join(clean_tags))

    text = strip_editorial_notes_multiline("\n".join(lines).rstrip()) + "\n"
    if len(text) > 4900:
        text = text[:4895].rstrip() + "\n"
    return text
