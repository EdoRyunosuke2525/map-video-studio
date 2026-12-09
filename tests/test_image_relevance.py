"""Relevance gate for free-image search hits (src/assets/image_relevance.py)."""

from __future__ import annotations

from unittest.mock import patch

from src.assets import image_fetcher
from src.assets.ndl_fetcher import is_rights_allowed, score_ndl_title, search_keywords
from src.assets.image_relevance import caption_keywords, is_acceptable, places_in, query_tokens, score_candidate

ARAKAWA_Q = "Arakawa river embankment Edogawa Koto Tokyo"


def test_wrong_prefecture_hit_is_rejected():
    kofu = score_candidate(
        ARAKAWA_Q,
        title="Arakawa river, Kofu city area, and Yatsugatake Mountains.jpg",
        categories="Arakawa River (Yamanashi)|Kofu",
        caption="荒川の堤防と東京東部の低地",
    )
    assert kofu["reject"].startswith("place_conflict")
    tokyo = score_candidate(
        ARAKAWA_Q,
        title="Arakawa River embankment near Funabori, Edogawa, Tokyo.jpg",
        caption="荒川の堤防と東京東部の低地",
        width=1600,
        height=1000,
    )
    assert is_acceptable(tokyo, 0.34)


def test_foreign_hit_is_rejected_unless_query_names_the_country():
    loco = score_candidate(
        "DC AC railway electrification diagram",
        title="BL based WCAM-2P loco - 21867.jpg",
        categories="WCAM-2 locomotives|Indian Railways",
    )
    assert loco["reject"].startswith("foreign")
    ok = score_candidate("Korea railway DC AC dead section", title="Korea Railway DC-AC Deadsection sign.JPG")
    assert not ok["reject"]
    byline = score_candidate(
        "Inokashira Park pond Kichijoji",
        title="Inokashira Park @ Kichijoji (9434339262).jpg",
        description="Photo by Guilhem Vellut from Annecy, France",
    )
    assert not byline["reject"]


def test_japanese_titled_file_matches_through_the_caption():
    hit = score_candidate(
        "Tamagawa Josui canal green path Mitaka",
        title="玉川上水第二緑道.jpg",
        caption="三鷹付近の玉川上水と緑道",
    )
    assert is_acceptable(hit, 0.34)
    assert "玉川上水" in hit["caption_hits"]
    assert caption_keywords("直流区間と交流区間（図解イメージ）") == ["直流区間", "交流区間"]


def test_unrelated_and_other_subject_hits_score_low():
    q = "Tamagawa Josui aqueduct Edo period old map"
    bridge = score_candidate(
        q, title='"GINNNANN-BASI", meaning the bridge ginkgo. railway bridge to Nakajima aircraft plant - panoramio.jpg'
    )
    station = score_candidate(q, title="Seibu Tamagawa-Josui sta 20200524.jpg")
    aqueduct = score_candidate(q, title="Tamagawa Josui aqueduct old map of Edo.jpg")
    assert not is_acceptable(bridge, 0.34)
    assert station["kind_mismatch"] and station["score"] < aqueduct["score"]


def test_tokens_and_places():
    toks = dict(query_tokens("Ōtakanomori Station old photo JR"))
    assert toks["otakanomori"] == 1.5 and toks["old"] == 0.5 and toks["jr"] == 0.5
    assert places_in("kofu city area") == {"yamanashi"}
    assert places_in("mie prefecture coast") == {"mie"}
    assert places_in("we mie") == set()


def _page(index: int, title: str, categories: str = "", url: str = "") -> dict:
    return {
        "index": index,
        "title": f"File:{title}",
        "imageinfo": [
            {
                "mime": "image/jpeg",
                "width": 1600,
                "height": 1000,
                "url": url or f"https://upload.wikimedia.org/x/{index}.jpg",
                "descriptionurl": f"https://commons.wikimedia.org/wiki/File:{index}",
                "extmetadata": {
                    "LicenseShortName": {"value": "CC BY-SA 4.0"},
                    "Artist": {"value": "Tester"},
                    "Categories": {"value": categories},
                },
            }
        ],
    }


def test_search_skips_wrong_place_first_hit_and_logs_rejections():
    payload = {
        "query": {
            "pages": {
                "1": _page(1, "The Arakawa river and the Kofu city area.JPG", "Kofu|Yamanashi Prefecture"),
                "2": _page(2, "Arakawa River levee in Edogawa Tokyo.jpg", "Arakawa River (Kanto)|Edogawa, Tokyo"),
            }
        }
    }

    class Resp:
        status_code = 200
        headers: dict = {}

        def raise_for_status(self):
            return None

        def json(self):
            return payload

    rejected: list[dict] = []
    with patch.object(image_fetcher, "_COMMONS_MIN_INTERVAL_SEC", 0.0), patch(
        "src.assets.image_fetcher.requests.get", return_value=Resp()
    ):
        hit = image_fetcher.search_wikimedia_commons(
            ARAKAWA_Q, "https://commons.example/api.php", "UA", ["CC BY-SA"], caption="荒川の堤防", rejected=rejected
        )
    assert hit and "Edogawa" in hit["title"]
    assert hit["relevance_score"] > 0.34
    assert any(r["reason"].startswith("place_conflict") for r in rejected)


