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
