"""YouTube auto-upload: scheduling, ledger, main→Shorts linking, duplicate prevention, CLI wiring.

No test talks to YouTube: uploads go through ``FakeYouTubeClient``.
"""

from __future__ import annotations

import copy
import json
import subprocess
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest

import pipeline
from src.config import load_config
from src.run_manager import RunPaths
from src.schema_validator import validate_json
from src.stages import upload_stage
from src.stages.upload_stage import (
    MAIN_URL_PLACEHOLDER,
    build_video_body,
    clip_description,
    clip_tags,
    inject_main_url,
    resolve_target_playlist,
    run_upload_stage,
    upload_settings,
)
from src.youtube_client import YouTubeUploadError, redact
from src.youtube_ledger import load_ledger, scheduled_main_times
from src.youtube_schedule import (
    resolve_upload_modes,
    JST,
    DEFAULT_SCHEDULE,
    build_schedule,
    parse_publish_at,
    pick_main_publish_at,
    plan_shorts_publish_at,
    schedule_settings,
    to_rfc3339,
)

REPO = Path(__file__).resolve().parents[1]
SCHED = schedule_settings({})


def jst(y, m, d, hh=0, mm=0):
    return datetime(y, m, d, hh, mm, tzinfo=JST)


# ------------------------------------------------------------------------------------------
# Scheduling
# ------------------------------------------------------------------------------------------


def test_main_defaults_to_18_jst_same_day_when_enough_lead():
    dt, _ = pick_main_publish_at(SCHED, now=jst(2026, 12, 5, 9, 0))
    assert to_rfc3339(dt) == "2026-12-05T18:00:00+09:00"


def test_main_rolls_to_next_day_when_too_late():
    dt, _ = pick_main_publish_at(SCHED, now=jst(2026, 12, 5, 17, 30))
    assert to_rfc3339(dt) == "2026-12-06T18:00:00+09:00"


def test_main_skips_days_already_in_ledgers():
    taken = ["2026-12-05T18:00:00+09:00", "2026-12-06T09:00:00Z"]  # 2nd = 18:00 JST on the 6th
    dt, notes = pick_main_publish_at(SCHED, now=jst(2026, 12, 5, 8, 0), taken_main_times=taken)
    assert to_rfc3339(dt) == "2026-12-07T18:00:00+09:00"
    assert any("already has" in n for n in notes)


def test_two_shorts_same_day_19_and_next_day_12():
    plan = build_schedule(SCHED, now=jst(2026, 12, 5, 8, 0), shorts_count=2, publish_at="2026-12-10")
    d = plan.as_dict()
    assert d["main_publish_at"] == "2026-12-10T18:00:00+09:00"
    assert d["shorts_publish_at"] == ["2026-12-10T19:00:00+09:00", "2026-12-11T12:00:00+09:00"]


def test_single_short_defaults_to_same_day_19():
    plan = build_schedule(SCHED, now=jst(2026, 12, 5, 8, 0), shorts_count=1, publish_at="2026-12-10")
    assert plan.as_dict()["shorts_publish_at"] == ["2026-12-10T19:00:00+09:00"]


def test_single_short_slot_is_configurable():
    cfg = schedule_settings({"single_short_slot": {"day_offset": 1, "time": "12:00"}})
    plan = build_schedule(cfg, now=jst(2026, 12, 5, 8, 0), shorts_count=1, publish_at="2026-12-10")
    assert plan.as_dict()["shorts_publish_at"] == ["2026-12-11T12:00:00+09:00"]


def test_late_main_pushes_first_short_after_it():
    plan = build_schedule(SCHED, now=jst(2026, 12, 5, 8, 0), shorts_count=2, publish_at="2026-12-10 20:30")
    d = plan.as_dict()
    assert d["main_publish_at"] == "2026-12-10T20:30:00+09:00"
    assert d["shorts_publish_at"][0] == "2026-12-10T21:30:00+09:00"  # main + 60 min guard
    assert d["shorts_publish_at"][1] == "2026-12-11T12:00:00+09:00"


def test_very_late_main_keeps_shorts_strictly_ordered():
    plan = build_schedule(SCHED, now=jst(2026, 12, 5, 8, 0), shorts_count=2, publish_at="2026-12-10T23:30")
    main, s1, s2 = plan.main_publish_at, *plan.shorts_publish_at
    assert main < s1 < s2
    assert to_rfc3339(s1) == "2026-12-11T00:30:00+09:00"
    assert to_rfc3339(s2) == "2026-12-11T12:00:00+09:00"


def test_shorts_for_already_published_main_roll_into_future():
    plan = build_schedule(
        SCHED,
        now=jst(2026, 12, 20, 13, 0),
        shorts_count=2,
        existing_main_publish_at="2026-12-10T18:00:00+09:00",
    )
    s1, s2 = plan.shorts_publish_at
    assert s1 > jst(2026, 12, 20, 13, 0) and s1.hour == 19
    assert s2 > s1 and s2.hour == 12


def test_publish_at_forms_and_rfc3339_offsets():
    t18 = DEFAULT_SCHEDULE["main_time"]
    from src.youtube_schedule import parse_hhmm

    d, t, absolute = parse_publish_at("2026-12-24", default_time=parse_hhmm(t18))
    assert (str(d), t.strftime("%H:%M"), absolute) == ("2026-12-24", "18:00", None)
    d, t, absolute = parse_publish_at("21:15", default_time=parse_hhmm(t18))
    assert d is None and t.strftime("%H:%M") == "21:15"
    _, _, absolute = parse_publish_at("2026-12-24T09:00:00Z", default_time=parse_hhmm(t18))
    assert to_rfc3339(absolute) == "2026-12-24T18:00:00+09:00"
    with pytest.raises(ValueError):
        parse_publish_at("tomorrow-ish", default_time=parse_hhmm(t18))