def test_ndl_title_scoring_and_rights():
    ref = "玉川上水の流路を描いた古図 玉川上水の流路を描いた古図"
    route_map = score_ndl_title("玉川上水神田上水線路図", ref, "JapaneseClassicalBook")
    book = score_ndl_title("玉川上水の建設者安松金右衛門", ref, "Book")
    unrelated = score_ndl_title("百貨店法反対声明書", "東急・五島慶太", "Book")
    assert route_map > book >= 0.4 and unrelated == 0.0
    assert search_keywords("城西南地区開発趣意書", "東急・五島慶太（図解イメージ）") == ["城西南地区開発趣意書", "東急", "五島慶太"]
    assert is_rights_allowed("pdm", ["pdm", "cc0"])
    assert not is_rights_allowed(None, ["pdm"]) and not is_rights_allowed("undet", ["pdm"])
    assert not is_rights_allowed("ccbync", ["pdm", "ccbync"])


def test_police_station_rejected_for_railway_station_query():
    """Regression: Okayama Station -> Okayama Kita police station & Tsu Station -> Tsu Police Station."""
    okayama_police = score_candidate(
        "Okayama Station building Kita-ku Okayama",
        title="Okayama Kita police station.jpg",
        caption="岡山駅駅舎",
        media_kind="photo",
    )
    assert okayama_police["reject"] == "kind_conflict:police_station"
    assert not is_acceptable(okayama_police, 0.34)

    tsu_police = score_candidate(
        "Tsu Station building Tsu Mie",
        title="Tsu Police Station 20091217.jpg",
        caption="津駅駅舎",
        media_kind="photo",
    )
    assert tsu_police["reject"] == "kind_conflict:police_station"

    # Real railway station building (including East/West Exit shots) must pass.
    okayama_station = score_candidate(
        "Okayama Station building Kita-ku Okayama",
        title="JR Okayama Station East Exit 2023.jpg",
        caption="岡山駅駅舎",
        media_kind="photo",
        width=1600,
        height=1000,
    )
    assert is_acceptable(okayama_station, 0.34)


def test_wrong_named_landmark_rejected_despite_city_category():
    """Regression: Yamana-jo castle for Takasaki Castle; Kiriyama Castle for Tsu Castle."""
    yamana = score_candidate(
        "Takasaki Castle moat Takasaki Gunma",
        title="Yamana-jo castle.jpg",
        categories="Castles in Takasaki, Gunma",
        caption="高崎城の堀",
        media_kind="archive",
    )
    assert yamana["reject"].startswith("landmark_mismatch:takasaki")
    assert not is_acceptable(yamana, 0.34)

    kiriyama = score_candidate(
        "Tsu Castle ruins stone wall Tsu Mie",
        title="Kiriyama Castle ruins 2.jpg",
        categories="Castles in Tsu, Mie",
        caption="津城跡の石垣",
        media_kind="photo",
    )
    assert kiriyama["reject"].startswith("landmark_mismatch:tsu")


def test_biology_and_unrelated_facility_hits_rejected():
    """Regression: flora/fauna specimens, bank branches, subway exit halls, and buses."""
    willow = score_candidate(
        "Tone River Maebashi Gunma",
        title="Salix reinii Tone River Maebashi1.JPG",
        categories="Flora of Gunma Prefecture",
        caption="利根川",
    )
    assert willow["reject"] == "biology_subject"

    duck = score_candidate(
        "Ise Bay coast Yokkaichi Tsu Mie",
        title="Aythya marila mariloides in Ise Bay s2.JPG",
        categories="Birds of Mie Prefecture",
        caption="伊勢湾岸",
    )
    assert duck["reject"] == "biology_subject"

    bank = score_candidate(
        "Maebashi Takasaki Gunma skyline",
        title="Takasaki Shinkin Bank Maebashi Minami branch.jpg",
        caption="前橋と高崎の市街地",
    )
    assert bank["reject"].startswith("kind_conflict:")

    subway_exit = score_candidate(
        "Kobe Sannomiya urban skyline Hyogo",
        title="Subway Sannomiya Hanadokeimae exit1hall.jpg",
        caption="神戸三宮の市街地",
        media_kind="photo",
    )
    assert subway_exit["reject"].startswith("kind_conflict:")

    bus = score_candidate(
        "Maebashi Station Maebashi Gunma",
        title="Gunma Chuo Bus 513 at Maebashi Station 02.jpg",
        caption="前橋駅",
        media_kind="photo",
    )
    assert bus["reject"] == "kind_conflict:bus"


def test_japanese_subject_kind_conflicts_rejected():
    """Regression: 児島湾大橋 for old topographic map; 児島湖 for Kojima peninsula."""
    bridge = score_candidate(
        "Kojima Bay old topographic map Okayama",
        title="児島湾大橋 - panoramio.jpg",
        caption="児島湾の旧地形図",
        media_kind="archive",
    )
    assert bridge["reject"] == "kind_conflict:bridge"

    lake = score_candidate(
        "Kojima peninsula Kurashiki Okayama",
        title="児島湖 - panoramio.jpg",
        caption="児島半島",
    )
    assert lake["reject"] == "kind_conflict:lake"

    # Matching Japanese subject kind (Lake Kojima embankment) passes cleanly.
    embankment = score_candidate(
        "Kojima Lake embankment Okayama",
        title="児島湖締切堤防の夕日(2011年11月26日撮影).JPG",
        caption="児島湖締切堤防",
        media_kind="photo",
    )
    assert is_acceptable(embankment, 0.34)


def test_query_variants_strip_ward_tokens_and_add_jp_keywords():
    variants = image_fetcher._build_query_variants(
        "Okayama Station building Kita-ku Okayama",
        caption="岡山駅駅舎と駅前広場",
    )
    assert "Okayama Station building Okayama" in variants
    assert any("岡山駅駅舎" in v for v in variants)
