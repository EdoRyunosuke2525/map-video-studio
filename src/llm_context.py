"""Token-lean context builders for LLM prompts (theme / plan / script / thumbnail / shorts).

Every LLM stage used to receive the full 10k-char style guide, pretty-printed (indent=2)
upstream JSON and — for `claude` — the JSON Schema twice (prompt + `--json-schema`). The helpers
here keep exactly the information each stage reasons about and drop the rest:

* `select_style_sections` – only the style-guide sections a stage needs (config driven,
  `prompts.style_sections.<stage>` in config/pipeline.yaml)
* `compact_json` – minified JSON (no indentation / ASCII escaping)
* `slim_schema` – JSON Schema without annotation-only keywords (`description`, `$comment`,
  `examples`, `$schema`, `$id`); validation keywords are untouched
* `summarize_plan_for_*` / `summarize_script_for_shorts` – stage-specific digests
* `format_past_runs_compact` – deduplicated past-run list plus a format/angle histogram so the
  theme stage can avoid repeating the same kind of video
"""

from __future__ import annotations

import json
import re
from collections import Counter
from typing import Any, Iterable, Mapping

# Default style-guide sections per stage (overridable via prompts.style_sections in the config).
# Selectors: "rules" (the IMPORTANT block), "<n>" (whole `## n.` section) or "<n>:<keyword>"
# (only the `###` subsection of section n whose heading contains keyword).
DEFAULT_STYLE_SECTIONS: dict[str, list[str]] = {
    "theme": ["rules", "1", "2:タイトル"],
    "plan": ["rules", "1", "2:タイトル", "3", "5"],
    "script": ["rules", "1", "3", "4", "5"],
    "thumbnail": ["rules", "2:サムネイル"],
    "shorts": ["rules", "1"],
}

_ANNOTATION_KEYS = {"description", "$comment", "examples", "$schema", "$id"}
LLM_OPTIONAL_KEY = "x-llm-optional"


# --------------------------------------------------------------------------------------------
# style reference
# --------------------------------------------------------------------------------------------


def _split_level2_sections(markdown: str) -> tuple[str, dict[str, str]]:
    """Return (preamble, {section_number: text}) for `## <n>. heading` sections."""
    parts = re.split(r"(?m)^(?=## )", markdown)
    preamble = parts[0] if parts else ""
    sections: dict[str, str] = {}
    for part in parts[1:]:
        m = re.match(r"## \s*([0-9]+)[.．]", part)
        if m:
            sections[m.group(1)] = part
    return preamble, sections


def _extract_rules_block(preamble: str) -> str:
    """The `> [!IMPORTANT]` blockquote (forbidden channel phrases etc.)."""
    lines = preamble.splitlines()
    out: list[str] = []
    capturing = False
    for line in lines:
        if line.strip().startswith("> [!IMPORTANT]"):
            capturing = True
            continue
        if capturing:
            if line.startswith(">"):
                out.append(line.lstrip("> ").rstrip())
            else:
                break
    return "\n".join(x for x in out if x).strip()


def _subsection(section_text: str, keyword: str) -> str:
    chunks = re.split(r"(?m)^(?=### )", section_text)
    hits = [c for c in chunks[1:] if keyword in c.splitlines()[0]]
    return "\n".join(hits).strip()


