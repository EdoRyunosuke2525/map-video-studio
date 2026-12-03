"""Relevance scoring for free-image search hits (Wikimedia Commons).

Commons full-text search happily returns a photo of the *Arakawa in Kofu* for
"Arakawa river embankment Edogawa Koto Tokyo", or an Indian locomotive for a Japanese
DC/AC diagram, once the query has been shortened to its first two words. Taking the
first hit therefore put wrong-place photos into videos. This module scores every hit
against the **full** query (and the Japanese caption) and rejects hits that

* cover too little of the query (``min_score``),
* name a Japanese prefecture / major city while the query names a different one,
* name, in the title, a different municipality of the same prefecture (``city_conflict``), or
* name a foreign country the query does not mention (the channel is about Japan).

Pure functions only, so the rules are unit-testable without network access.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Any

# Words that say little about *what* is pictured: they still count, at half weight.
GENERIC_TOKENS = {
    "old", "photo", "photograph", "image", "picture", "view", "diagram", "illustration",
    "period", "era", "area", "city", "town", "japan", "japanese", "historic", "historical",
    "landscape", "scenery", "aerial", "street", "building", "modern", "today", "present",
    "early", "late", "century", "style", "scene", "near", "around", "district",
}
STOP_TOKENS = {"the", "of", "and", "in", "at", "on", "for", "with", "from", "to", "a", "an", "by", "jpg", "jpeg", "png", "file"}

# Prefecture (and major-city → prefecture) romaji. Used only for *conflict* detection.
PREFECTURES = [
    "hokkaido", "aomori", "iwate", "miyagi", "akita", "yamagata", "fukushima", "ibaraki", "tochigi",
    "gunma", "saitama", "chiba", "tokyo", "kanagawa", "niigata", "toyama", "ishikawa", "fukui",
    "yamanashi", "nagano", "gifu", "shizuoka", "aichi", "mie", "shiga", "kyoto", "osaka", "hyogo",
    "nara", "wakayama", "tottori", "shimane", "okayama", "hiroshima", "yamaguchi", "tokushima",
    "kagawa", "ehime", "kochi", "fukuoka", "saga", "nagasaki", "kumamoto", "oita", "miyazaki",
    "kagoshima", "okinawa",
]
CITY_PREFECTURE = {
    "sapporo": "hokkaido", "asahikawa": "hokkaido", "hakodate": "hokkaido", "sendai": "miyagi",
    "morioka": "iwate", "koriyama": "fukushima", "iwaki": "fukushima", "mito": "ibaraki", "tsukuba": "ibaraki",
    "utsunomiya": "tochigi", "maebashi": "gunma", "takasaki": "gunma", "kawagoe": "saitama",
    "omiya": "saitama", "funabashi": "chiba", "kashiwa": "chiba", "yokohama": "kanagawa",
    "kawasaki": "kanagawa", "sagamihara": "kanagawa", "yokosuka": "kanagawa", "kamakura": "kanagawa",
    "odawara": "kanagawa", "hachioji": "tokyo", "tachikawa": "tokyo", "kanazawa": "ishikawa",
    "kofu": "yamanashi", "matsumoto": "nagano", "hamamatsu": "shizuoka", "nagoya": "aichi",
    "toyota": "aichi", "toyohashi": "aichi", "yokkaichi": "mie", "otsu": "shiga", "sakai": "osaka",
    "kobe": "hyogo", "himeji": "hyogo", "kurashiki": "okayama", "fukuyama": "hiroshima",
    "shimonoseki": "yamaguchi", "takamatsu": "kagawa", "matsuyama": "ehime", "kitakyushu": "fukuoka",
    "hakata": "fukuoka", "naha": "okinawa",
    # Measured wrong hits: 「Shinsyu, Suwa」 for a Yamaguchi scene, 「Shimonoseki City Hall」 for
    # 「Yamaguchi city hall」 (same prefecture — caught by the city check below).
    "suwa": "nagano", "shinshu": "nagano", "shinsyu": "nagano", "otaru": "hokkaido", "kushiro": "hokkaido",
    "obihiro": "hokkaido", "tomakomai": "hokkaido", "hachinohe": "aomori", "hirosaki": "aomori",
    "hitachi": "ibaraki", "numazu": "shizuoka", "kure": "hiroshima", "onomichi": "hiroshima",
    "kokura": "fukuoka", "moji": "fukuoka", "kurume": "fukuoka", "sasebo": "nagasaki",
    "tomigusuku": "okinawa", "okazaki": "aichi", "ichinomiya": "aichi", "tsu": "mie", "nishinomiya": "hyogo",
    "amagasaki": "hyogo", "akashi": "hyogo", "uji": "kyoto", "nishinomiya shi": "hyogo",
}
# Romaji that are also everyday words / parts of other names: city-level checks skip them.
AMBIGUOUS_CITY_TOKENS = {"tsu", "kure", "moji", "uji", "hitachi"}
# Some prefecture names are also common words / river or ward names elsewhere.
AMBIGUOUS_PLACE_TOKENS = {"mie", "saga", "nara", "toyota", "chiba", "kochi"}

FOREIGN_TOKENS = {
    "india", "indian", "china", "chinese", "korea", "korean", "taiwan", "taiwanese", "france",
    "germany", "italy", "russia", "russian", "thailand", "vietnam", "indonesia", "philippines",
    "australia", "canada", "brazil", "spain", "switzerland", "netherlands", "england", "usa",
    "singapore", "malaysia", "mongolia", "mexico", "peru", "argentina", "austria", "belgium",
    "poland", "sweden", "norway", "finland", "denmark", "turkey", "egypt", "kenya",
    "beijing", "shanghai", "seoul", "busan", "taipei", "mumbai", "delhi", "paris", "london",
    "berlin", "manila", "bangkok",
}
FOREIGN_TOKENS |= {
    # Measured: 「Parsons Blvd; Rush Hour E train to 179th St」 (New York) passed as a Tokyo commuter train.
    "manhattan", "brooklyn", "queens", "bronx", "nyc", "chicago", "boston", "seattle", "california",
    "texas", "florida", "hawaii", "america", "american", "european", "scotland", "ireland", "portugal",
    "greece", "czech", "hungary", "ukraine", "israel", "iran", "pakistan", "bangladesh", "nepal",
    "cambodia", "myanmar", "blvd",
}
FOREIGN_PHRASES = (
    "united states", "united kingdom", "hong kong", "new zealand", "south africa", "new york",
    "los angeles", "san francisco", "washington dc", "sri lanka",
)

# Kinds of subject. A hit whose *title* names a kind the query does not ask for
# ("Seibu Tamagawa-Josui sta" for an aqueduct map) is usually a different subject.
SUBJECT_KINDS = {
    "station", "sta", "stn", "bridge", "school", "university", "temple", "shrine", "castle", "hotel",
    "airport", "museum", "hospital", "tower", "stadium", "mall", "church", "park", "dam", "port",
    "harbor", "harbour", "tunnel", "interchange", "bus", "locomotive", "train", "ship", "aqueduct",
    "canal", "river", "pond", "lake", "map", "observatory", "factory", "office", "monument", "street",
}
SUBJECT_KIND_SYNONYMS = {"sta": "station", "stn": "station", "harbour": "harbor"}

_CJK_RUN = re.compile(r"[㐀-鿿゠-ヿー々〆]{2,}")
_CJK_SPLIT = re.compile(r"[のとやへにでをがは・、。（）()「」『』\s]+")


def normalize_text(value: str) -> str:
    """Lowercase, strip macrons (ō → o) and turn separators into spaces."""
    text = unicodedata.normalize("NFKD", value or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower()
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[_\-,.;:/|()\[\]{}\"'!?+&=#@*~]+", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def query_tokens(query: str) -> list[tuple[str, float]]:
    """Content tokens of a search query with weights (first token = subject, generic = half)."""
    out: list[tuple[str, float]] = []
    seen: set[str] = set()
    for word in normalize_text(query).split():
        if word in STOP_TOKENS or word in seen or len(word) < 2:
            continue
        seen.add(word)
        # Generic words and 2-letter tokens ("dc", "ac", "jr") are weak evidence.
        weight = 0.5 if (word in GENERIC_TOKENS or len(word) <= 2) else 1.0
        if not out and weight == 1.0:
            weight = 1.5
        out.append((word, weight))
    return out


def caption_keywords(caption: str) -> list[str]:
    """Kanji / katakana keywords (≥2 chars) from a Japanese caption, e.g. 玉川上水, 荒川."""
    words: list[str] = []
    for part in _CJK_SPLIT.split(caption or ""):
        for run in _CJK_RUN.findall(part):
            if run not in words and not run.endswith("イメージ"):
                words.append(run)
    return words[:6]


def _has_word(text: str, word: str) -> bool:
    if re.search(rf"(?<![a-z0-9]){re.escape(word)}s?(?![a-z0-9])", text):
        return True
    # Japanese romaji compounds: "tamagawajosui", "inokashirakoen" …
    return len(word) >= 5 and word in text.replace(" ", "")


def places_in(text: str) -> set[str]:
    """Prefectures named (directly or via a major city) in normalised text."""
    found: set[str] = set()
    for pref in PREFECTURES:
        if pref in AMBIGUOUS_PLACE_TOKENS:
            if re.search(rf"(?<![a-z]){pref} (prefecture|ken)(?![a-z])", text):
                found.add(pref)
        elif _has_word(text, pref):
            found.add(pref)
    for city, pref in CITY_PREFECTURE.items():
        if city in AMBIGUOUS_PLACE_TOKENS:
            continue
        if re.search(rf"(?<![a-z]){city}(?![a-z])", text):
            found.add(pref)
    return found


def cities_in(text: str) -> set[str]:
    """Municipalities named in normalised text: major-city romaji or 「<prefecture> city / shi」."""
    found: set[str] = set()
    for city in CITY_PREFECTURE:
        if city in AMBIGUOUS_PLACE_TOKENS or city in AMBIGUOUS_CITY_TOKENS or " " in city:
            continue
        if re.search(rf"(?<![a-z]){city}(?: (?:city|shi))?(?![a-z])", text):
            found.add(city)
    for pref in PREFECTURES:
        if re.search(rf"(?<![a-z]){pref}(?: |-)?(?:city|shi)(?![a-z])", text):
            found.add(pref)
    return found


_YEAR_RE = re.compile(r"(?<!\d)(1[6-9]\d{2}|20\d{2})(?!\d)")


def years_in(text: str) -> set[int]:
    return {int(y) for y in _YEAR_RE.findall(text or "")}


def foreign_in(text: str) -> set[str]:
    found = {w for w in FOREIGN_TOKENS if re.search(rf"(?<![a-z]){w}(?![a-z])", text)}
    found.update(p for p in FOREIGN_PHRASES if p in text)
    return found


def candidate_text(title: str, description: str = "", categories: str = "", object_name: str = "") -> str:
    return normalize_text(" ".join([title or "", description or "", categories or "", object_name or ""]))


def score_candidate(
    query: str,
    *,
    title: str,
    description: str = "",
    categories: str = "",
    object_name: str = "",
    caption: str = "",
    width: int = 0,
    height: int = 0,
) -> dict[str, Any]:
    """Score one search hit against the full query. Returns ``{score, reject, reason, ...}``."""
    tokens = query_tokens(query)
    raw_text = " ".join([title or "", description or "", categories or "", object_name or ""])
    text = candidate_text(title, description, categories, object_name)
    title_text = normalize_text(title)

    total = sum(w for _, w in tokens) or 1.0
    matched = [t for t, _ in tokens if _has_word(text, t)]
    coverage = sum(w for t, w in tokens if t in matched) / total
    title_hits = sum(1 for t, _ in tokens if _has_word(title_text, t))

    # Japanese-titled Commons files are often the most relevant ones for local history:
    # caption keyword coverage counts like the English query coverage.
    jp_words = caption_keywords(caption)
    jp_hits = [w for w in jp_words if w in raw_text]
    jp_coverage = (sum(len(w) for w in jp_hits) / sum(len(w) for w in jp_words)) if jp_words else 0.0
    score = max(coverage, jp_coverage) + 0.25 * min(coverage, jp_coverage) + min(0.1, 0.04 * title_hits)

    q_kinds = {SUBJECT_KIND_SYNONYMS.get(t, t) for t, _ in tokens if t in SUBJECT_KINDS}
    t_kinds = {SUBJECT_KIND_SYNONYMS.get(w, w) for w in title_text.split() if w in SUBJECT_KINDS}
    kind_mismatch = bool(t_kinds) and not (t_kinds & q_kinds)
    if kind_mismatch:
        score -= 0.2

    if width and height:
        aspect = width / max(1, height)
        if 1.2 <= aspect <= 2.2:
            score += 0.05
        elif aspect < 0.9:
            score -= 0.1
        if width >= 1200:
            score += 0.03

    reject = ""
    query_norm = normalize_text(query)
    q_places = places_in(query_norm)
    c_places = places_in(text)
    if q_places and c_places and not (q_places & c_places):
        reject = f"place_conflict:{'/'.join(sorted(c_places))}"
    # Same prefecture, other municipality: 「Yamaguchi city hall」 → 「Shimonoseki City Hall」.
    q_cities = cities_in(query_norm)
    t_cities = cities_in(normalize_text(" ".join([title or "", object_name or ""])))
    if not reject and q_cities and t_cities and not (q_cities & t_cities):
        reject = f"city_conflict:{'/'.join(sorted(t_cities))}"
    # A dated subject (「Kanpo 1959」) must not come back as a document from another era (2017).
    q_years, t_years = years_in(query), years_in(title)
    if q_years and t_years and min(abs(a - b) for a in q_years for b in t_years) > 10:
        score -= 0.3
    q_foreign = foreign_in(query_norm)
    # Title + categories only: Flickr-import descriptions often carry the photographer's
    # home town ("Guilhem Vellut from Annecy, France") for perfectly Japanese photos.
    c_foreign = foreign_in(candidate_text(title, "", categories, object_name)) - q_foreign
    if not reject and c_foreign and not q_foreign:
        reject = f"foreign:{'/'.join(sorted(c_foreign))}"

    return {
        "score": round(score, 3),
        "coverage": round(coverage, 3),
        "matched": matched,
        "caption_hits": jp_hits,
        "kind_mismatch": kind_mismatch,
        "reject": reject,
    }


def is_acceptable(scored: dict[str, Any], min_score: float) -> bool:
    return not scored.get("reject") and float(scored.get("score", 0.0)) >= min_score
