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
    "versus": {"need": r"(vs|VS|ＶＳ|と.{1,14}(の差|の明暗|を分け|で)|より|明暗|分け|抜かれ|逆転)", "bonus": r"(なぜ|？)", "label": "A vs B／明暗"},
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
STIFF_PHRASES = ("について", "を徹底解説", "徹底解説", "とは何か", "の歴史", "を解説", "を考察", "その理由とは", "の真相とは", "を含むのに")
# Technical or abstract jargon that underperforms on home/browse feeds compared to plain curiosity.
JARGON_TITLE_WORDS = ("DID", "都市雇用圏", "物差しを変えると", "再逆転", "2極", "二極", "昼夜間人口")
# Interchangeable tails that fit every theme (the old fallback template won 5 runs with them).
GENERIC_TAILS = ("標高図と古地図で解く街の謎", "標高図と古地図で解く境界の謎", "地図を重ねると見える理由", "地図で解く街の謎")

# Measured hit (runs/20261128_matsuyama-vs-takamatsu-shikoku, CTR 9.5 %, browse 96.3 %):
# 「なぜ四国の玄関口・高松より松山の方が人口が多い？」 = the status everyone knows
# (STATUS_LABEL) + a reversal of it (REVERSAL) inside the mobile head. The thumbnail carried
# the gap number (9.4万人), the title the paradox of status — see docs/hit_analysis.md.
STATUS_LABEL_RE = re.compile(
    r"(玄関口|県庁所在地|県都|日本一|全国一|県内一|県内最大|最大都市|最大の|日本最大|首位|中心都市|政令市|"
    r"城下町|港町|宿場町|門前町|大都市|商都|学都|首都|副都心|司令塔|新幹線駅|ターミナル|始発駅|"
    r"[0-9０-９]+万都市|第[0-9０-９一二三四五]の都市|[二三]大都市|唯一|最古|最長|最短|最多|最少)"
)
REVERSAL_RE = re.compile(
    r"(より.{0,10}(の方|が多|が大き|が上|が先|を抜|に勝)|なのに|のに|を抜い|抜かれ|逆転|負け|追い越|"
    r"じゃない|ではない|なれなかった|になれず|止まった|消えた|しかない)"
)
STATUS_HEAD_CHARS = 32  # the status + its reversal must both survive the feed truncation
_QTY_RE = re.compile(r"(\d{1,3}(?:,\d{3})+|\d+(?:\.\d+)?)\s*(億|万|千)?(?:\s*(\d+)\s*千)?")


def status_reversal(text: str, head_chars: int = STATUS_HEAD_CHARS) -> bool:
    """True when the head pairs a well-known status (玄関口・県庁所在地・日本一…) with its reversal."""
    head = _clean(text)[:head_chars]
    return bool(STATUS_LABEL_RE.search(head) and REVERSAL_RE.search(head))


def parse_jp_quantities(text: str) -> list[float]:
    """Numbers in Japanese copy/narration as plain values: 「9.4万人」「9万4千人」→ 94000.

    Used to check that the thumbnail's gap number is the one the title/narration speaks
    (the hit spoke 「約9万4千人」 within 15 s of the thumbnail promising 「9.4万人」).
    """
    out: list[float] = []
    s = str(text or "").translate(str.maketrans("０１２３４５６７８９．，", "0123456789.,"))
    for m in _QTY_RE.finditer(s):
        try:
            value = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        unit = m.group(2)
        if unit == "億":
            value *= 1e8
        elif unit == "万":
            value = value * 1e4 + (float(m.group(3)) * 1e3 if m.group(3) else 0.0)  # 「9万4千」
        elif unit == "千":
            value *= 1e3
        out.append(value)
    return out


