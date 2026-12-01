"""CTR-oriented YouTube title selection for the long-form video (and its Shorts).

Titles come from two places:

* `title_options` designed by the LLM in the *same* thumbnail call (no extra LLM request),
  so the title can complement — not copy — the thumbnail copy;
* deterministic candidates built from the plan (core question, hook paradox, numbers).

Every candidate is scored with transparent heuristics that encode the channel's rules:
front-load the gap (number / question / contrast + place name) into the first 28 characters
(what survives truncation in the mobile feed), keep 28-52 characters, don't echo the thumbnail
text, and never use clickbait wording that the video cannot back up.
"""

from __future__ import annotations

import re
from typing import Any, Iterable

MOBILE_HEAD_CHARS = 28
IDEAL_MIN, IDEAL_MAX = 28, 52
CLICKBAIT_WORDS = ("衝撃", "ヤバい", "やばい", "驚愕", "絶対", "閲覧注意", "誰も知らない", "9割が知らない", "ガチ")
FORBIDDEN_PHRASES = ("土地の理由", "とちのりゆう", "tochinoriyuu")
_NUM_RE = re.compile(r"[0-9０-９]+(?:[.,][0-9０-９]+)?\s*(?:万人|億人|千人|人|km²|km|m|ｍ|%|％|倍|年|県|選|位|市|町|村|分|円|万)?")
_QUESTION_RE = re.compile(r"(なぜ|どうして|何が|なに|？|\?)")
_CONTRAST_RE = re.compile(r"(のに|なのに|vs|VS|ＶＳ|より|逆転|明暗|差|半分|倍|消えた|なかった|ない)")

PATTERN_LABELS = {
    "question": "疑問型",
    "number_gap": "数字ギャップ型",
    "contrast": "対比型",
    "list": "〇選型",
    "reveal": "種明かし予告型",
}


def _clean(text: Any) -> str:
    return " ".join(str(text or "").split()).strip()


def detect_pattern(title: str) -> str:
    head = title[:MOBILE_HEAD_CHARS]
    if re.search(r"[0-9０-９]+選", title):
        return "list"
    if re.search(r"(vs|VS|ＶＳ|と.+の差|明暗|逆転)", head):
        return "contrast"
    if _QUESTION_RE.search(head):
        return "question"
    if _NUM_RE.search(head):
        return "number_gap"
    return "reveal"


def _thumb_phrases(thumbnail_specs: Iterable[dict[str, Any]] | None) -> list[str]:
    phrases: list[str] = []
    for spec in thumbnail_specs or []:
        for key in ("top_hook", "bottom_impact"):
            val = re.sub(r"[？?！!\s]", "", str(spec.get(key) or ""))
            if len(val) >= 4:
                phrases.append(val)
    return phrases