def test_past_explicit_publish_time_is_rejected():
    with pytest.raises(ValueError):
        pick_main_publish_at(SCHED, now=jst(2026, 12, 5, 19, 0), publish_at="2026-12-05")


def test_time_only_override_picks_next_free_day():
    dt, _ = pick_main_publish_at(SCHED, now=jst(2026, 12, 5, 20, 0), publish_at="21:30")
    assert to_rfc3339(dt) == "2026-12-05T21:30:00+09:00"


# ------------------------------------------------------------------------------------------
# Text helpers
# ------------------------------------------------------------------------------------------


def test_inject_main_url_replaces_placeholder_line():
    desc = f"lead\n\n▶ 本編（フル解説）: 題名\n　※ {MAIN_URL_PLACEHOLDER}（関連動画にも設定推奨）\n\n#Shorts"
    out = inject_main_url(desc, "MAINID12345")
    assert "https://www.youtube.com/watch?v=MAINID12345" in out
    assert MAIN_URL_PLACEHOLDER not in out
    assert inject_main_url(out, "MAINID12345") == out  # idempotent


def test_inject_main_url_without_placeholder():
    out = inject_main_url("just text", "X1")
    assert out.startswith("▶ 本編（フル解説）: https://www.youtube.com/watch?v=X1")


def test_clip_helpers_respect_youtube_limits():
    long = "\n".join(["あ" * 100] * 30)  # 9000 bytes
    clipped = clip_description(long + "<b>")
    assert len(clipped.encode("utf-8")) <= 4900 and "<" not in clipped
    tags = clip_tags(["#地理", "地理", "a b"] + [f"tag{i}" * 10 for i in range(40)])
    assert tags[:2] == ["地理", "a b"]
    assert sum(len(t) for t in tags) <= 500


def test_redact_strips_tokens_and_secrets():
    text = (
        'token ya29.a0AbCdEf-123 refresh 1//0gABCDEFGHIJKLMNOPQRSTUVWXYZ "client_secret": "abc123" '
        "GOCSPX-zzz http://localhost:1/?state=x&code=4/0Abc-def Bearer xyz.abc error code: 403"
    )
    out = redact(text)
    for secret in ["ya29.a0AbCdEf", "1//0gABCDEFG", "abc123", "GOCSPX-zzz", "4/0Abc-def", "xyz.abc"]:
        assert secret not in out
    assert "error code: 403" in out


# ------------------------------------------------------------------------------------------
# Upload orchestration with a fake client
# ------------------------------------------------------------------------------------------


class FakeYouTubeClient:
    def __init__(
        self,
        related_field: tuple[str, str] | None = None,
        fail_kinds: set[str] | None = None,
        existing_playlist_items: dict[str, list[str]] | None = None,
        fail_playlists: set[str] | None = None,
    ) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.related = related_field
        self.fail_titles = fail_kinds or set()
        self.fail_playlists = fail_playlists or set()
        self.videos: dict[str, dict[str, Any]] = {}
        self.playlist_items: dict[str, list[str]] = {
            k: list(v) for k, v in (existing_playlist_items or {}).items()
        }
        self._n = 0

    def insert_video(self, video_path: Path, body: dict[str, Any], *, notify_subscribers: bool) -> dict[str, Any]:
        self.calls.append(("insert", copy.deepcopy(body)))
        for marker in self.fail_titles:
            if marker in body["snippet"]["title"]:
                raise YouTubeUploadError("HTTP 400 uploadLimitExceeded access_token=ya29.SECRET")
        self._n += 1
        vid = f"VID{self._n:08d}"
        self.videos[vid] = copy.deepcopy(body)
        return {"id": vid, **body}

    def set_thumbnail(self, video_id: str, image_path: Path) -> dict[str, Any]:
        self.calls.append(("thumbnail", video_id))
        return {}

    def get_video(self, video_id: str, parts: str = "snippet,status") -> dict[str, Any] | None:
        self.calls.append(("get", video_id))
        v = self.videos.get(video_id)
        return {"id": video_id, **copy.deepcopy(v)} if v else None

    def update_video(self, body: dict[str, Any], parts: str) -> dict[str, Any]:
        self.calls.append(("update", copy.deepcopy(body)))
        self.videos[body["id"]].update(copy.deepcopy({k: v for k, v in body.items() if k != "id"}))
        return body

    def related_video_field(self, candidates: list[str]) -> tuple[str, str] | None:
        return self.related

    def discovery_revision(self) -> str:
        return "20261104"

    def list_playlists(self, *, max_results: int = 50) -> list[dict[str, Any]]:
        self.calls.append(("list_playlists", max_results))
        return [{"id": pid, "snippet": {"title": pid}} for pid in self.playlist_items]

    def list_playlist_items(self, playlist_id: str, *, max_results: int = 50) -> list[dict[str, Any]]:
        self.calls.append(("list_playlist_items", playlist_id))
        return [
            {"contentDetails": {"videoId": vid}, "snippet": {"resourceId": {"videoId": vid}}}
            for vid in self.playlist_items.get(playlist_id, [])
        ]

    def add_video_to_playlist(
        self,
        playlist_id: str,
        video_id: str,
        *,
        position: int | None = None,
    ) -> dict[str, Any]:
        self.calls.append(("playlist_insert", (playlist_id, video_id)))
        if playlist_id in self.fail_playlists:
            raise YouTubeUploadError(f"playlistItems.insert failed Bearer ya29.SECRET for {playlist_id}")
        self.playlist_items.setdefault(playlist_id, []).append(video_id)
        return {"id": f"PLI_{playlist_id}_{video_id}", "snippet": {"playlistId": playlist_id, "resourceId": {"videoId": video_id}}}

    def inserts(self) -> list[dict[str, Any]]:
        return [b for name, b in self.calls if name == "insert"]

    def playlist_inserts(self) -> list[tuple[str, str]]:
        return [pair for name, pair in self.calls if name == "playlist_insert"]


