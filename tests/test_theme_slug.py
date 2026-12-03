"""Readable run_id / theme_slug for Japanese --theme values (no LLM, dictionary based)."""

from __future__ import annotations

import copy
import re

import pytest

import pipeline
from src.config import load_config
from src.run_manager import create_run, slugify_theme
from src.theme_slug import kana_to_romaji, readable_slug

SLUG_RE = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")


@pytest.mark.parametrize(
    "theme,expected",
    [
        ("仙台一極集中", "sendai-concentration"),
        ("長野 vs 松本", "nagano-vs-matsumoto"),
        ("長野VS松本｜なぜ50kmで分かれた？", "nagano-vs-matsumoto"),
        ("なぜ駅が1つもない？ 14万人の街5選", "no-station-towns-5"),
        ("東京の暮らしやすい路線5選", "tokyo-livable-rail-lines-5"),
        ("熊本・阿蘇地下水", "kumamoto-aso-groundwater"),
        ("なぜ小樽は札幌に抜かれた？", "otaru-sapporo-overtaken"),
        ("うるま市と宜野湾市", "uruma-ginowan"),
        ("なぜ周りに何もない盆地に31万人？ 旭川の成り立ち", "asahikawa-basin"),
    ],
)
def test_japanese_themes_become_readable_slugs(theme, expected):
    slug = readable_slug(theme)
    assert slug == expected
    assert SLUG_RE.match(slug) and len(slug) <= 40


def test_long_titles_stay_short_and_keep_the_list_count():
    slug = readable_slug("江戸時代に城下町も宿場もなかった大都市5選！札幌・呉・旭川・相模原・八幡｜軍港・鉄道・工場が生んだ新興都市")
    assert SLUG_RE.match(slug) and len(slug) <= 40 and slug.endswith("-5") and "sapporo" in slug


def test_never_empty_and_hash_only_as_last_resort():
    assert readable_slug("なぜ？").startswith("theme-")
    assert readable_slug("") .startswith("theme-")
    assert not re.search(r"[0-9a-f]{6}$", readable_slug("札幌の謎"))


def test_kana_romaji_and_katakana_loanwords():
    assert kana_to_romaji("カルデラ") == "karudera"
    assert kana_to_romaji("いっしょ") == "issho"
    assert readable_slug("阿蘇カルデラの地下水") == "aso-caldera-groundwater"  # dictionary beats romaji
    assert readable_slug("札幌のニュータウン") == "sapporo-nyutaun"  # unknown katakana → romaji


def test_preferred_slug_wins_unless_hash_like():
    assert slugify_theme("長野vs松本", preferred_slug="My Custom Slug") == "my-custom-slug"
    assert slugify_theme("長野vs松本", preferred_slug="5-1ad0a6") == "nagano-vs-matsumoto"


def test_repeated_theme_gets_numbered_run_ids(tmp_path):
    slug = slugify_theme("仙台一極集中")
    a = create_run(tmp_path, slug, date_str="20261202")
    b = create_run(tmp_path, slug, date_str="20261202")
    assert a.run_id == "20261202_sendai-concentration"
    assert b.run_id == "20261202_sendai-concentration-2"


@pytest.fixture()
def cfg(tmp_path):
    c = load_config(load_env=False)
    c.raw = copy.deepcopy(c.raw)
    c.raw["project"]["runs_dir"] = str(tmp_path / "runs")
    return c


def test_cli_theme_creates_readable_run_dir(cfg, monkeypatch):
    monkeypatch.setattr(pipeline, "load_config", lambda *_a, **_k: cfg)
    assert pipeline.main(["theme", "--theme", "長野 vs 松本", "--llm-backend", "agy"]) == 0
    # The same explicit theme again is a complete duplicate: refused unless --allow-duplicate.
    assert pipeline.main(["theme", "--theme", "長野 vs 松本", "--llm-backend", "agy"]) == 2
    assert pipeline.main(["theme", "--theme", "長野 vs 松本", "--allow-duplicate", "--llm-backend", "agy"]) == 0
    assert pipeline.main(
        ["theme", "--theme", "長野 vs 松本", "--slug", "nagano-matsumoto-rivalry", "--allow-duplicate", "--llm-backend", "agy"]
    ) == 0
    names = sorted(p.name.split("_", 1)[1] for p in cfg.runs_dir.iterdir() if p.is_dir() and not p.name.startswith("."))
    assert names == ["nagano-matsumoto-rivalry", "nagano-vs-matsumoto", "nagano-vs-matsumoto-2"]