def shares_quantity(a: str, b: str, rel_tol: float = 0.03) -> bool:
    """True when copy ``a`` and text ``b`` mention the same quantity (within ``rel_tol``)."""
    qa = [q for q in parse_jp_quantities(a) if q >= 10]
    qb = [q for q in parse_jp_quantities(b) if q >= 10]
    return any(abs(x - y) <= rel_tol * max(x, y) for x in qa for y in qb)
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
    if any(tail in t for tail in GENERIC_TAILS):
        score -= 8
        notes.append("どの企画にも付く汎用の締め")
    if any(j in t for j in JARGON_TITLE_WORDS):
        score -= 4
        notes.append("専門語・抽象語（ホーム一覧で伝わりにくい）")
    if status_reversal(t):
        score += 10
        notes.append("常識の肩書き＋逆転（実測CTR6.0〜9.5%の勝ち型）")
    if genre == "versus" and re.match(r"^[^なぜ]{1,14}(?:vs|VS|ＶＳ)", t) and not status_reversal(t) and "なぜ" not in t[:10]:
        score -= 4
        notes.append("冒頭が「A vs B」直置き（なぜ〔肩書き〕・AよりBの方が…が強い）")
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
    # Role split of the hit: thumbnail = the gap number (「9.4万人も多い」), title = the status
    # paradox (「四国の玄関口・高松より松山」). Leading the title with the thumbnail's own gap
    # number spends the title's 28 visible characters on what the viewer already sees.
    emph = [str(s.get("emphasis_word") or "") for s in (thumbnail_specs or []) if isinstance(s, dict)]
    if genre == "versus" and len([q for q in parse_jp_quantities(t) if q >= 10]) >= 2 and not any(e and shares_quantity(e, head) for e in emph):
        score += 4
        notes.append("両者の実数対比で補完")
    if any(e and shares_quantity(e, head) for e in emph):
        score -= 4
        notes.append("サムネの強調数字を冒頭で重複（タイトルは肩書きと逆説で補完）")
    return {
        "title": t,
        "score": round(score, 1),
        "head": head,
        "pattern": detect_pattern(t),
        "length": n,
        "notes": notes,
    }


def place_tokens(place_names: Iterable[str]) -> set[str]:
    """「愛媛県松山市・香川県高松市」 → {愛媛県松山市, 松山市, 松山, 香川県高松市, 高松市, 高松, …}.

    The prefecture prefix must be stripped: the hit title said 「高松より松山」, and the old
    matcher (only the trailing 市 removed → 「愛媛県松山」) reported 「地名がない」 for it.
    """
    out: set[str] = set()
    for raw in place_names:
        for part in re.split(r"[・、,／/（）()\s]|と", _clean(raw)):
            part = part.strip()
            if not part:
                continue
            muni = re.sub(r"^.{2,3}?[都道府県](?=.)", "", part)
            for tok in (part, muni, re.sub(r"[都道府県市町村区郡]$", "", muni), re.sub(r"[都道府県]$", "", part)):
                if len(tok) >= 2:
                    out.add(tok)
    return out


def _short_places(place_names: Iterable[str]) -> set[str]:
    return place_tokens(place_names)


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
        # First sentence only, never cut mid-phrase: the old 30-char cut produced
        # 「…集まる「四国？ 地図を重ねると見える理由」 (unbalanced bracket, broken sense).
        first = re.split(r"(?<=[。！？!?])", paradox)[0].rstrip("。")
        balanced = all(first.count(o) == first.count(c) for o, c in ("「」", "『』", "（）", "()"))
        if 10 <= len(first) <= 34 and balanced:
            head = first if place_short in first or any(p in first for p in place_tokens([place])) else f"{place_short}｜{first}"
            if not re.search(r"[？?]$", head):
                head += "？"
            out.append({"title": f"{head} 地図を重ねると見える理由", "pattern": "question", "rationale": "逆説を冒頭に置いた疑問型"})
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

    from src.fact_consistency import reconcile_event_years, script_narration, unresolved

    narration = script_narration(script_data)
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for opt in pool:
        title, fact_notes = reconcile_event_years(_clean(opt["title"])[:100], narration)
        key = re.sub(r"\s+", "", title)
        if len(title) < 5 or key in seen:
            continue
        seen.add(key)
        row = score_title(title, place_names=place_tokens, thumbnail_specs=thumb_variants, genre=genre)
        if fact_notes:
            row["notes"] = [*row["notes"], *fact_notes]
            if unresolved(fact_notes):
                row["score"] = round(row["score"] - 30, 1)  # a wrong fact in the title is never worth the CTR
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
