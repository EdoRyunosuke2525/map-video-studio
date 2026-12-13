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

# Compound kinds extracted BEFORE single-word SUBJECT_KINDS so "police station" is never
# mistaken for a railway "station" (measured bug: Okayama Kita police station.jpg for
# "Okayama Station building Kita-ku Okayama", and Tsu Police Station for "Tsu Station").
COMPOUND_SUBJECT_KINDS: tuple[tuple[str, str], ...] = (
    (r"\bpolice\s+(?:station|box|headquarters|office)\b", "police_station"),
    (r"\bkoban\b", "police_station"),
    (r"\bfire\s+(?:station|department|house)\b", "fire_station"),
    (r"\b(?:power|thermal\s+power|nuclear\s+power|hydroelectric)\s+(?:station|plant)\b", "power_station"),
    (r"\bpumping\s+station\b", "pumping_station"),
    (r"\b(?:weather|meteorological)\s+(?:station|observatory)\b", "weather_station"),
    (r"\b(?:gas|petrol|fuel|service)\s+station\b", "gas_station"),
    (r"\b(?:roadside\s+station|michi\s+no\s+eki|michinoeki)\b", "roadside_station"),
    (r"\b(?:broadcasting|tv|television|radio)\s+station\b", "broadcasting_station"),
    (r"\bspace\s+station\b", "space_station"),
    (r"\bbus\s+(?:station|terminal|stop)\b", "bus_stop"),
    (r"\bsubway\s+exit\b|\bexit\s*\d+\s*hall\b|\bexit\d+hall\b", "subway_exit"),
    (r"\b(?:railway|train)\s+station\b", "station"),
    (r"\b(?:city|town|village)\s+hall\b|\bmunicipal\s+office\b", "city_hall"),
    (r"\bprefectural\s+(?:government\s+)?office\b", "prefectural_office"),
    (r"\bpost\s+office\b", "post_office"),
    (r"\b(?:shinkin|credit)\s+bank\b", "bank"),
    (r"\bmanhole\s+cover\b", "manhole"),
    (r"\b(?:coat\s+of\s+arms|(?:city|prefectural|town)\s+emblem)\b", "emblem"),
    (r"\b(?:locator|blank)\s+map\b", "locator_map"),
)

# Kinds of subject. A hit whose *title* names a kind the query does not ask for
# ("Seibu Tamagawa-Josui sta" for an aqueduct map) is usually a different subject.
SUBJECT_KINDS = {
    "station", "sta", "stn", "bridge", "school", "university", "temple", "shrine", "castle", "hotel",
    "airport", "museum", "hospital", "clinic", "tower", "stadium", "mall", "church", "park", "dam",
    "port", "harbor", "harbour", "tunnel", "interchange", "bus", "locomotive", "train", "ship",
    "aqueduct", "canal", "river", "pond", "lake", "map", "observatory", "factory", "office",
    "monument", "street", "police", "fire", "bank", "branch", "shinkin", "subway", "exit", "hall",
    "heliport", "manhole", "signboard", "plaque", "flag", "emblem", "logo", "crest", "ticket",
    "timetable", "cemetery", "gravestone", "tomb", "peninsula", "bay", "island", "coast", "skyline",
    "aerial", "cityscape", "panorama", "diagram",
}
SUBJECT_KIND_SYNONYMS = {
    "sta": "station",
    "stn": "station",
    "harbour": "harbor",
    "police": "police_station",
    "shinkin": "bank",
    "cityscape": "skyline",
    "panorama": "skyline",
}

# Japanese subject-kind patterns applied to raw titles & captions (order matters: specific first).
JP_SUBJECT_KINDS: tuple[tuple[str, str], ...] = (
    (r"警察署|交番", "police_station"),
    (r"消防署", "fire_station"),
    (r"発電所", "power_station"),
    (r"浄水場|ポンプ場", "pumping_station"),
    (r"道の駅", "roadside_station"),
    (r"郵便局", "post_office"),
    (r"市役所|区役所|町役場|村役場", "city_hall"),
    (r"県庁|府庁|都庁|道庁", "prefectural_office"),
    (r"銀行|信用金庫|支店", "bank"),
    (r"博物館|美術館|資料館|記念館", "museum"),
    (r"神社|大社|神宮", "shrine"),
    (r"寺院|本堂|山門|五重塔", "temple"),
    (r"大橋|鉄橋|橋梁|吊り橋", "bridge"),
    (r"駅舎|駅", "station"),
    (r"城跡|天守|(?<![宮茨安結岩都稲新赤])城(?![県市町区])", "castle"),
    (r"湖", "lake"),
    (r"運河|堀川|疏水|上水", "canal"),
    (r"川|河川", "river"),
    (r"空港", "airport"),
    (r"港|漁港|埠頭", "port"),
    (r"ダム", "dam"),
    (r"トンネル", "tunnel"),
    (r"病院|診療所", "hospital"),
    (r"小学校|中学校|高校|高等学校|学校", "school"),
    (r"大学", "university"),
    (r"公園|庭園", "park"),
    (r"バス", "bus"),
    (r"マンホール", "manhole"),
    (r"看板|案内板", "signboard"),
    (r"地形図|古地図|絵図|地図", "map"),
    (r"半島", "peninsula"),
    (r"湾", "bay"),
)

