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

# Genre "winning syntax" (src/theme_genres.py slugs): what the first 28 characters should carry.
GENRE_HEAD_RULES: dict[str, dict[str, Any]] = {
    "why_paradox": {"need": r"(なぜ|どうして)", "bonus": r"(のに|なのに|[0-9０-９]+万?人)", "label": "なぜ＋地名＋数字の逆説"},
    "ranking_list": {"need": r"[0-9０-９]+選", "bonus": r"(なのに|ない|だけ|共通|法則|意外)", "label": "条件の落差＋〇選"},
    "versus": {"need": r"(vs|VS|ＶＳ|と.{1,8}(の差|の明暗|で)|より|明暗|分かれ)", "bonus": r"(なぜ|？)", "label": "A vs B／明暗"},
    "border_mystery": {"need": r"(県境|市境|境界|飛び地|境目)", "bonus": r"(なぜ|？|川|渡らず)", "label": "奇妙な境界＋なぜ"},
    "rise_and_fall": {"need": r"(かつて|日本一|県内一|抜かれ|転落|逆転|衰退|消え)", "bonus": r"[0-9０-９]", "label": "かつての栄光と今の落差"},
    "infrastructure_fork": {"need": r"(駅|新幹線|鉄道|線路|港|空港|道路|高速)", "bonus": r"(なぜ|ない|通らない|避け|曲が)", "label": "インフラの不自然さ"},
    "hidden_terrain": {"need": r"(川|谷|盛土|地形|湖|沼|干拓|埋め立て|暗渠|消えた)", "bonus": r"(下|足元|昔|かつて|知らない|なぜ)", "label": "足元に隠れた地形"},
}
GENRE_BY_FORMAT = {
    "multi_city_list": "ranking_list",
    "versus_compare": "versus",
    "boundary_mystery": "border_mystery",
    "single_deep_dive": "why_paradox",
}
# Mechanical / explanatory phrasing that reads like a generated or textbook title.
STIFF_PHRASES = ("について", "を徹底解説", "徹底解説", "とは何か", "の歴史", "を解説", "を考察", "その理由とは", "の真相とは")
_SYMBOL_RE = re.compile(r"[【】「」『』｜|!！?？…・〜～:：/／]")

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


def infer_genre(plan_data: dict[str, Any] | None) -> str:
    theme = (plan_data or {}).get("theme", {}) if isinstance(plan_data, dict) else {}
    return str(theme.get("genre") or GENRE_BY_FORMAT.get(str(theme.get("format_type") or ""), ""))


def score_title(
    title: str,
    *,
    place_names: Iterable[str] = (),
    thumbnail_specs: Iterable[dict[str, Any]] | None = None,
    genre: str = "",
) -> dict[str, Any]:
    """Return {score, head, pattern, notes} for a candidate title (higher is better)."""
    t = _clean(title)
    head = t[:MOBILE_HEAD_CHARS]
    notes: list[str] = []
    score = 50.0
    rule = GENRE_HEAD_RULES.get(genre)
    if rule:
        if re.search(rule["need"], head):
            score += 8
            notes.append(f"ジャンルの型（{rule['label']}）")
        elif re.search(rule["need"], t):
            score += 2
            notes.append("ジャンルの決め手が後半にある")
        else:
            score -= 8
            notes.append(f"ジャンルの型が弱い（{rule['label']}）")
        if re.search(rule["bonus"], head):
            score += 3
    # The first ~10 characters must already hook (feed thumbnails cut very early on small phones).
    first = t[:10]
    if not (_NUM_RE.search(first) or _QUESTION_RE.search(first) or any(p in first for p in _short_places(place_names))):
        score -= 5
        notes.append("最初の10字に地名・数字・問いがない")
    stiff = [w for w in STIFF_PHRASES if w in t]
    if stiff:
        score -= 6 * len(stiff)
        notes.append("説明調: " + "/".join(stiff))
    symbols = len(_SYMBOL_RE.findall(t))
    if symbols > 4:
        score -= (symbols - 4) * 2.5
        notes.append(f"記号が多い({symbols})")
    if t.count("？") + t.count("?") > 2:
        score -= 4
        notes.append("？の連発")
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
    short_places = _short_places(place_names)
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
    # Title × thumbnail: reward a hook the thumbnail does NOT already show (a 2nd number / place).
    thumb_text = "".join(_thumb_phrases(thumbnail_specs))
    if thumb_text:
        extra_nums = [m.group(0) for m in _NUM_RE.finditer(head) if m.group(0) not in thumb_text]
        extra_places = [p for p in short_places if p in head and p not in thumb_text]
        if extra_nums or extra_places:
            score += 4
            notes.append("サムネに無い情報で補完")
    return {
        "title": t,
        "score": round(score, 1),
        "head": head,
        "pattern": detect_pattern(t),
        "length": n,
        "notes": notes,
    }


def _short_places(place_names: Iterable[str]) -> set[str]:
    places = [p for p in (_clean(x) for x in place_names) if len(p) >= 2]
    short = {re.sub(r"[都道府県市町村区郡]$", "", p) for p in places} | set(places)
    return {p for p in short if len(p) >= 2}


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
    genre: str | None = None,
) -> tuple[str, list[str], list[dict[str, Any]]]:
    """Return (recommended title, 3-5 candidates, analysis rows) ranked by CTR heuristics."""
    genre = genre if genre is not None else infer_genre(plan_data)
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
        row = score_title(title, place_names=place_tokens, thumbnail_specs=thumb_variants, genre=genre)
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