def _tidy_markdown(text: str) -> str:
    text = re.sub(r"(?m)^---\s*$", "", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def select_style_sections(markdown: str, selectors: Iterable[str] | None) -> str:
    """Return only the selected parts of docs/style_reference.md (full text when selectors is None)."""
    if selectors is None:
        return markdown
    preamble, sections = _split_level2_sections(markdown)
    out: list[str] = []
    for sel in selectors:
        sel = str(sel).strip()
        if not sel:
            continue
        if sel == "rules":
            rules = _extract_rules_block(preamble)
            if rules:
                out.append("### 厳守ルール\n" + rules)
            continue
        num, _, keyword = sel.partition(":")
        body = sections.get(num.strip())
        if not body:
            continue
        if keyword:
            heading = body.splitlines()[0]
            sub = _subsection(body, keyword.strip())
            if sub:
                out.append(f"{heading}\n{sub}")
        else:
            out.append(body)
    return _tidy_markdown("\n\n".join(out))


def load_stage_style_reference(cfg: Any, stage: str) -> str:
    """Style guide text for one stage, honouring `prompts.style_sections` (``full`` = everything)."""
    path = cfg.resolve_path(cfg.prompts["style_reference"])
    text = path.read_text(encoding="utf-8")
    sections_cfg = (cfg.prompts.get("style_sections") or {}) if isinstance(cfg.prompts, Mapping) else {}
    selectors = sections_cfg.get(stage, DEFAULT_STYLE_SECTIONS.get(stage))
    if selectors in ("full", "all", ["full"]):
        return text
    return select_style_sections(text, selectors)


# --------------------------------------------------------------------------------------------
# JSON helpers
# --------------------------------------------------------------------------------------------


def compact_json(obj: Any) -> str:
    """Minified UTF-8 JSON (≈30-40% fewer characters than indent=2 for nested plan/script data)."""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"))


def _inline_local_refs(node: Any, defs: Mapping[str, Any], depth: int = 0) -> Any:
    if depth > 12:
        return node
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/") and ref[8:] in defs:
            merged = {**_inline_local_refs(defs[ref[8:]], defs, depth + 1)}
            merged.update({k: _inline_local_refs(v, defs, depth + 1) for k, v in node.items() if k != "$ref"})
            return merged
        return {k: _inline_local_refs(v, defs, depth + 1) for k, v in node.items() if k != "$defs"}
    if isinstance(node, list):
        return [_inline_local_refs(v, defs, depth + 1) for v in node]
    return node


def slim_schema(schema: Any) -> Any:
    """Drop annotation-only keywords from a JSON Schema (validation semantics are unchanged).

    Local `#/$defs/...` references are inlined (CLI structured-output validators handle plain
    schemas most reliably). `properties` maps property *names* to sub-schemas, so a property
    literally called "description" (a dict value) is kept; only string annotations go.
    """
    if isinstance(schema, dict) and isinstance(schema.get("$defs"), dict):
        schema = _inline_local_refs(schema, schema["$defs"])
    if isinstance(schema, dict):
        out: dict[str, Any] = {}
        # `x-llm-optional`: fields the stage's autofix fills deterministically. They stay required
        # in the canonical schema (local validation runs after autofix) but the model may omit
        # them, so it never spends output tokens on empty placeholders / derivable copies.
        llm_optional = set(schema.get(LLM_OPTIONAL_KEY) or [])
        for key, value in schema.items():
            if key == LLM_OPTIONAL_KEY:
                continue
            if key == "required" and isinstance(value, list) and llm_optional:
                out[key] = [name for name in value if name not in llm_optional]
                continue
            if key in _ANNOTATION_KEYS and not isinstance(value, dict):
                continue
            if key == "properties" and isinstance(value, dict):
                out[key] = {name: slim_schema(sub) for name, sub in value.items()}
            else:
                out[key] = slim_schema(value)
        return out
    if isinstance(schema, list):
        return [slim_schema(item) for item in schema]
    return schema


def _clip(text: Any, limit: int) -> str:
    clean = " ".join(str(text or "").split())
    return clean if len(clean) <= limit else clean[: max(1, limit - 1)] + "…"


# --------------------------------------------------------------------------------------------
# stage digests
# --------------------------------------------------------------------------------------------

_THEME_KEYS = (
    "title",
    "theme_slug",
    "region",
    "target_place",
    "format_type",
    "featured_places",
    "core_question",
    "hook_paradox",
    "yardstick_rule",
)


def summarize_plan_for_thumbnail(plan: Mapping[str, Any] | None, facts_per_chapter: int = 2) -> dict[str, Any]:
    """Theme + story arc + per-chapter headline facts (what a thumbnail / title designer needs)."""
    plan = plan or {}
    theme = plan.get("theme") or {}
    out: dict[str, Any] = {"theme": {k: theme[k] for k in _THEME_KEYS if theme.get(k)}}
    arc = plan.get("narrative_arc")
    if isinstance(arc, Mapping):
        out["narrative_arc"] = {
            k: _clip(arc.get(k), 160)
            for k in ("cold_open_mystery", "myth_to_bust", "aha_reveal", "viewer_question")
            if arc.get(k)
        }
    chapters = []
    for ch in plan.get("chapters") or []:
        if not isinstance(ch, Mapping):
            continue
        facts = []
        for fact in (ch.get("key_facts") or [])[:facts_per_chapter]:
            if isinstance(fact, Mapping):
                facts.append(_clip(fact.get("metric_or_quote") or fact.get("topic"), 90))
            elif fact:
                facts.append(_clip(fact, 90))
        chapters.append(
            {
                "no": ch.get("chapter_no"),
                "title": _clip(ch.get("title"), 40),
                **({"facts": facts} if facts else {}),
            }
        )
    if chapters:
        out["chapters"] = chapters
    return out


def compact_plan_for_script(plan: Mapping[str, Any] | None, max_research_chars: int = 600) -> dict[str, Any]:
    """Token-lean 01_plan.json for the script stage.

    Drops ``primary_sources`` (passed separately as ``source_catalog``) and unused
    ``next_episode_teaser``, caps ``research_notes`` (already distilled into ``chapters[].key_facts``),
    and strips empty fields inside chapters while keeping all facts, numbers, and narrative_arc intact.
    """
    if not isinstance(plan, Mapping):
        return {}
    out: dict[str, Any] = {}
    for k, v in plan.items():
        if k in {"primary_sources", "next_episode_teaser"}:
            continue
        if k == "research_notes":
            if isinstance(v, str):
                trimmed = _clip(v, max_research_chars)
                if trimmed:
                    out[k] = trimmed
            elif isinstance(v, list):
                kept: list[Any] = []
                total_len = 0
                for item in v:
                    if isinstance(item, Mapping):
                        row = {
                            kk: _clip(item.get(kk), 120 if kk == "metric_or_quote" else 48)
                            for kk in ("topic", "metric_or_quote", "source", "year")
                            if item.get(kk)
                        }
                    else:
                        row = _clip(item, 140)
                    cost = len(compact_json(row))
                    if kept and total_len + cost > max_research_chars:
                        break
                    kept.append(row)
                    total_len += cost
                if kept:
                    out[k] = kept
            continue
        if k == "chapters" and isinstance(v, list):
            clean_chapters: list[dict[str, Any]] = []
            for ch in v:
                if isinstance(ch, Mapping):
                    clean_chapters.append({ck: cv for ck, cv in ch.items() if cv not in ("", [], None)})
            out[k] = clean_chapters
            continue
        if v not in ("", [], None):
            out[k] = v
    return out


def summarize_plan_for_shorts(plan: Mapping[str, Any] | None) -> dict[str, Any]:
    digest = summarize_plan_for_thumbnail(plan, facts_per_chapter=3)
    sources = []
    for src in ((plan or {}).get("primary_sources") or [])[:6]:
        if isinstance(src, Mapping):
            sources.append(_clip(f"{src.get('publisher_or_institution', '')}「{src.get('title', '')}」{src.get('year', '')}", 70))
    if sources:
        digest["primary_sources"] = sources
    return digest


_MAP_VISUAL_TYPES = {"earth_3d", "terrain_profile"}


def summarize_script_for_shorts(
    script: Mapping[str, Any],
    map_data: Mapping[str, Any] | None = None,
    narration_chars: int = 95,
) -> list[dict[str, Any]]:
    """One compact row per scene: id, beat, visual, headline, numbers and clipped narration."""
    geo = ((map_data or {}).get("scenes") or {}) if isinstance(map_data, Mapping) else {}
    rows: list[dict[str, Any]] = []
    for sc in script.get("scenes") or []:
        if not isinstance(sc, Mapping):
            continue
        vspec = sc.get("visual_spec") or {}
        vtype = sc.get("visual_type")
        g = geo.get(sc.get("scene_id")) or {}
        row: dict[str, Any] = {
            "id": sc.get("scene_id"),
            "ch": sc.get("chapter_no"),
            **({"beat": sc["story_beat"]} if sc.get("story_beat") else {}),
            "visual": vtype,
            "headline": _clip(vspec.get("headline"), 40),
            "narration": _clip(sc.get("narration"), narration_chars),
        }
        if vspec.get("callout_value"):
            row["value"] = _clip(f"{vspec.get('callout_value')} {vspec.get('callout_label') or ''}", 30)
        if vspec.get("highlight_region_name"):
            row["region"] = _clip(vspec.get("highlight_region_name"), 24)
        if g.get("backdrop_path") or g.get("earth_texture_path") or (
            not geo and (vtype in _MAP_VISUAL_TYPES or str(vtype or "").startswith("map_"))
        ):
            row["map"] = True
        rows.append(row)
    return rows


def summarize_scenes_for_thumbnail(script: Mapping[str, Any], limit: int = 36) -> str:
    rows: list[str] = []
    for sc in (script.get("scenes") or [])[:limit]:
        vspec = sc.get("visual_spec") or {}
        bits = [f"{sc.get('scene_id')}", str(sc.get("visual_type") or "")]
        if vspec.get("map_style"):
            bits.append(f"map={vspec.get('map_style')}")
        if vspec.get("headline"):
            bits.append(_clip(vspec.get("headline"), 30))
        if vspec.get("callout_value"):
            bits.append(f"値={_clip(vspec.get('callout_value'), 16)}")
        if vspec.get("highlight_region_name"):
            bits.append(f"region={_clip(vspec.get('highlight_region_name'), 16)}")
        if not rows:
            # Cold open narration: the thumbnail's gap number should be the one spoken here
            # (prompts/thumbnail.md 「サムネの約束は冒頭15秒で回収される数字にする」).
            bits.append(f"冒頭の語り={_clip(sc.get('narration'), 150)}")
        rows.append("- " + " | ".join(bits))
    return "\n".join(rows)


# --------------------------------------------------------------------------------------------
# past runs (theme stage)
# --------------------------------------------------------------------------------------------


def format_past_runs_compact(entries: list[dict[str, Any]], recent: int = 6) -> str:
    """Deduplicated past themes plus a histogram of formats/angles of the most recent runs."""
    if not entries:
        return "（過去の実行履歴はまだありません）"
    seen: set[str] = set()
    lines: list[str] = []
    for item in entries:
        title = str(item.get("title") or "").strip()
        key = re.sub(r"\s+", "", title)
        if not title or key in seen:
            continue
        seen.add(key)
        place = _clip(item.get("target_place") or "", 40)
        fmt = item.get("format_type") or ""
        angle = item.get("hook_angle") or ""
        tags = "/".join(x for x in (item.get("genre") or "", fmt, angle) if x)
        lines.append(f"- {title}（{place}{'；' + tags if tags else ''}）")
    recent_items = [e for e in entries if e.get("title")][-recent:]
    fmt_hist = Counter(str(e.get("format_type") or "unknown") for e in recent_items)
    angle_hist = Counter(str(e.get("hook_angle")) for e in recent_items if e.get("hook_angle"))
    summary = [
        f"直近{len(recent_items)}本の形式内訳: " + ", ".join(f"{k}×{v}" for k, v in fmt_hist.most_common()),
    ]
    if angle_hist:
        summary.append("直近の切り口内訳: " + ", ".join(f"{k}×{v}" for k, v in angle_hist.most_common()))
    genre_hist = Counter(str(e.get("genre")) for e in recent_items if e.get("genre"))
    if genre_hist:
        summary.append("直近のジャンル内訳: " + ", ".join(f"{k}×{v}" for k, v in genre_hist.most_common()))
    regions = [str(e.get("region") or "") for e in recent_items if e.get("region")]
    if regions:
        summary.append("直近の地域: " + "、".join(dict.fromkeys(_clip(r, 16) for r in regions)))
    return "\n".join(lines + [""] + summary)


def estimate_tokens(text: str) -> int:
    """Rough token estimate for mixed Japanese/ASCII prompts (~1 token per JP char, 4 ASCII chars)."""
    if not text:
        return 0
    non_ascii = sum(1 for ch in text if ord(ch) > 127)
    ascii_chars = len(text) - non_ascii
    return int(non_ascii * 0.95 + ascii_chars / 3.6)


__all__ = [
    "DEFAULT_STYLE_SECTIONS",
    "compact_json",
    "compact_plan_for_script",
    "estimate_tokens",
    "format_past_runs_compact",
    "load_stage_style_reference",
    "select_style_sections",
    "slim_schema",
    "summarize_plan_for_shorts",
    "summarize_plan_for_thumbnail",
    "summarize_scenes_for_thumbnail",
    "summarize_script_for_shorts",
]
