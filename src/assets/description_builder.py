"""Generate @tochinoriyuu-style YouTube description text (out/description.txt)."""

from __future__ import annotations

import json
from pathlib import Path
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
        ch_title = _clean_single_line(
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
    *,
    cfg: Any | None = None,
    voice_log_path: Path | None = None,
    ai_disclosure_text: str | None = None,
    software_credit: str | None = None,
) -> str:
    """Format a YouTube-ready description with hook, chapters, AI disclosure, sources, and full credits."""
    lines: list[str] = []
    title = _clean_single_line(str(script_data.get("video_title") or ""))
    target_place = _clean_single_line(str(script_data.get("target_place") or ""))

    lines.append(title)
    lines.append("")

    # 1. Introduction / Hook
    theme = (plan_data or {}).get("theme", {}) if isinstance(plan_data, dict) else {}
    hook_paradox = _clean_single_line(str(theme.get("hook_paradox") or ""))
    core_question = _clean_single_line(str(theme.get("core_question") or ""))
    yardstick = _clean_single_line(str(theme.get("yardstick_rule") or ""))

    if hook_paradox:
        lines.append(hook_paradox)
    if core_question and core_question not in hook_paradox:
        lines.append(core_question)
    if not hook_paradox and not core_question:
        place_label = target_place or "この土地"
        lines.append(
            f"{place_label}に人が集まり、街が形づくられた背景を、地形・歴史資料・統計データから解き明かします。"
        )
    if yardstick:
        lines.append(f"【検証の物差し】{yardstick}")
    lines.append("")

    # 2. Chapters (00:00 start)
    lines.append("■ チャプター（目次）")
    chapters = extract_chapters(script_data, timings_data)
    for ch in chapters:
        lines.append(f"{ch['time']} {ch['title']}")
    lines.append("")

    # 3. AI utilization disclosure
    yt_cfg = getattr(cfg, "raw", {}).get("youtube", {}) if cfg is not None and isinstance(getattr(cfg, "raw", None), dict) else {}
    disclosure = (
        ai_disclosure_text
        or str(yt_cfg.get("ai_disclosure_text") or "").strip()
        or "※ 本動画の企画構成・脚本作成・ナレーション音声・一部図解／画像の作成には AI ツールを活用しています。"
    )
    lines.append("■ AI ツールの利用について")
    lines.append(disclosure)
    lines.append("※ 統計・歴史経緯は一次資料・自治体史・公的統計に基づき整理しています。")
    lines.append("")

    # 4. Epistemic caveats
    if plan_data and plan_data.get("epistemic_caveats"):
        lines.append("■ 検証上の注記・資料の限界")
        for caveat in plan_data["epistemic_caveats"]:
            lines.append(f"・{caveat}")
        lines.append("")

    # 5. Primary references & sources
    sources = sources_data.get("sources", [])
    ref_groups = [
        ("■ 公文書・統計・一次資料", {"primary_document", "statistics"}),
        ("■ 自治体史・研究文献・その他資料", {"local_history", "academic_paper", "other"}),
    ]
    for heading, cats in ref_groups:
        items = [s for s in sources if s.get("category") in cats]
        if not items:
            continue
        lines.append(heading)
        for item in items:
            lines.append(_format_source_line(item))
        lines.append("")

    # 6. Credits (Map tiles/vectors, Archival Photos, Illustrations, Audio, TTS, Software)
    credit_groups = [
        ("■ 地図・航空写真・標高・地理データ", {"modern_map", "aerial_photo", "historical_map"}),
        ("■ 写真・歴史資料クレジット", {"archival_photo"}),
        ("■ イラスト・図解クレジット", {"ai_illustration"}),
        ("■ BGM・効果音クレジット", {"audio"}),
    ]
    for heading, cats in credit_groups:
        items = [s for s in sources if s.get("category") in cats]
        if not items:
            continue
        lines.append(heading)
        for item in items:
            lines.append(_format_source_line(item))
        lines.append("")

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
            for aud in credits_data.get("audio", []):
                if aud.get("status") != "downloaded":
                    lines.append(f"・{aud.get('role')}: {aud.get('title')} ({aud.get('attribution_text')})")
            lines.append("")

    tts_engine, tts_voice = detect_tts_credit(timings_data, cfg, voice_log_path=voice_log_path)
    sw_credit = (
        software_credit
        or str(yt_cfg.get("software_credit") or "").strip()
        or "動画生成・モーショングラフィックス: Remotion / map-video-studio"
    )
    lines.append("■ 制作・音声合成・システムクレジット")
    lines.append(f"・ナレーション音声合成: {tts_engine}（話者: {tts_voice}）")
    lines.append(f"・{sw_credit}")
    lines.append("")

    return "\n".join(lines).rstrip() + "\n"