# Facility / meta kinds that are NEVER acceptable unless the query or caption explicitly asks for them.
HARD_CONFLICT_KINDS = {
    "police_station", "fire_station", "power_station", "pumping_station", "gas_station",
    "roadside_station", "weather_station", "broadcasting_station", "space_station", "post_office",
    "bank", "branch", "school", "hospital", "clinic", "church", "cemetery", "gravestone", "tomb",
    "manhole", "signboard", "flag", "emblem", "logo", "crest", "ticket", "timetable",
    "locator_map", "subway_exit", "bus_stop",
}

# Landmarks where "<Name> <Kind>" must match the named landmark (prevents "Yamana-jo castle"
# matching "Takasaki Castle" or "Kiriyama Castle" matching "Tsu Castle" via Commons categories).
NAMED_LANDMARK_KINDS = {
    "castle", "station", "bridge", "shrine", "temple", "dam", "airport", "museum", "tower", "observatory",
}
_LANDMARK_STOP_PREFIXES = {
    "old", "new", "former", "modern", "central", "north", "south", "east", "west", "main", "jr",
    "the", "at", "in", "of", "on", "to", "by", "for", "from", "near", "around", "japanese", "japan",
    "historic", "historical", "national", "prefectural", "municipal", "city", "town", "royal",
    "great", "grand", "big", "small", "little", "upper", "lower", "inner", "outer", "ruins", "moat",
    "building", "gate", "keep", "hall", "line", "express", "shinkansen", "railway", "train", "subway",
}

# Biology / wildlife / flora categories & Latin genus tokens (prevents iNaturalist / botanical
# uploads like "Salix reinii Tone River" or "Aythya marila in Ise Bay" on geography queries).
BIOLOGY_CATEGORY_MARKERS = (
    "birds of", "flora of", "plants of", "insects of", "butterflies of", "moths of", "fungi of",
    "animals of", "fauna of", "fishes of", "reptiles of", "amphibians of", "mammals of",
    "wildflowers of", "trees of", "lichens of", "spiders of", "mollusca", "arthropoda",
    "lepidoptera", "coleoptera", "hymenoptera", "diptera", "hemiptera", "odonata", "orthoptera",
    "botany of", "ornithology", "entomology", "inaturalist",
)
BIOLOGY_GENUS_TOKENS = {
    "salix", "aythya", "quercus", "pinus", "prunus", "acer", "ardea", "anas", "larus", "corvus",
    "passer", "papilio", "camellia", "hydrangea", "rhododendron", "fagus", "cryptomeria",
    "chamaecyparis", "alnus", "betula", "populus", "ulmus", "zelkova", "phragmites", "miscanthus",
    "solidago", "artemisia", "polygonum", "carex", "juncus", "typha", "motacilla", "emberiza",
    "turdus", "hypsipetes", "zosterops", "parus", "egretta", "phalacrocorax", "podiceps", "fulica",
    "gallinula", "charadrius", "calidris", "tringa", "sterna", "milvus", "buteo", "falco",
}
NATURE_QUERY_HINTS = {
    "bird", "birds", "flora", "plant", "plants", "tree", "trees", "flower", "flowers", "cherry",
    "sakura", "animal", "animals", "wildlife", "fish", "fishes", "insect", "insects", "butterfly",
    "forest", "willow", "pine", "cedar", "bamboo", "botanical", "species",
}
NATURE_JP_HINTS = ("鳥", "植物", "花", "桜", "魚", "動物", "樹木", "昆虫", "蝶", "柳", "松", "杉")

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