@pytest.fixture()
def cfg(tmp_path):
    """Scheduled-upload configuration (``main_mode: schedule``) used by the scheduling tests."""
    c = load_config(load_env=False)
    c.raw = copy.deepcopy(c.raw)
    c.raw["project"]["runs_dir"] = str(tmp_path / "runs")
    c.raw.setdefault("youtube_upload", {})["main_mode"] = "schedule"
    return c


@pytest.fixture()
def default_cfg(tmp_path):
    """The shipped configuration: main video unlisted, Shorts follow the main video."""
    c = load_config(load_env=False)
    c.raw = copy.deepcopy(c.raw)
    c.raw["project"]["runs_dir"] = str(tmp_path / "runs")
    return c


def _short_meta(run_id: str, short_id: str, title: str) -> dict[str, Any]:
    return {
        "generated_at": "2026-12-01T00:00:00+09:00",
        "run_id": run_id,
        "short_id": short_id,
        "title": f"{title} #Shorts",
        "description": f"{title}の謎。\n\n▶ 本編（フル解説）: 本編タイトル\n　※ {MAIN_URL_PLACEHOLDER}（関連動画にも設定推奨）\n\n#Shorts #地理",
        "hashtags": ["#Shorts", "#地理"],
        "tags": ["地理"],
        "category_id": "27",
        "default_language": "ja",
        "privacy_status": "private",
        "duration_sec": 40.0,
        "video_path": f"out/shorts/{short_id}/video.mp4",
        "thumbnail_path": f"out/shorts/{short_id}/thumbnail.png",
        "main_video_title": "本編タイトル",
        "ai_disclosure": True,
    }