def score_title(
    title: str,
    *,
    place_names: Iterable[str] = (),
    thumbnail_specs: Iterable[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Return {score, head, pattern, notes} for a candidate title (higher is better)."""
    t = _clean(title)
    head = t[:MOBILE_HEAD_CHARS]
    notes: list[str] = []
    score = 50.0
    n = len(t)
    if IDEAL_MIN <= n <= IDEAL_MAX:
        score += 8
    elif n < IDEAL_MIN:
        score -= (IDEAL_MIN - n) * 0.8
        notes.append(f"短すぎ({n}字): 数字か地名で謎の輪郭を補う")
    else:
        score -= (n - IDEAL_MAX) * 0.6
        notes.append(f"長すぎ({n}字): 後半は一覧で切れる")
    if _NUM_RE.search(head):
        score += 10
        notes.append("冒頭に数字")
    if _QUESTION_RE.search(head):
        score += 8
        notes.append("冒頭に問い")
    if _CONTRAST_RE.search(head):
        score += 6
        notes.append("冒頭に対比・逆説")
    places = [p for p in (_clean(x) for x in place_names) if len(p) >= 2]
    short_places = {re.sub(r"[都道府県市町村区郡]$", "", p) for p in places} | set(places)
    short_places = {p for p in short_places if len(p) >= 2}
    if any(p in head for p in short_places):
        score += 10
        notes.append("冒頭に地名")
    elif any(p in t for p in short_places):
        score += 4
    else:
        score -= 8
        notes.append("地名がない")
    if any(w in t for w in CLICKBAIT_WORDS):
        score -= 25
        notes.append("誇張語（釣り）を含む")
    if any(w.lower() in t.lower() for w in FORBIDDEN_PHRASES):
        score -= 100
        notes.append("禁止フレーズ")
    if t.endswith("…"):
        score -= 15
        notes.append("途中で切れている")
    if t.count("【") > 1:
        score -= 5
    copied = [ph for ph in _thumb_phrases(thumbnail_specs) if ph in re.sub(r"[？?！!\s]", "", t)]
    if copied:
        score -= 6 * len(copied)
        notes.append("サムネ文言の丸写し: " + "/".join(copied))
    return {
        "title": t,
        "score": round(score, 1),
        "head": head,
        "pattern": detect_pattern(t),
        "length": n,
        "notes": notes,
    }


def _first_number(texts: Iterable[str]) -> str:
    for text in texts:
        m = re.search(r"[0-9０-９][0-9０-９.,]*\s*(?:万人|億人|千人|人|km²|km|m|%|％|倍|年|県|市町村|か所|カ所)", text or "")
        if m:
            return m.group(0).replace(" ", "")
    return ""


def build_deterministic_titles(plan_data: dict[str, Any] | None, script_data: dict[str, Any]) -> list[dict[str, Any]]:
    """Pattern-based fallback candidates from the plan (used when the LLM gave no options)."""
    theme = (plan_data or {}).get("theme", {}) if isinstance(plan_data, dict) else {}
    base = _clean(theme.get("title") or script_data.get("video_title"))
    place = _clean(theme.get("target_place") or script_data.get("target_place"))
    place_short = re.split(r"[（(・、と]", place)[0][:12] if place else ""
    question = _clean(theme.get("core_question")).rstrip("。")
    paradox = _clean(theme.get("hook_paradox")).rstrip("。")
    featured = [_clean(p) for p in (theme.get("featured_places") or []) if _clean(p)]
    facts: list[str] = []
    for ch in (plan_data or {}).get("chapters") or []:
        for f in (ch.get("key_facts") or [])[:2] if isinstance(ch, dict) else []:
            facts.append(_clean(f.get("metric_or_quote") if isinstance(f, dict) else f))
    number = _first_number([base, paradox, question, *facts])

    out: list[dict[str, Any]] = []
    if base:
        out.append({"title": base, "pattern": detect_pattern(base), "rationale": "企画タイトル"})
    if paradox and place_short:
        head = paradox if len(paradox) <= 30 else paradox[:30].rstrip("、の")
        if place_short not in head:
            head = f"{place_short}｜{head}"
        out.append({"title": f"{head}？ 地図を重ねると見える理由", "pattern": "question", "rationale": "逆説を冒頭に置いた疑問型"})
    if number and place_short:
        out.append(
            {
                "title": f"{place_short}の「{number}」はなぜ？ 標高図と古地図で解く{('境界' if '境' in base else '街')}の謎",
                "pattern": "number_gap",
                "rationale": "数字を冒頭20字に入れた数字ギャップ型",
            }
        )
    if len(featured) >= 2 and re.search(r"[0-9０-９]+選", base) is None and theme.get("format_type") == "versus_compare":
        out.append(
            {"title": f"{featured[0]}と{featured[1]}、明暗を分けたのは地形だった？", "pattern": "contrast", "rationale": "2地点対比型"}
        )
    return out


def select_titles(
    plan_data: dict[str, Any] | None,
    script_data: dict[str, Any],
    thumbnail_spec: dict[str, Any] | None = None,
    *,
    max_candidates: int = 5,
) -> tuple[str, list[str], list[dict[str, Any]]]:
    """Return (recommended title, 3-5 candidates, analysis rows) ranked by CTR heuristics."""
    theme = (plan_data or {}).get("theme", {}) if isinstance(plan_data, dict) else {}
    places = [theme.get("target_place"), script_data.get("target_place"), *(theme.get("featured_places") or [])]
    place_tokens: list[str] = []
    for p in places:
        for tok in re.split(r"[（）()・、,／/\s]|と", _clean(p)):
            if len(tok) >= 2:
                place_tokens.append(tok)
    thumb_variants = [v for v in ((thumbnail_spec or {}).get("variants") or []) if isinstance(v, dict)]
    if not thumb_variants and thumbnail_spec:
        thumb_variants = [thumbnail_spec]

    llm_block = (thumbnail_spec or {}).get("youtube_titles") or {}
    llm_opts = [o for o in (llm_block.get("options") or []) if isinstance(o, dict) and _clean(o.get("title"))]
    llm_rec = llm_block.get("recommended_index") if isinstance(llm_block.get("recommended_index"), int) else None

    pool: list[dict[str, Any]] = []
    for i, opt in enumerate(llm_opts):
        pool.append({**opt, "source": "llm", "llm_recommended": i == llm_rec})
    for opt in build_deterministic_titles(plan_data, script_data):
        pool.append({**opt, "source": "rule"})

    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for opt in pool:
        title = _clean(opt["title"])[:100]
        key = re.sub(r"\s+", "", title)
        if len(title) < 5 or key in seen:
            continue
        seen.add(key)
        row = score_title(title, place_names=place_tokens, thumbnail_specs=thumb_variants)
        if opt.get("source") == "llm":
            row["score"] = round(row["score"] + 4 + (4 if opt.get("llm_recommended") else 0), 1)
        row["pattern"] = opt.get("pattern") or row["pattern"]
        row["pattern_label"] = PATTERN_LABELS.get(row["pattern"], row["pattern"])
        row["source"] = opt.get("source", "rule")
        if opt.get("rationale"):
            row["rationale"] = _clean(opt["rationale"])[:160]
        rows.append(row)

    rows.sort(key=lambda r: r["score"], reverse=True)
    # Prefer distinct patterns in the shortlist so A/B tests compare different angles.
    shortlist: list[dict[str, Any]] = []
    used_patterns: set[str] = set()
    for row in rows:
        if row["pattern"] not in used_patterns or len(shortlist) >= 3:
            shortlist.append(row)
            used_patterns.add(row["pattern"])
        if len(shortlist) >= max_candidates:
            break
    for row in rows:
        if len(shortlist) >= max(3, min(max_candidates, len(rows))):
            break
        if row not in shortlist:
            shortlist.append(row)
    shortlist.sort(key=lambda r: r["score"], reverse=True)
    for rank, row in enumerate(shortlist, start=1):
        row["rank"] = rank
    titles = [r["title"] for r in shortlist]
    fallbacks = [
        f"{_clean(theme.get('title') or script_data.get('video_title'))}【地図解説】",
        "なぜそこに街ができたのか？ 地図と一次資料で読む日本の地理",
        "地図を重ねると見えてくる、日本の街の意外な成り立ち",
    ]
    for fb in fallbacks:
        if len(titles) >= 3:
            break
        if len(fb) >= 5 and fb not in titles:
            titles.append(fb[:100])
    return titles[0], titles[:max_candidates], shortlist