def extract_subject_kinds(norm_text: str, raw_text: str = "") -> set[str]:
    """Extract canonical subject kinds from English (compound-first) and Japanese text."""
    found: set[str] = set()
    working = norm_text or ""
    for pattern, kind in COMPOUND_SUBJECT_KINDS:
        if re.search(pattern, working):
            found.add(kind)
            # Strip matched compound span so "police station" does NOT also emit "station".
            working = re.sub(pattern, " ", working)
    for w in working.split():
        if w in SUBJECT_KINDS:
            found.add(SUBJECT_KIND_SYNONYMS.get(w, w))
    jp_working = raw_text or ""
    if jp_working:
        for pattern, kind in JP_SUBJECT_KINDS:
            if re.search(pattern, jp_working):
                found.add(kind)
                jp_working = re.sub(pattern, " ", jp_working)
    return found


_NAMED_LANDMARK_RE = re.compile(
    r"\b([a-z]{3,})\s+(?:jo\s+)?(castle|station|sta|stn|bridge|shrine|temple|jinja|dam|airport|museum|tower|observatory)\b"
)
_LANDMARK_KIND_MAP = {"sta": "station", "stn": "station", "jinja": "shrine"}


def extract_named_landmarks(norm_text: str) -> list[tuple[str, str]]:
    """Extract ``(name, kind)`` pairs such as ``('takasaki', 'castle')`` or ``('yamana', 'castle')``."""
    working = norm_text or ""
    for pattern, _ in COMPOUND_SUBJECT_KINDS:
        working = re.sub(pattern, " ", working)
    out: list[tuple[str, str]] = []
    for m in _NAMED_LANDMARK_RE.finditer(working):
        name = m.group(1)
        kind = _LANDMARK_KIND_MAP.get(m.group(2), m.group(2))
        if name in _LANDMARK_STOP_PREFIXES or name in SUBJECT_KINDS or name in GENERIC_TOKENS:
            continue
        pair = (name, kind)
        if pair not in out:
            out.append(pair)
    return out