def make_run(cfg, run_id: str = "20261201_test-run", shorts: int = 2, main: bool = True) -> RunPaths:
    root = cfg.runs_dir / run_id
    rp = RunPaths(run_id=run_id, root=root)
    rp.out_dir.mkdir(parents=True, exist_ok=True)
    if main:
        rp.video_file.write_bytes(b"\x00" * 1024)
        rp.thumbnail_file.write_bytes(b"\x89PNG fake")
        rp.youtube_metadata_file.write_text(
            json.dumps(
                {
                    "generated_at": "2026-12-01T00:00:00+09:00",
                    "run_id": run_id,
                    "title": "本編タイトル <テスト>",
                    "title_candidates": ["本編タイトル", "候補2のタイトル", "候補3のタイトル"],
                    "description": "本編の概要欄です。00:00 導入\n01:00 本題",
                    "tags": ["地理", "歴史", "地形", "都市", "日本"],
                    "category_id": "27",
                    "default_language": "ja",
                    "default_audio_language": "ja",
                    "privacy_status": "private",
                    "chapters": [{"time": "00:00", "seconds": 0, "title": "導入"}],
                    "video_path": "out/video.mp4",
                    "thumbnail_path": "out/thumbnail.png",
                    "ai_disclosure": True,
                    "credits_summary": {"tts_engine": "x", "tts_voice": "y", "map_sources": [], "software": "z"},
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    for i in range(1, shorts + 1):
        sid = f"short_0{i}"
        d = rp.short_out_dir(sid)
        d.mkdir(parents=True, exist_ok=True)
        (d / "video.mp4").write_bytes(b"\x01" * 512)
        (d / "thumbnail.png").write_bytes(b"\x89PNG fake")
        (d / "youtube_metadata.json").write_text(json.dumps(_short_meta(run_id, sid, f"ショート{i}"), ensure_ascii=False), encoding="utf-8")
    return rp


NOW = jst(2026, 12, 5, 9, 0)


def test_upload_main_then_two_shorts_links_main_video(cfg):
    rp = make_run(cfg)
    client = FakeYouTubeClient()
    summary = run_upload_stage(cfg, rp, client=client, now=NOW)

    inserts = client.inserts()
    assert [b["snippet"]["title"].endswith("#Shorts") for b in inserts] == [False, True, True]
    main_body, s1, s2 = inserts
    assert main_body["status"] == {
        "selfDeclaredMadeForKids": False,
        "containsSyntheticMedia": False,
        "embeddable": True,
        "license": "youtube",
        "privacyStatus": "private",
        "publishAt": "2026-12-05T18:00:00+09:00",
    }
    assert "<" not in main_body["snippet"]["title"]
    assert s1["status"]["publishAt"] == "2026-12-05T19:00:00+09:00"
    assert s2["status"]["publishAt"] == "2026-12-06T12:00:00+09:00"
    main_id = summary["main_video_id"]
    assert main_id == "VID00000001"
    for body in (s1, s2):
        assert f"https://www.youtube.com/watch?v={main_id}" in body["snippet"]["description"]
        assert MAIN_URL_PLACEHOLDER not in body["snippet"]["description"]
    assert ("thumbnail", main_id) in client.calls
    thumb_ids = [c[1] for c in client.calls if c[0] == "thumbnail"]
    assert len(thumb_ids) == 3  # main + both Shorts get their own thumbnail
    assert thumb_ids[0] == main_id

    ledger = load_ledger(rp.root, rp.run_id)
    assert ledger["main_video_id"] == main_id
    e = ledger["entries"]
    assert e["main"]["status"] == "uploaded" and e["main"]["publish_at"] == "2026-12-05T18:00:00+09:00"
    for kind, at in [("short_01", "2026-12-05T19:00:00+09:00"), ("short_02", "2026-12-06T12:00:00+09:00")]:
        assert e[kind]["main_video_id"] == main_id
        assert e[kind]["publish_at"] == at
        assert e[kind]["related_video_status"] == "description_linked"
        assert "related-video field" in e[kind]["related_video_reason"]
    assert validate_json(ledger, REPO / "schemas/publish_ledger.schema.json") == []

    # write-back: metadata knows ids/URLs and still validates
    s1_meta = json.loads((rp.short_out_dir("short_01") / "youtube_metadata.json").read_text(encoding="utf-8"))
    assert s1_meta["main_video_id"] == main_id and s1_meta["youtube_video_id"] == "VID00000002"
    assert validate_json(s1_meta, REPO / "schemas/short_metadata.schema.json") == []
    post = (rp.short_out_dir("short_01") / "youtube_post.txt").read_text(encoding="utf-8")
    assert f"watch?v={main_id}" in post
    main_meta = json.loads(rp.youtube_metadata_file.read_text(encoding="utf-8"))
    assert main_meta["youtube_video_id"] == main_id
    assert validate_json(main_meta, REPO / "schemas/youtube_metadata.schema.json") == []
    # no secrets in the ledger
    assert "token" not in rp.publish_ledger_file.read_text(encoding="utf-8").lower()


def test_rerun_does_not_upload_twice(cfg):
    rp = make_run(cfg)
    run_upload_stage(cfg, rp, client=FakeYouTubeClient(), now=NOW)
    client2 = FakeYouTubeClient()
    summary = run_upload_stage(cfg, rp, client=client2, now=NOW)
    assert client2.inserts() == []
    assert {i["action"] for i in summary["items"]} == {"skipped_already_uploaded"}
    assert not [c for c in client2.calls if c[0] == "thumbnail"]  # thumbnails already set


def test_shorts_thumbnail_status_is_recorded(cfg):
    rp = make_run(cfg)
    run_upload_stage(cfg, rp, client=FakeYouTubeClient(), now=NOW)
    e = load_ledger(rp.root, rp.run_id)["entries"]
    for kind in ("short_01", "short_02"):
        assert e[kind]["thumbnail_status"] == "set"
        assert e[kind]["thumbnail_file"] == "thumbnail.png"


def test_shorts_uploaded_without_thumbnail_get_it_on_rerun(cfg):
    rp = make_run(cfg)
    cfg.raw["youtube_upload"]["shorts_set_thumbnail"] = False
    first = FakeYouTubeClient()
    run_upload_stage(cfg, rp, client=first, now=NOW)
    assert len([c for c in first.calls if c[0] == "thumbnail"]) == 1  # main only
    cfg.raw["youtube_upload"]["shorts_set_thumbnail"] = True
    second = FakeYouTubeClient()
    summary = run_upload_stage(cfg, rp, client=second, now=NOW)
    assert second.inserts() == []
    ledger = load_ledger(rp.root, rp.run_id)
    short_ids = {ledger["entries"][k]["video_id"] for k in ("short_01", "short_02")}
    assert {c[1] for c in second.calls if c[0] == "thumbnail"} == short_ids
    assert {i.get("thumbnail") for i in summary["items"] if i["kind"] != "main"} == {"set"}
    assert ledger["entries"]["short_01"]["thumbnail_status"] == "set"


def test_failed_short_thumbnail_does_not_fail_upload(cfg):
    rp = make_run(cfg, shorts=1)

    class ThumbFails(FakeYouTubeClient):
        def set_thumbnail(self, video_id, image_path):
            if video_id != "VID00000001":
                raise YouTubeUploadError("HTTP 403 forbidden")
            return super().set_thumbnail(video_id, image_path)

    summary = run_upload_stage(cfg, rp, client=ThumbFails(), now=NOW)
    short = [i for i in summary["items"] if i["kind"] == "short_01"][0]
    assert short["action"] == "uploaded" and short["thumbnail"].startswith("failed")
    assert load_ledger(rp.root, rp.run_id)["entries"]["short_01"]["thumbnail_status"] == "failed"


def test_api_related_field_is_used_when_api_exposes_one(cfg):
    rp = make_run(cfg)
    client = FakeYouTubeClient(related_field=("snippet", "relatedVideoId"))
    run_upload_stage(cfg, rp, client=client, now=NOW)
    _main, s1, s2 = client.inserts()
    assert s1["snippet"]["relatedVideoId"] == "VID00000001" == s2["snippet"]["relatedVideoId"]
    ledger = load_ledger(rp.root, rp.run_id)
    assert ledger["entries"]["short_02"]["related_video_status"] == "api_linked"


def test_existing_run_shorts_link_to_main_from_ledger(cfg):
    rp = make_run(cfg, shorts=0)
    run_upload_stage(cfg, rp, client=FakeYouTubeClient(), now=NOW)  # main only
    make_run(cfg, shorts=2)  # Shorts rendered later
    client = FakeYouTubeClient()
    run_upload_stage(cfg, rp, client=client, now=NOW)
    inserts = client.inserts()
    assert len(inserts) == 2  # main skipped
    assert all("watch?v=VID00000001" in b["snippet"]["description"] for b in inserts)
    # Shorts follow the existing main publish day
    assert [b["status"]["publishAt"] for b in inserts] == ["2026-12-05T19:00:00+09:00", "2026-12-06T12:00:00+09:00"]


def test_shorts_only_with_explicit_main_video_id(cfg):
    rp = make_run(cfg)
    client = FakeYouTubeClient()
    summary = run_upload_stage(cfg, rp, client=client, now=NOW, include_main=False, main_video_id="MANUAL1234")
    assert len(client.inserts()) == 2
    assert all("watch?v=MANUAL1234" in b["snippet"]["description"] for b in client.inserts())
    assert summary["main_video_id"] == "MANUAL1234"


def test_shorts_uploaded_before_main_are_relinked(cfg):
    rp = make_run(cfg)
    client = FakeYouTubeClient()
    run_upload_stage(cfg, rp, client=client, now=NOW, include_main=False)  # no main id known
    ledger = load_ledger(rp.root, rp.run_id)
    assert ledger["entries"]["short_01"]["related_video_status"] == "pending_main_video"
    run_upload_stage(cfg, rp, client=client, now=NOW)  # now the main video goes up
    updates = [b for name, b in client.calls if name == "update"]
    assert len(updates) == 2
    main_id = load_ledger(rp.root, rp.run_id)["main_video_id"]
    assert all(f"watch?v={main_id}" in u["snippet"]["description"] for u in updates)
    ledger = load_ledger(rp.root, rp.run_id)
    assert ledger["entries"]["short_02"]["related_video_status"] == "description_linked"


def test_failed_short_is_recorded_and_retried(cfg):
    rp = make_run(cfg)
    with pytest.raises(YouTubeUploadError) as err:
        run_upload_stage(cfg, rp, client=FakeYouTubeClient(fail_kinds={"ショート2"}), now=NOW)
    assert "ya29" not in str(err.value)
    ledger = load_ledger(rp.root, rp.run_id)
    assert ledger["entries"]["short_02"]["status"] == "failed"
    assert "ya29" not in json.dumps(ledger)
    client = FakeYouTubeClient()
    run_upload_stage(cfg, rp, client=client, now=NOW)
    assert len(client.inserts()) == 1
    assert "watch?v=VID00000001" in client.inserts()[0]["snippet"]["description"]


def test_interrupted_upload_is_not_blindly_repeated(cfg):
    rp = make_run(cfg, shorts=0)
    rp.publish_ledger_file.write_text(
        json.dumps({"version": 1, "run_id": rp.run_id, "entries": {"main": {"kind": "main", "status": "uploading"}}}),
        encoding="utf-8",
    )
    client = FakeYouTubeClient()
    summary = run_upload_stage(cfg, rp, client=client, now=NOW)
    assert client.inserts() == []
    assert summary["items"][0]["action"] == "skipped_possible_duplicate"
    run_upload_stage(cfg, rp, client=client, now=NOW, force=True)
    assert len(client.inserts()) == 1


def test_dry_run_needs_no_client_and_writes_nothing(cfg):
    rp = make_run(cfg)

    def boom(*_a, **_k):
        raise AssertionError("client must not be created in dry-run")

    summary = run_upload_stage(cfg, rp, dry_run=True, client_factory=boom, now=NOW)
    assert not rp.publish_ledger_file.exists()
    assert [i["action"] for i in summary["items"]] == ["would_upload"] * 3
    assert summary["items"][1]["related_video_status"] == "will_link_after_main_upload"


def test_second_run_is_scheduled_on_next_free_day(cfg):
    rp1 = make_run(cfg, "20261201_first", shorts=0)
    run_upload_stage(cfg, rp1, client=FakeYouTubeClient(), now=NOW)
    rp2 = make_run(cfg, "20261201_second", shorts=2)
    client = FakeYouTubeClient()
    run_upload_stage(cfg, rp2, client=client, now=NOW)
    assert [b["status"]["publishAt"] for b in client.inserts()] == [
        "2026-12-06T18:00:00+09:00",
        "2026-12-06T19:00:00+09:00",
        "2026-12-07T12:00:00+09:00",
    ]
    assert scheduled_main_times(cfg.runs_dir) == ["2026-12-05T18:00:00+09:00", "2026-12-06T18:00:00+09:00"]


def test_no_schedule_uses_privacy(cfg):
    rp = make_run(cfg, shorts=0)
    client = FakeYouTubeClient()
    run_upload_stage(cfg, rp, client=client, now=NOW, no_schedule=True, privacy="unlisted")
    status = client.inserts()[0]["status"]
    assert status["privacyStatus"] == "unlisted" and "publishAt" not in status


def test_large_thumbnail_is_reencoded(tmp_path):
    from PIL import Image
    import os

    big = tmp_path / "thumb.png"
    Image.frombytes("RGB", (1280, 720), os.urandom(1280 * 720 * 3)).save(big)
    assert big.stat().st_size > 2_000_000
    out = upload_stage.prepare_thumbnail(big, 2_000_000, tmp_path / "work")
    assert out.suffix == ".jpg" and out.stat().st_size <= 2_000_000


def test_build_body_uses_api_field_part(cfg):
    settings = upload_settings(cfg)
    item = {"kind": "short_01", "meta": _short_meta("r", "short_01", "x")}
    body = build_video_body(item, settings, {}, publish_at=None, privacy="public", main_video_id="M1", related_field=("status", "linkedVideoId"))
    assert body["status"]["linkedVideoId"] == "M1"
    assert body["status"]["privacyStatus"] == "public"


# ------------------------------------------------------------------------------------------
# CLI wiring & config / secrets hygiene
# ------------------------------------------------------------------------------------------


def test_cli_upload_flags_parse():
    args = pipeline.build_parser().parse_args(
        ["upload", "--run-id", "x", "--publish-at", "2026-12-24", "--no-shorts", "--dry-run", "--force-upload"]
    )
    assert args.stage == "upload" and args.publish_at == "2026-12-24" and args.with_shorts is False
    assert pipeline.build_parser().parse_args(["all", "--auto-upload"]).auto_upload is True
    assert pipeline.build_parser().parse_args(["all", "--no-upload"]).auto_upload is False
    assert pipeline.build_parser().parse_args(["all"]).auto_upload is None


def test_cli_upload_dry_run_end_to_end(cfg, monkeypatch, capsys):
    rp = make_run(cfg)
    monkeypatch.setattr(pipeline, "load_config", lambda *_a, **_k: cfg)
    assert pipeline.main(["upload", "--run-id", rp.run_id, "--dry-run", "--publish-at", "2030-01-02"]) == 0
    out = capsys.readouterr().out
    assert '"main_publish_at": "2030-01-02T18:00:00+09:00"' in out
    assert "2030-01-02T19:00:00+09:00" in out and "2030-01-03T12:00:00+09:00" in out


def test_auto_upload_hook_respects_flags_and_config(cfg, monkeypatch):
    rp = make_run(cfg)
    calls: list[dict] = []
    monkeypatch.setattr(pipeline, "run_upload_stage", lambda *a, **k: calls.append(k) or {"items": []})
    args = pipeline.build_parser().parse_args(["all"])
    assert pipeline._maybe_auto_upload(cfg, rp, args, include_shorts=True, config_default=False) == 0 and calls == []
    assert pipeline._maybe_auto_upload(cfg, rp, args, include_shorts=True, config_default=True) == 0 and len(calls) == 1
    args = pipeline.build_parser().parse_args(["all", "--no-upload"])
    pipeline._maybe_auto_upload(cfg, rp, args, include_shorts=True, config_default=True)
    assert len(calls) == 1
    args = pipeline.build_parser().parse_args(["all", "--upload"])
    pipeline._maybe_auto_upload(cfg, rp, args, include_shorts=False, config_default=False)
    assert len(calls) == 2 and calls[-1]["include_shorts"] is False


def test_auto_upload_failure_returns_nonzero_and_hides_secrets(cfg, monkeypatch, capsys):
    rp = make_run(cfg)

    def fail(*_a, **_k):
        raise YouTubeUploadError("quotaExceeded Bearer ya29.LEAK")

    monkeypatch.setattr(pipeline, "run_upload_stage", fail)
    args = pipeline.build_parser().parse_args(["all", "--upload"])
    assert pipeline._maybe_auto_upload(cfg, rp, args, include_shorts=True, config_default=False) == 1
    err = capsys.readouterr().err
    assert "ya29.LEAK" not in err and "pipeline.py upload --run-id" in err


def test_fetch_render_then_auto_upload(cfg, monkeypatch):
    rp = make_run(cfg)
    monkeypatch.setattr(pipeline, "load_config", lambda *_a, **_k: cfg)
    monkeypatch.setattr(pipeline, "fetch_remote_render", lambda *a, **k: {"downloaded": True})
    seen: list[dict] = []
    monkeypatch.setattr(pipeline, "run_upload_stage", lambda *a, **k: seen.append(k) or {"items": []})
    assert pipeline.main(["fetch-render", "--run-id", rp.run_id, "--upload", "--llm-backend", "agy"]) == 0
    assert len(seen) == 1
    assert pipeline.main(["fetch-render", "--run-id", rp.run_id, "--llm-backend", "agy"]) == 0
    assert len(seen) == 1  # not enabled without --upload


def test_config_defaults_are_safe():
    c = load_config(load_env=False)
    s = upload_settings(c)
    assert s["enabled"] is False
    assert s["set_thumbnail"] is True and s["shorts_set_thumbnail"] is True
    sched = schedule_settings(s["schedule"])
    assert sched["main_time"] == "18:00"
    assert sched["shorts_slots"] == [{"day_offset": 0, "time": "19:00"}, {"day_offset": 1, "time": "12:00"}]
    assert s["auth"]["token_file"].startswith("secrets/")


def test_oauth_files_are_gitignored():
    paths = ["secrets/youtube_token.json", "secrets/youtube_client_secret.json", "client_secret_123.json", "runs/x/publish_ledger.json"]
    proc = subprocess.run(["git", "check-ignore", *paths], cwd=REPO, capture_output=True, text=True)
    assert sorted(proc.stdout.split()) == sorted(paths)


def test_real_client_probes_discovery_document_offline():
    pytest.importorskip("googleapiclient")
    from google.auth.credentials import AnonymousCredentials

    from src.youtube_client import GoogleYouTubeClient

    client = GoogleYouTubeClient(AnonymousCredentials())  # bundled static discovery doc, no network
    candidates = upload_settings(load_config(load_env=False))["related_video"]["api_field_candidates"]
    # The Data API v3 has no Shorts related-video field -> description fallback is used.
    assert client.related_video_field(candidates) is None
    # ... but the probe does find real fields, so a future field would be picked up automatically.
    assert client.related_video_field(["containsSyntheticMedia"]) == ("status", "containsSyntheticMedia")


# ------------------------------------------------------------------------------------------
# Default: long-form main video uploaded immediately as unlisted (限定公開)
# ------------------------------------------------------------------------------------------


def test_shipped_default_is_unlisted_main_and_shorts_follow():
    s = upload_settings(load_config(load_env=False))
    assert s["main_mode"] == "unlisted" and s["main_privacy_status"] == "unlisted"
    assert s["shorts_mode"] == "follow_main"
    modes = resolve_upload_modes(s)
    assert (modes.main_scheduled, modes.shorts_scheduled) == (False, False)
    assert (modes.main_privacy, modes.shorts_privacy) == ("unlisted", "unlisted")


def test_mode_resolution_precedence():
    s = upload_settings(load_config(load_env=False))
    assert resolve_upload_modes(s, publish_at="2026-12-24").main_scheduled is True
    assert resolve_upload_modes(s, publish_date="2026-12-24").shorts_scheduled is True
    assert resolve_upload_modes(s, schedule=True).main_scheduled is True
    sched = {**s, "main_mode": "schedule"}
    assert resolve_upload_modes(sched).main_scheduled is True
    assert resolve_upload_modes(sched, schedule=False).main_scheduled is False
    nos = resolve_upload_modes(sched, no_schedule=True, privacy="public")
    assert (nos.main_scheduled, nos.shorts_scheduled, nos.main_privacy) == (False, False, "public")
    # Shorts can be scheduled while the main video stays unlisted.
    mixed = resolve_upload_modes({**s, "shorts_mode": "schedule"})
    assert (mixed.main_scheduled, mixed.shorts_scheduled) == (False, True)
    # follow_main keeps following a main video uploaded earlier (ledger), unless overridden.
    assert resolve_upload_modes(s, main_already_scheduled=True).shorts_scheduled is True
    assert resolve_upload_modes(sched, main_already_scheduled=False).shorts_scheduled is False
    with pytest.raises(ValueError):
        resolve_upload_modes({**s, "main_mode": "sometimes"})


def test_default_upload_is_unlisted_without_publish_at(default_cfg):
    rp = make_run(default_cfg)
    client = FakeYouTubeClient()
    summary = run_upload_stage(default_cfg, rp, client=client, now=NOW)
    main, s1, s2 = client.inserts()
    for body in (main, s1, s2):
        assert body["status"]["privacyStatus"] == "unlisted"
        assert "publishAt" not in body["status"]
    # Shorts still link to the main video via the description, and the ledger records it all.
    vid = summary["main_video_id"]
    assert vid and f"https://www.youtube.com/watch?v={vid}" in s1["snippet"]["description"]
    ledger = load_ledger(rp.root, rp.run_id)
    assert ledger["entries"]["main"]["privacy_status"] == "unlisted"
    assert ledger["entries"]["main"]["publish_at"] == ""
    assert ledger["entries"]["short_01"]["main_video_id"] == vid
    meta = json.loads(rp.youtube_metadata_file.read_text(encoding="utf-8"))
    assert meta["privacy_status"] == "unlisted" and meta["youtube_video_id"] == vid
    assert summary["schedule"]["modes"]["main"] == "unlisted"
    # An unlisted main video never blocks another run's schedule date.
    assert scheduled_main_times(default_cfg.runs_dir) == []


def test_unlisted_main_with_scheduled_shorts_does_not_need_publish_at(default_cfg):
    default_cfg.raw["youtube_upload"]["shorts_mode"] = "schedule"
    rp = make_run(default_cfg)
    client = FakeYouTubeClient()
    run_upload_stage(default_cfg, rp, client=client, now=NOW)
    main, s1, s2 = client.inserts()
    assert main["status"] == {**main["status"], "privacyStatus": "unlisted"} and "publishAt" not in main["status"]
    # Anchored on "now" (09:00): same day 19:00 and next day 12:00, private until publishAt.
    assert [b["status"]["publishAt"] for b in (s1, s2)] == ["2026-12-05T19:00:00+09:00", "2026-12-06T12:00:00+09:00"]
    assert all(b["status"]["privacyStatus"] == "private" for b in (s1, s2))


def test_shorts_added_later_to_an_unlisted_main_anchor_on_its_upload_time(default_cfg):
    default_cfg.raw["youtube_upload"]["shorts_mode"] = "schedule"
    rp = make_run(default_cfg)
    run_upload_stage(default_cfg, rp, client=FakeYouTubeClient(), now=NOW, include_shorts=False)
    entry = load_ledger(rp.root, rp.run_id)["entries"]["main"]
    assert entry["publish_at"] == "" and entry["uploaded_at"]
    client = FakeYouTubeClient()
    later = jst(2026, 12, 9, 8, 0)
    summary = run_upload_stage(default_cfg, rp, client=client, now=later)
    times = [b["status"]["publishAt"] for b in client.inserts()]
    assert len(times) == 2 and all(t >= "2026-12-09T09:00:00+09:00" for t in times)
    assert times[0] < times[1]
    assert summary["items"][0]["action"] == "skipped_already_uploaded"


def test_cli_schedule_flag_switches_to_publish_at(default_cfg, monkeypatch, capsys):
    rp = make_run(default_cfg)
    monkeypatch.setattr(pipeline, "load_config", lambda *_a, **_k: default_cfg)
    assert pipeline.main(["upload", "--run-id", rp.run_id, "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert '"main_publish_at": null' in out and '"privacy_status": "unlisted"' in out
    assert pipeline.main(["upload", "--run-id", rp.run_id, "--dry-run", "--schedule"]) == 0
    out = capsys.readouterr().out
    assert '"privacy_status": "private"' in out and "T18:00:00+09:00" in out
    args = pipeline.build_parser().parse_args(["upload", "--run-id", "x", "--unlisted"])
    assert args.schedule is False


# ------------------------------------------------------------------------------------------
# Playlist auto-assignment
# ------------------------------------------------------------------------------------------


def _write_plan(rp: RunPaths, *, format_type: str = "", hook_angle: str = "", title: str = "テスト") -> None:
    rp.plan_file.write_text(
        json.dumps({"format_type": format_type, "hook_angle": hook_angle, "title": title}, ensure_ascii=False),
        encoding="utf-8",
    )


def test_resolve_target_playlist_by_format_genre_and_fallback(cfg):
    pl_cfg = upload_settings(cfg)["playlists"]
    rp = make_run(cfg)

    # Shorts always map to `shorts`
    short_item = {"kind": "short_01", "meta": _short_meta(rp.run_id, "short_01", "テスト")}
    pid, key, _ = resolve_target_playlist(rp, short_item, pl_cfg)
    assert pid == pl_cfg["mapping"]["shorts"] and key == "shorts"

    # Main: format_type mapping
    main_item = {"kind": "main", "meta": {"title": "高松と松山の比較", "description": "", "tags": []}}
    _write_plan(rp, format_type="versus_compare")
    pid, key, _ = resolve_target_playlist(rp, main_item, pl_cfg)
    assert pid == pl_cfg["mapping"]["versus_compare"] and key == "versus_compare"

    _write_plan(rp, format_type="multi_city_list")
    pid, key, _ = resolve_target_playlist(rp, main_item, pl_cfg)
    assert pid == pl_cfg["mapping"]["multi_city_list"] and key == "multi_city_list"

    _write_plan(rp, format_type="boundary_mystery")
    pid, key, _ = resolve_target_playlist(rp, main_item, pl_cfg)
    assert pid == pl_cfg["mapping"]["boundary_mystery"] and key == "boundary_mystery"

    # single_deep_dive + infrastructure_fork hook_angle -> infrastructure
    _write_plan(rp, format_type="single_deep_dive", hook_angle="infrastructure_fork")
    pid, key, _ = resolve_target_playlist(rp, main_item, pl_cfg)
    assert pid == pl_cfg["mapping"]["infrastructure"] and key == "infrastructure"

    # Fallback heuristic when 01_plan.json is absent
    rp.plan_file.unlink()
    pid, key, _ = resolve_target_playlist(
        rp, {"kind": "main", "meta": {"title": "日本の飛び地と県境ミステリー", "description": "", "tags": []}}, pl_cfg
    )
    assert pid == pl_cfg["mapping"]["boundary_mystery"] and key == "boundary_mystery"

    pid, key, _ = resolve_target_playlist(
        rp, {"kind": "main", "meta": {"title": "消えた湖5選の謎", "description": "", "tags": []}}, pl_cfg
    )
    assert pid == pl_cfg["mapping"]["multi_city_list"] and key == "multi_city_list"

    # Disabled -> empty
    pid, _key, reason = resolve_target_playlist(rp, main_item, {**pl_cfg, "enabled": False})
    assert pid == "" and reason == "disabled"


def test_upload_adds_main_and_shorts_to_playlists_and_avoids_duplicates(cfg):
    rp = make_run(cfg)
    _write_plan(rp, format_type="versus_compare")
    pl_map = upload_settings(cfg)["playlists"]["mapping"]

    client = FakeYouTubeClient()
    summary = run_upload_stage(cfg, rp, client=client, now=NOW)

    assert client.playlist_inserts() == [
        (pl_map["versus_compare"], "VID00000001"),
        (pl_map["shorts"], "VID00000002"),
        (pl_map["shorts"], "VID00000003"),
    ]
    # list_playlist_items is cached per playlist within a run (1 call for main, 1 shared call for both Shorts)
    list_calls = [pid for name, pid in client.calls if name == "list_playlist_items"]
    assert list_calls == [pl_map["versus_compare"], pl_map["shorts"]]

    ledger = load_ledger(rp.root, rp.run_id)
    assert ledger["entries"]["main"]["playlist_status"] == "added"
    assert ledger["entries"]["main"]["playlist_ids"] == [pl_map["versus_compare"]]
    assert ledger["entries"]["main"]["playlist_key"] == "versus_compare"
    assert ledger["entries"]["short_01"]["playlist_status"] == "added"
    assert ledger["entries"]["short_01"]["playlist_ids"] == [pl_map["shorts"]]
    assert validate_json(ledger, REPO / "schemas/publish_ledger.schema.json") == []
    assert summary["items"][0]["playlist"] == f"added:{pl_map['versus_compare']}"

    # Re-run: already recorded in ledger -> no duplicate playlist API calls
    client2 = FakeYouTubeClient()
    run_upload_stage(cfg, rp, client=client2, now=NOW)
    assert client2.calls == []


def test_upload_skips_insert_when_video_already_in_remote_playlist(cfg):
    rp = make_run(cfg, shorts=0)
    _write_plan(rp, format_type="boundary_mystery")
    pl_id = upload_settings(cfg)["playlists"]["mapping"]["boundary_mystery"]

    # Pre-seed remote playlist with the video ID FakeYouTubeClient will assign
    client = FakeYouTubeClient(existing_playlist_items={pl_id: ["VID00000001"]})
    summary = run_upload_stage(cfg, rp, client=client, now=NOW)
    assert client.playlist_inserts() == []
    ledger = load_ledger(rp.root, rp.run_id)
    assert ledger["entries"]["main"]["playlist_status"] == "already_in_playlist"
    assert ledger["entries"]["main"]["playlist_ids"] == [pl_id]
    assert summary["items"][0]["playlist"] == f"already_in_playlist:{pl_id}"


def test_playlist_failure_does_not_fail_upload_and_redacts_secrets(cfg):
    rp = make_run(cfg, shorts=1)
    _write_plan(rp, format_type="versus_compare")
    pl_map = upload_settings(cfg)["playlists"]["mapping"]

    client = FakeYouTubeClient(fail_playlists={pl_map["versus_compare"]})
    summary = run_upload_stage(cfg, rp, client=client, now=NOW)

    # Both videos succeeded even though the main video's playlist insert failed
    assert [i["action"] for i in summary["items"]] == ["uploaded", "uploaded"]
    ledger = load_ledger(rp.root, rp.run_id)
    main_entry = ledger["entries"]["main"]
    assert main_entry["status"] == "uploaded"
    assert main_entry["playlist_status"] == "failed"
    assert "ya29.SECRET" not in main_entry["playlist_error"]
    assert "[REDACTED]" in main_entry["playlist_error"]
    assert ledger["entries"]["short_01"]["playlist_status"] == "added"
    assert validate_json(ledger, REPO / "schemas/publish_ledger.schema.json") == []


def test_playlist_backfill_on_rerun_for_previously_uploaded_videos(cfg):
    rp = make_run(cfg, shorts=1)
    _write_plan(rp, format_type="multi_city_list")
    pl_map = upload_settings(cfg)["playlists"]["mapping"]

    cfg.raw["youtube_upload"]["playlists"]["enabled"] = False
    first = FakeYouTubeClient()
    run_upload_stage(cfg, rp, client=first, now=NOW)
    assert first.playlist_inserts() == []

    cfg.raw["youtube_upload"]["playlists"]["enabled"] = True
    second = FakeYouTubeClient()
    run_upload_stage(cfg, rp, client=second, now=NOW)
    assert second.inserts() == []  # videos NOT re-uploaded
    assert second.playlist_inserts() == [
        (pl_map["multi_city_list"], "VID00000001"),
        (pl_map["shorts"], "VID00000002"),
    ]
    ledger = load_ledger(rp.root, rp.run_id)
    assert ledger["entries"]["main"]["playlist_status"] == "added"
    assert ledger["entries"]["short_01"]["playlist_status"] == "added"


def test_dry_run_previews_resolved_playlist(cfg):
    rp = make_run(cfg, shorts=1)
    _write_plan(rp, format_type="versus_compare")
    pl_map = upload_settings(cfg)["playlists"]["mapping"]

    summary = run_upload_stage(cfg, rp, dry_run=True, now=NOW)
    assert summary["items"][0]["playlist_id"] == pl_map["versus_compare"]
    assert summary["items"][0]["playlist_key"] == "versus_compare"
    assert summary["items"][1]["playlist_id"] == pl_map["shorts"]
    assert summary["items"][1]["playlist_key"] == "shorts"