def is_biology_candidate(
    title_text: str,
    categories_text: str,
    query_norm: str,
    caption: str = "",
) -> bool:
    """True when a Commons hit is a flora/fauna/taxonomy specimen but the query isn't about nature."""
    q_words = set(query_norm.split())
    if q_words & NATURE_QUERY_HINTS or any(h in (caption or "") for h in NATURE_JP_HINTS):
        return False
    cat_norm = normalize_text(categories_text)
    if any(marker in cat_norm for marker in BIOLOGY_CATEGORY_MARKERS):
        return True
    title_words = title_text.split()
    if title_words and title_words[0] in BIOLOGY_GENUS_TOKENS:
        return True
    return False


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
    media_kind: str = "",
) -> dict[str, Any]:
    """Score one search hit against the full query. Returns ``{score, reject, reason, ...}``."""
    tokens = query_tokens(query)
    raw_text = " ".join([title or "", description or "", categories or "", object_name or ""])
    raw_title_obj = " ".join([title or "", object_name or ""])
    text = candidate_text(title, description, categories, object_name)
    title_text = normalize_text(raw_title_obj)
    query_norm = normalize_text(query)

    total = sum(w for _, w in tokens) or 1.0
    matched = [t for t, _ in tokens if _has_word(text, t)]
    coverage = sum(w for t, w in tokens if t in matched) / total
    title_hits = sum(1 for t, _ in tokens if _has_word(title_text, t))
    non_generic_title_hits = sum(1 for t, w in tokens if w >= 1.0 and _has_word(title_text, t))

    # Japanese-titled Commons files are often the most relevant ones for local history:
    # caption keyword coverage counts like the English query coverage.
    jp_words = caption_keywords(caption)
    jp_hits = [w for w in jp_words if w in raw_text]
    jp_title_hits = [w for w in jp_words if w in raw_title_obj]
    jp_coverage = (sum(len(w) for w in jp_hits) / sum(len(w) for w in jp_words)) if jp_words else 0.0
    score = max(coverage, jp_coverage) + 0.25 * min(coverage, jp_coverage) + min(0.1, 0.04 * title_hits)

    q_kinds = extract_subject_kinds(query_norm, caption)
    t_kinds = extract_subject_kinds(title_text, raw_title_obj)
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
    # 1. Incompatible facility / meta subject kind (e.g. "Okayama Kita police station" for
    #    "Okayama Station", "Tsu Police Station" for "Tsu Station", "Shinkin Bank" for "skyline").
    hard_conflicts = (t_kinds & HARD_CONFLICT_KINDS) - q_kinds
    if hard_conflicts:
        reject = f"kind_conflict:{'/'.join(sorted(hard_conflicts))}"
    # Vehicle-focused shot ("Gunma Chuo Bus 513 at Maebashi Station") when asking for a station/view.
    if not reject and "bus" in t_kinds and "bus" not in q_kinds:
        reject = "kind_conflict:bus"
    # Map/archive query returning a physical structure photo (e.g. "児島湾大橋" for "Kojima Bay old map").
    if not reject and "map" in q_kinds and "map" not in t_kinds:
        phys_conflict = t_kinds & {"bridge", "station", "castle", "shrine", "temple", "hospital", "school", "bank", "bus", "train"}
        if phys_conflict:
            reject = f"kind_conflict:{'/'.join(sorted(phys_conflict))}"
    # Broad landscape / skyline / coastal query returning a specific unrelated facility or waterbody
    # (e.g. "Subway Sannomiya exit1hall" for "skyline", "児島湖" for "Kojima peninsula").
    if not reject and (q_kinds & {"skyline", "aerial", "peninsula", "bay", "coast"}):
        broad_conflict = (t_kinds & {"lake", "bridge", "bank", "branch", "subway", "exit", "hall", "bus", "hospital", "school", "station"}) - q_kinds
        if broad_conflict:
            reject = f"kind_conflict:{'/'.join(sorted(broad_conflict))}"
    # Photo scene returning a diagram/map/logo/emblem.
    if not reject and media_kind == "photo":
        non_photo = (t_kinds & {"locator_map", "diagram", "logo", "emblem", "flag", "crest"}) - q_kinds
        if non_photo:
            reject = f"kind_conflict:{'/'.join(sorted(non_photo))}"
    # Archival document scene returning an unrelated modern snapshot (e.g. 2010s/2020s DSC_ street photo).
    if not reject and media_kind == "archive":
        archive_blob = f"{title} {categories} {object_name}".lower()
        has_archive_cue = bool(
            re.search(
                r"\b(map|maps|chart|document|archive|manuscript|book|page|print|woodblock|ukiyo|engraving|"
                r"plan|blueprint|old|historic|historical|vintage|edo|meiji|taisho|showa|1[6-8]\d\d|19[0-6]\d)\b"
                r"|古地図|絵図|地図|文書|史料|資料|記録|公報|統計|図面|明治|大正|昭和|江戸|旧版|戦前",
                archive_blob,
            )
        )
        looks_modern_camera = bool(
            re.search(r"\b(?:dsc|dscn|img|p1\d{5}|pxl)[_-]?\d|\b20[0-2]\d[-_./]?\d{2}\b", title, re.IGNORECASE)
        )
        modern_photo_kinds = {"street", "station", "bus", "train", "skyline", "park", "mall", "hotel", "office", "city_hall"}
        if not has_archive_cue and (looks_modern_camera or (t_kinds & modern_photo_kinds)):
            reject = "archive_modern_photo"

    # 2. Named landmark mismatch: query asks for "Takasaki Castle" / "Tsu Castle", hit title names
    #    "Yamana-jo castle" / "Kiriyama Castle" (matched only via Commons city categories).
    if not reject and not jp_title_hits:
        q_landmarks = extract_named_landmarks(query_norm)
        t_landmarks = extract_named_landmarks(title_text)
        for q_name, q_kind in q_landmarks:
            if _has_word(title_text, q_name):
                continue
            other_names = [t_name for t_name, t_kind in t_landmarks if t_kind == q_kind and t_name != q_name]
            if other_names:
                reject = f"landmark_mismatch:{q_name}!={other_names[0]}"
                break

    # 3. Biology / wildlife / botanical specimen photos on geography queries.
    if not reject and is_biology_candidate(title_text, categories, query_norm, caption):
        reject = "biology_subject"

    # 4. Place / city / foreign conflicts.
    q_places = places_in(query_norm)
    c_places = places_in(text)
    if not reject and q_places and c_places and not (q_places & c_places):
        reject = f"place_conflict:{'/'.join(sorted(c_places))}"
    # Same prefecture, other municipality: 「Yamaguchi city hall」 → 「Shimonoseki City Hall」.
    q_cities = cities_in(query_norm)
    t_cities = cities_in(title_text)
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

    # 5. Title-only grounding: if the candidate matched ONLY via Commons categories/description
    #    with zero specific query token or Japanese caption keyword in its title, reject it.
    if not reject and non_generic_title_hits == 0 and not jp_title_hits and tokens:
        reject = "no_title_match"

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
