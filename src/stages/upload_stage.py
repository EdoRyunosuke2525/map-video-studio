"""YouTube upload stage: the main video and its Shorts, unlisted by default or scheduled.

Default (``youtube_upload.main_mode: unlisted``): the long-form main video is uploaded right away
as **unlisted** (限定公開) so it can be reviewed before it goes public; Shorts follow it
(``shorts_mode: follow_main``). ``main_mode: schedule`` or ``--schedule`` / ``--publish-at`` /
``--publish-date`` / ``--publish-time`` switch to ``private`` + ``publishAt`` scheduling.

Order is always **main → short_01 → short_02**: the main video's ``videoId`` is fixed first and
then attached to every Short (API related-video field when the API exposes one, otherwise the
Short's description gets the main video URL). Everything is recorded in
``runs/<run_id>/publish_ledger.json`` so re-runs never upload twice and Shorts uploaded before
the main video can be re-linked later (``videos.update``).

Entry points: ``pipeline.py upload --run-id <id>`` (existing runs) and the auto-upload hook at
the end of ``pipeline.py all`` / ``fetch-render`` / ``remote-render`` (``--upload`` or
``youtube_upload.enabled: true``).
"""

from __future__ import annotations

import copy
import io
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from src.config import PipelineConfig
from src.file_lock import atomic_write_text, file_lock
from src.public_text import strip_editorial_notes, strip_editorial_notes_multiline
from src.run_manager import RunPaths
from src.schema_validator import validate_json
from src.youtube_client import (
    SHORTS_URL,
    WATCH_URL,
    YouTubeClient,
    YouTubeUploadError,
    redact,
)
from src.youtube_ledger import (
    LINK_API,
    LINK_DESCRIPTION,
    LINK_FAILED,
    LINK_NOT_APPLICABLE,
    LINK_PENDING,
    PLAYLIST_ADDED,
    PLAYLIST_ALREADY_PRESENT,
    PLAYLIST_FAILED,
    PLAYLIST_SKIPPED,
    STATUS_FAILED,
    STATUS_PLANNED,
    STATUS_UPLOADED,
    STATUS_UPLOADING,
    file_fingerprint,
    get_entry,
    is_uploaded,
    load_ledger,
    save_ledger,
    scheduled_main_times,
    update_entry,
)
from src.youtube_schedule import (
    JST,
    build_schedule,
    resolve_upload_modes,
    schedule_settings,
    to_rfc3339,
)

MAIN_URL_PLACEHOLDER = "本編のURLは公開後にここへ追記してください"
MAIN_KIND = "main"
TITLE_MAX = 100
DESCRIPTION_MAX_BYTES = 4900  # API limit is 5000 bytes; keep headroom
TAGS_MAX_CHARS = 450  # API limit is 500 (tags with spaces count their quotes)

DEFAULT_UPLOAD_SETTINGS: dict[str, Any] = {
    "enabled": False,
    "include_shorts": True,
    "main_mode": "unlisted",
    "shorts_mode": "follow_main",
    "main_privacy_status": "unlisted",
    "privacy_status": "unlisted",
    "notify_subscribers": True,
    "self_declared_made_for_kids": False,
    "contains_synthetic_media": False,
    "set_thumbnail": True,
    "shorts_set_thumbnail": True,
    "thumbnail_max_bytes": 2_000_000,
    "backfill_thumbnails": True,
    "chunk_size_mb": 16,
    "max_retries": 8,
    "lock_timeout_sec": 21600,
    "schedule": {},
    "related_video": {
        "api_field_candidates": ["relatedVideoId", "relatedVideo", "shortsRelatedVideoId", "linkedVideoId"],
        "description_link": True,
        "relink_existing_shorts": True,
    },
    "playlists": {
        "enabled": False,
        "check_existing": True,
        "backfill_existing": True,
        "mapping": {},
    },
    "auth": {},
}


def upload_settings(cfg: PipelineConfig) -> dict[str, Any]:
    raw = cfg.raw.get("youtube_upload") if isinstance(cfg.raw, dict) else None
    merged = copy.deepcopy(DEFAULT_UPLOAD_SETTINGS)
    for key, value in (raw or {}).items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            sub = {**merged[key], **value}
            if key == "playlists" and isinstance(value.get("mapping"), dict):
                sub["mapping"] = {str(k): str(v or "") for k, v in value["mapping"].items()}
            merged[key] = sub
        elif value is not None:
            merged[key] = value
    return merged


# ---------------------------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------------------------


def _clean_text(text: str) -> str:
    # YouTube rejects '<' and '>' in titles/descriptions.
    return str(text or "").replace("<", "＜").replace(">", "＞")


def clip_title(title: str) -> str:
    t = strip_editorial_notes(" ".join(_clean_text(title).split()))
    return t[:TITLE_MAX]


def clip_description(text: str, max_bytes: int = DESCRIPTION_MAX_BYTES) -> str:
    text = strip_editorial_notes_multiline(_clean_text(text)).strip()
    if len(text.encode("utf-8")) <= max_bytes:
        return text
    out: list[str] = []
    used = 0
    for line in text.splitlines():
        size = len((line + "\n").encode("utf-8"))
        if used + size > max_bytes:
            break
        out.append(line)
        used += size
    return "\n".join(out).rstrip()


def clip_tags(tags: list[str], max_chars: int = TAGS_MAX_CHARS) -> list[str]:
    out: list[str] = []
    used = 0
    seen: set[str] = set()
    for raw in tags or []:
        tag = _clean_text(str(raw)).lstrip("#").strip().replace(",", " ")
        if not tag or tag.lower() in seen:
            continue
        cost = len(tag) + (2 if " " in tag else 0) + (1 if out else 0)
        if used + cost > max_chars:
            break
        out.append(tag)
        seen.add(tag.lower())
        used += cost
    return out


def watch_url(video_id: str) -> str:
    return WATCH_URL.format(video_id=video_id)


def inject_main_url(description: str, main_video_id: str) -> str:
    """Put the main video URL into a Short's description (replaces the placeholder line)."""
    url = watch_url(main_video_id)
    if url in description:
        return description
    lines = description.splitlines()
    for i, line in enumerate(lines):
        if MAIN_URL_PLACEHOLDER in line:
            lines[i] = f"　{url}"
            return "\n".join(lines)
    for i, line in enumerate(lines):
        if line.startswith("▶ 本編"):
            lines.insert(i + 1, f"　{url}")
            return "\n".join(lines)
    return f"▶ 本編（フル解説）: {url}\n\n{description}"


# ---------------------------------------------------------------------------------------------
# Item discovery
# ---------------------------------------------------------------------------------------------


def _load_json(path: Path) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def selected_main_thumbnail(run_paths: RunPaths) -> tuple[Path | None, dict[str, Any]]:
    """The CTR-selected thumbnail (06_thumbnail.json ``recommended_index`` → out/thumbnail_<n>.png).

    Falls back to out/thumbnail.png (older runs / single-variant specs). Returns (path, info).
    """
    info: dict[str, Any] = {}
    spec = _load_json(run_paths.thumbnail_spec_file) or {}
    rec = spec.get("recommended_index")
    if isinstance(rec, int):
        cand = run_paths.out_dir / f"thumbnail_{rec + 1}.png"
        variants = spec.get("variants") or []
        info = {
            "variant": rec + 1,
            "concept": (variants[rec] or {}).get("concept") if rec < len(variants) else None,
            "ctr_score": ((variants[rec] or {}).get("ctr") or {}).get("score") if rec < len(variants) else None,
        }
        if cand.is_file():
            return cand, {**info, "file": cand.name}
    if run_paths.thumbnail_file.is_file():
        return run_paths.thumbnail_file, {**info, "file": run_paths.thumbnail_file.name}
    return None, info


def collect_upload_items(run_paths: RunPaths, *, include_main: bool = True, include_shorts: bool = True) -> list[dict[str, Any]]:
    """main first, then Shorts in short_id order. Each item: kind, video, thumbnail, meta, meta_file."""
    items: list[dict[str, Any]] = []
    if include_main:
        meta = _load_json(run_paths.youtube_metadata_file)
        if run_paths.video_file.is_file() and meta:
            thumb, thumb_info = selected_main_thumbnail(run_paths)
            items.append(
                {
                    "kind": MAIN_KIND,
                    "video": run_paths.video_file,
                    "thumbnail": thumb,
                    "thumbnail_info": thumb_info,
                    "meta": meta,
                    "meta_file": run_paths.youtube_metadata_file,
                }
            )
    if include_shorts and run_paths.shorts_out_dir.is_dir():
        for short_dir in sorted(p for p in run_paths.shorts_out_dir.glob("short_*") if p.is_dir()):
            video = short_dir / "video.mp4"
            meta_file = short_dir / "youtube_metadata.json"
            meta = _load_json(meta_file)
            if video.is_file() and meta:
                thumb = short_dir / "thumbnail.png"
                items.append(
                    {
                        "kind": short_dir.name,
                        "video": video,
                        "thumbnail": thumb if thumb.is_file() else None,
                        "meta": meta,
                        "meta_file": meta_file,
                    }
                )
    return items


# ---------------------------------------------------------------------------------------------
# Request bodies
# ---------------------------------------------------------------------------------------------


def build_video_body(
    item: dict[str, Any],
    settings: dict[str, Any],
    yt_cfg: dict[str, Any],
    *,
    publish_at: datetime | None,
    privacy: str,
    main_video_id: str = "",
    related_field: tuple[str, str] | None = None,
) -> dict[str, Any]:
    meta = item["meta"]
    is_short = item["kind"] != MAIN_KIND
    description = str(meta.get("description") or "")
    if is_short and main_video_id and settings["related_video"].get("description_link", True):
        description = inject_main_url(description, main_video_id)
    tags = list(meta.get("tags") or [])
    if not is_short:
        tags = tags or list(yt_cfg.get("default_tags") or [])
    title = str(meta.get("title") or "")
    if is_short and "#shorts" not in title.lower():
        title = f"{title} #Shorts"
    snippet = {
        "title": clip_title(title),
        "description": clip_description(description),
        "tags": clip_tags(tags),
        "categoryId": str(meta.get("category_id") or yt_cfg.get("category_id") or "27"),
        "defaultLanguage": str(meta.get("default_language") or yt_cfg.get("default_language") or "ja"),
        "defaultAudioLanguage": str(meta.get("default_audio_language") or yt_cfg.get("default_audio_language") or "ja"),
    }
    status: dict[str, Any] = {
        "selfDeclaredMadeForKids": bool(settings.get("self_declared_made_for_kids", False)),
        "containsSyntheticMedia": bool(settings.get("contains_synthetic_media", False)),
        "embeddable": True,
        "license": "youtube",
    }
    if publish_at is not None:
        # The API only honours publishAt on private videos; YouTube flips them public at publishAt.
        status["privacyStatus"] = "private"
        status["publishAt"] = to_rfc3339(publish_at)
    else:
        status["privacyStatus"] = privacy
    body: dict[str, Any] = {"snippet": snippet, "status": status}
    if is_short and main_video_id and related_field:
        part, field = related_field
        body.setdefault(part, {})[field] = main_video_id
    return body


def prepare_thumbnail(path: Path, max_bytes: int, work_dir: Path) -> Path:
    """thumbnails.set accepts ≤2 MB; re-encode large PNGs as high-quality JPEG."""
    if path.stat().st_size <= max_bytes:
        return path
    from PIL import Image

    work_dir.mkdir(parents=True, exist_ok=True)
    out = work_dir / f"{path.stem}_upload.jpg"
    with Image.open(path) as img:
        rgb = img.convert("RGB")
        for quality in (92, 88, 84, 80, 75, 70):
            buf = io.BytesIO()
            rgb.save(buf, format="JPEG", quality=quality, optimize=True)
            if buf.tell() <= max_bytes or quality == 70:
                out.write_bytes(buf.getvalue())
                break
    return out


# ---------------------------------------------------------------------------------------------
# Metadata write-back
# ---------------------------------------------------------------------------------------------


def _write_back_metadata(cfg: PipelineConfig, item: dict[str, Any], fields: dict[str, Any], description: str | None = None) -> None:
    """Record video id / URL / publish time in the item's youtube_metadata.json (schema-checked)."""
    meta = dict(item["meta"])
    meta.update({k: v for k, v in fields.items() if v})
    if description is not None:
        meta["description"] = description
    schema_key = "youtube_metadata" if item["kind"] == MAIN_KIND else "short_metadata"
    schema_path = cfg.resolve_path(cfg.schemas.get(schema_key, f"schemas/{schema_key}.schema.json"))
    errors = validate_json(meta, schema_path) if schema_path.is_file() else []
    if errors:
        print(f"[upload] warning: metadata write-back skipped for {item['kind']}: {errors[:2]}", flush=True)
        return
    atomic_write_text(item["meta_file"], json.dumps(meta, ensure_ascii=False, indent=2))
    item["meta"] = meta
    if item["kind"] != MAIN_KIND:
        try:
            from src.stages.shorts_stage import format_short_post_text

            post = format_short_post_text(meta)
            if meta.get("main_video_url"):
                post = post.replace(
                    "・関連動画: 本編を「関連動画」に設定すると Shorts から本編へ直接誘導できます",
                    f"・関連動画（本編）: {meta['main_video_url']}",
                )
            atomic_write_text(item["meta_file"].parent / "youtube_post.txt", post)
        except Exception as exc:  # noqa: BLE001 - convenience file only
            print(f"[upload] warning: youtube_post.txt not refreshed: {exc}", flush=True)


# ---------------------------------------------------------------------------------------------
# Playlist resolution
# ---------------------------------------------------------------------------------------------

_GENRE_TO_PLAYLIST_KEYS: dict[str, tuple[str, ...]] = {
    "versus": ("versus", "versus_compare"),
    "ranking_list": ("ranking_list", "multi_city_list"),
    "border_mystery": ("border_mystery", "boundary_mystery"),
    "infrastructure_fork": ("infrastructure_fork", "infrastructure", "single_deep_dive"),
    "hidden_terrain": ("hidden_terrain", "infrastructure", "single_deep_dive"),
    "why_paradox": ("why_paradox", "single_deep_dive", "infrastructure"),
    "rise_and_fall": ("rise_and_fall", "versus_compare", "single_deep_dive"),
}

_HOOK_TO_PLAYLIST_KEYS: dict[str, tuple[str, ...]] = {
    "unnatural_border": ("boundary_mystery", "border_mystery"),
    "infrastructure_fork": ("infrastructure", "infrastructure_fork"),
}

_TITLE_HEURISTIC_RULES: list[tuple[tuple[str, ...], re.Pattern[str]]] = [
    (
        ("boundary_mystery", "border_mystery"),
        re.compile(r"県境|市境|都県境|府県境|飛び地|越県|境界ミステリー|境界線"),
    ),
    (
        ("multi_city_list", "ranking_list"),
        re.compile(r"[0-9０-９]+選|ランキング"),
    ),
    (
        ("versus_compare", "versus"),
        re.compile(r"(?i)\bvs\b|ＶＳ|より.+の方が|に抜かれた|を分けた.+差|対比|と.+の決定的な差"),
    ),
    (
        ("infrastructure", "single_deep_dive"),
        re.compile(r"新幹線|鉄道|港湾|ダム|低地|海抜|地下水|標高|三角州|インフラ|水路|洪水|湖底"),
    ),
]


def _pick_mapped(mapping: dict[str, str], keys: tuple[str, ...] | list[str]) -> tuple[str, str]:
    for key in keys:
        pid = str(mapping.get(key) or "").strip()
        if pid:
            return pid, key
    return "", ""


def resolve_target_playlist(
    run_paths: RunPaths,
    item: dict[str, Any],
    playlist_cfg: dict[str, Any] | None,
) -> tuple[str, str, str]:
    """Resolve ``(playlist_id, matched_key, reason)`` for a main video or Short.

    Returns an empty ``playlist_id`` when playlist auto-add is disabled or no configured ID matches.
    """
    cfg = playlist_cfg or {}
    if not cfg.get("enabled"):
        return "", "", "disabled"
    mapping = {str(k).strip(): str(v or "").strip() for k, v in (cfg.get("mapping") or {}).items() if str(k).strip()}
    if not mapping:
        return "", "", "no playlist mapping configured"

    if item["kind"] != MAIN_KIND:
        pid, key = _pick_mapped(mapping, ("shorts",))
        if pid:
            return pid, key, "shorts mapping"
        return "", "shorts", "no playlist id configured for shorts"

    plan = _load_json(run_paths.plan_file) or {}
    run_meta = _load_json(run_paths.meta_file) or {}
    meta = item.get("meta") or {}

    format_type = str(plan.get("format_type") or run_meta.get("format_type") or "").strip()
    hook_angle = str(plan.get("hook_angle") or run_meta.get("hook_angle") or "").strip()
    genre = str(run_meta.get("genre") or plan.get("genre") or "").strip()
    title = str(meta.get("title") or plan.get("title") or "")
    summary = str(plan.get("theme_summary") or meta.get("description") or "")[:300]
    tags = " ".join(str(t) for t in (meta.get("tags") or []))
    combined = f"{title} {summary} {tags}"

    # 1. Primary format_type (except single_deep_dive where genre/hook_angle may be more specific).
    if format_type and format_type != "single_deep_dive":
        pid, key = _pick_mapped(mapping, (format_type,))
        if pid:
            return pid, key, f"format_type={format_type}"

    # 2. Genre / hook_angle lookup (covers infrastructure_fork / border_mystery / etc.).
    if genre:
        pid, key = _pick_mapped(mapping, _GENRE_TO_PLAYLIST_KEYS.get(genre, (genre,)))
        if pid:
            return pid, key, f"genre={genre}"
    if hook_angle and hook_angle in _HOOK_TO_PLAYLIST_KEYS:
        pid, key = _pick_mapped(mapping, _HOOK_TO_PLAYLIST_KEYS[hook_angle])
        if pid:
            return pid, key, f"hook_angle={hook_angle}"

    # 3. single_deep_dive (and fallback to infrastructure if single_deep_dive is unset).
    if format_type == "single_deep_dive":
        pid, key = _pick_mapped(mapping, ("single_deep_dive", "infrastructure"))
        if pid:
            return pid, key, f"format_type={format_type}"

    # 4. Title / metadata fallback heuristics (when plan metadata is absent or unmapped).
    for keys, pattern in _TITLE_HEURISTIC_RULES:
        if pattern.search(combined):
            pid, key = _pick_mapped(mapping, keys)
            if pid:
                return pid, key, f"title/metadata heuristic ({key})"

    # 5. Optional default fallback.
    pid, key = _pick_mapped(mapping, ("default",))
    if pid:
        return pid, key, "default fallback"
    return "", format_type or genre or "unmatched", "no matching playlist id configured"


def _extract_playlist_video_ids(items: list[dict[str, Any]]) -> set[str]:
    ids: set[str] = set()
    for it in items or []:
        if not isinstance(it, dict):
            continue
        vid = (
            (it.get("contentDetails") or {}).get("videoId")
            or ((it.get("snippet") or {}).get("resourceId") or {}).get("videoId")
        )
        if vid:
            ids.add(str(vid))
    return ids


# ---------------------------------------------------------------------------------------------
# Main entry
# ---------------------------------------------------------------------------------------------


def _default_client_factory(cfg: PipelineConfig, settings: dict[str, Any]) -> YouTubeClient:
    from src.youtube_client import GoogleYouTubeClient, load_credentials

    creds = load_credentials(cfg.repo_root, settings, interactive=False)
    return GoogleYouTubeClient(creds, chunk_mb=int(settings["chunk_size_mb"]), max_retries=int(settings["max_retries"]))


def _resolve_main_video_id(ledger: dict[str, Any], run_paths: RunPaths, override: str | None) -> str:
    if override:
        return override.strip()
    main = get_entry(ledger, MAIN_KIND)
    if is_uploaded(main):
        return str(main["video_id"])
    if ledger.get("main_video_id"):
        return str(ledger["main_video_id"])
    meta = _load_json(run_paths.youtube_metadata_file) or {}
    return str(meta.get("youtube_video_id") or "")


def run_upload_stage(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    *,
    publish_at: str | None = None,
    publish_date: str | None = None,
    publish_time: str | None = None,
    include_shorts: bool | None = None,
    include_main: bool = True,
    privacy: str | None = None,
    no_schedule: bool = False,
    schedule: bool | None = None,
    main_video_id: str | None = None,
    force: bool = False,
    dry_run: bool = False,
    client: YouTubeClient | None = None,
    client_factory: Callable[[PipelineConfig, dict[str, Any]], YouTubeClient] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    settings = upload_settings(cfg)
    yt_cfg = cfg.raw.get("youtube", {}) if isinstance(cfg.raw, dict) else {}
    sched_cfg = schedule_settings(settings.get("schedule"))
    want_shorts = bool(settings.get("include_shorts", True)) if include_shorts is None else bool(include_shorts)
    ledger_schema = cfg.resolve_path(cfg.schemas.get("publish_ledger", "schemas/publish_ledger.schema.json"))

    items = collect_upload_items(run_paths, include_main=include_main, include_shorts=want_shorts)
    if not items:
        raise YouTubeUploadError(
            f"Nothing to upload in {run_paths.out_dir} (need out/video.mp4 + out/youtube_metadata.json "
            "and/or out/shorts/short_0N/{video.mp4,youtube_metadata.json})."
        )

    lock_path = cfg.runs_dir / ".youtube_upload.lock"
    lock_ctx = file_lock(lock_path, timeout_sec=float(settings.get("lock_timeout_sec", 21600)))
    with lock_ctx:
        now = (now or datetime.now(JST)).astimezone(JST)
        ledger = load_ledger(run_paths.root, run_paths.run_id)
        main_id = _resolve_main_video_id(ledger, run_paths, main_video_id)
        main_entry = get_entry(ledger, MAIN_KIND)
        short_items = [it for it in items if it["kind"] != MAIN_KIND]
        has_main_item = any(it["kind"] == MAIN_KIND for it in items)

        main_done = is_uploaded(main_entry) and not force
        modes = resolve_upload_modes(
            settings,
            schedule=schedule,
            publish_at=publish_at,
            publish_date=publish_date,
            publish_time=publish_time,
            no_schedule=no_schedule,
            privacy=privacy,
            main_already_scheduled=bool(main_entry.get("publish_at")) if main_done else None,
        )

        existing_main_at = None
        if main_done:
            existing_main_at = main_entry.get("publish_at") or main_entry.get("uploaded_at")
        elif not has_main_item and main_id:
            existing_main_at = (main_entry or {}).get("publish_at") or to_rfc3339(now)

        main_at: datetime | None = None
        shorts_at: list[datetime | None] = [None] * len(short_items)
        if not modes.main_scheduled and not (modes.shorts_scheduled and short_items):
            plan_dict: dict[str, Any] = {
                "main_publish_at": None,
                "shorts_publish_at": [None] * len(short_items),
                "notes": [f"immediate upload: main={modes.main_privacy}, shorts={modes.shorts_privacy} ({modes.reason})"],
            }
        else:
            plan = build_schedule(
                sched_cfg,
                now=now,
                shorts_count=len(short_items),
                publish_at=publish_at,
                date_override=publish_date,
                time_override=publish_time,
                taken_main_times=scheduled_main_times(cfg.runs_dir, exclude_run_id=run_paths.run_id),
                existing_main_publish_at=existing_main_at,
                main_scheduled=modes.main_scheduled,
            )
            plan_dict = plan.as_dict()
            plan_dict["notes"].insert(0, f"mode: {modes.reason}")
            main_at = plan.main_publish_at if modes.main_scheduled else None
            if modes.shorts_scheduled:
                # Shorts already uploaded keep their slot; later Shorts must still follow them.
                shorts_at = list(plan.shorts_publish_at)
            else:
                plan_dict["shorts_publish_at"] = [None] * len(short_items)
        plan_dict["modes"] = modes.as_dict()
        for note in plan_dict["notes"]:
            print(f"[upload] schedule: {note}", flush=True)

        summary: dict[str, Any] = {
            "run_id": run_paths.run_id,
            "dry_run": dry_run,
            "schedule": plan_dict,
            "items": [],
            "ledger": str(run_paths.root / "publish_ledger.json"),
        }

        def want_thumbnail(kind: str) -> bool:
            return bool(settings.get("set_thumbnail", True) if kind == MAIN_KIND else settings.get("shorts_set_thumbnail", True))

        def thumbnail_backfill(item: dict[str, Any], entry: dict[str, Any] | None) -> bool:
            return bool(
                item.get("thumbnail")
                and entry
                and entry.get("video_id")
                and entry.get("thumbnail_status") != "set"
                and want_thumbnail(item["kind"])
                and settings.get("backfill_thumbnails", True)
            )

        playlist_cfg = settings.get("playlists") or {}

        def playlist_backfill(item: dict[str, Any], entry: dict[str, Any] | None) -> bool:
            if not (playlist_cfg.get("enabled") and playlist_cfg.get("backfill_existing", True)):
                return False
            if not (entry and entry.get("video_id")):
                return False
            pid, _pkey, _preason = resolve_target_playlist(run_paths, item, playlist_cfg)
            if not pid:
                return False
            recorded = set(entry.get("playlist_ids") or [])
            if pid in recorded and entry.get("playlist_status") in {PLAYLIST_ADDED, PLAYLIST_ALREADY_PRESENT}:
                return False
            return True

        needs_api = not dry_run and any(
            force
            or not is_uploaded(get_entry(ledger, it["kind"]))
            or thumbnail_backfill(it, get_entry(ledger, it["kind"]))
            or playlist_backfill(it, get_entry(ledger, it["kind"]))
            for it in items
        )
        relink_candidates = [
            it for it in short_items
            if is_uploaded(get_entry(ledger, it["kind"]))
            and get_entry(ledger, it["kind"]).get("related_video_status") in {LINK_PENDING, LINK_FAILED}
        ]
        if not dry_run and relink_candidates and settings["related_video"].get("relink_existing_shorts", True):
            needs_api = True
        if needs_api and client is None:
            client = (client_factory or _default_client_factory)(cfg, settings)

        related_field: tuple[str, str] | None = None
        related_reason = ""
        if client is not None and short_items:
            related_field = client.related_video_field(list(settings["related_video"].get("api_field_candidates") or []))
            if related_field is None:
                rev = getattr(client, "discovery_revision", lambda: "")()
                related_reason = (
                    "YouTube Data API v3"
                    + (f" (discovery rev {rev})" if rev else "")
                    + " exposes no Shorts related-video field; main video URL added to the Short's description. "
                    "Set the related video in YouTube Studio if desired."
                )
        elif short_items:
            related_reason = "dry run: API capability not checked"

        def save() -> None:
            if not dry_run:
                save_ledger(run_paths.root, ledger, ledger_schema)

        def apply_thumbnail(item: dict[str, Any], video_id: str, record: dict[str, Any]) -> None:
            kind = item["kind"]
            assert client is not None
            try:
                thumb = prepare_thumbnail(item["thumbnail"], int(settings["thumbnail_max_bytes"]), run_paths.logs_dir)
                client.set_thumbnail(video_id, thumb)
                tinfo = item.get("thumbnail_info") or {}
                update_entry(
                    ledger,
                    kind,
                    thumbnail_status="set",
                    thumbnail_error="",
                    thumbnail_file=str(tinfo.get("file") or item["thumbnail"].name),
                    **({"thumbnail_ctr_score": float(tinfo["ctr_score"])} if tinfo.get("ctr_score") is not None else {}),
                )
                record["thumbnail"] = "set"
                if tinfo:
                    record["thumbnail_selected"] = tinfo
            except Exception as exc:  # noqa: BLE001
                msg = redact(exc)
                update_entry(ledger, kind, thumbnail_status="failed", thumbnail_error=msg)
                record["thumbnail"] = f"failed: {msg}"
                print(f"[upload] {kind}: thumbnail not set ({msg}); upload itself succeeded", flush=True)

        playlist_items_cache: dict[str, set[str]] = {}

        def apply_playlist(item: dict[str, Any], video_id: str, record: dict[str, Any]) -> None:
            if not playlist_cfg.get("enabled"):
                return
            kind = item["kind"]
            playlist_id, matched_key, reason = resolve_target_playlist(run_paths, item, playlist_cfg)
            entry_now = get_entry(ledger, kind) or {}
            existing_recorded = list(entry_now.get("playlist_ids") or [])
            if not playlist_id:
                update_entry(
                    ledger,
                    kind,
                    playlist_status=PLAYLIST_SKIPPED,
                    playlist_key=matched_key,
                    playlist_error="",
                )
                record["playlist"] = f"skipped ({reason})"
                return
            if playlist_id in existing_recorded and entry_now.get("playlist_status") in {
                PLAYLIST_ADDED,
                PLAYLIST_ALREADY_PRESENT,
            }:
                record["playlist"] = f"already_in_playlist:{playlist_id}"
                return

            assert client is not None
            try:
                if playlist_cfg.get("check_existing", True) and hasattr(client, "list_playlist_items"):
                    if playlist_id not in playlist_items_cache:
                        playlist_items_cache[playlist_id] = _extract_playlist_video_ids(
                            client.list_playlist_items(playlist_id)
                        )
                    if video_id in playlist_items_cache[playlist_id]:
                        updated_ids = existing_recorded + ([playlist_id] if playlist_id not in existing_recorded else [])
                        update_entry(
                            ledger,
                            kind,
                            playlist_status=PLAYLIST_ALREADY_PRESENT,
                            playlist_ids=updated_ids,
                            playlist_key=matched_key,
                            playlist_error="",
                        )
                        record["playlist"] = f"already_in_playlist:{playlist_id}"
                        return

                client.add_video_to_playlist(playlist_id, video_id)
                if playlist_id in playlist_items_cache:
                    playlist_items_cache[playlist_id].add(video_id)
                updated_ids = existing_recorded + ([playlist_id] if playlist_id not in existing_recorded else [])
                update_entry(
                    ledger,
                    kind,
                    playlist_status=PLAYLIST_ADDED,
                    playlist_ids=updated_ids,
                    playlist_key=matched_key,
                    playlist_error="",
                )
                record["playlist"] = f"added:{playlist_id}"
                record["playlist_id"] = playlist_id
                record["playlist_key"] = matched_key
                print(f"[upload] {kind}: added to playlist {playlist_id} ({matched_key}: {reason})", flush=True)
            except Exception as exc:  # noqa: BLE001 - never fail the upload on playlist assignment
                err_reason = str(getattr(exc, "reason", "") or "")
                msg = redact(exc)
                if "alreadyinplaylist" in err_reason.lower() or "videoalreadyinplaylist" in msg.lower():
                    updated_ids = existing_recorded + ([playlist_id] if playlist_id not in existing_recorded else [])
                    update_entry(
                        ledger,
                        kind,
                        playlist_status=PLAYLIST_ALREADY_PRESENT,
                        playlist_ids=updated_ids,
                        playlist_key=matched_key,
                        playlist_error="",
                    )
                    record["playlist"] = f"already_in_playlist:{playlist_id}"
                    return
                update_entry(
                    ledger,
                    kind,
                    playlist_status=PLAYLIST_FAILED,
                    playlist_key=matched_key,
                    playlist_error=msg,
                )
                record["playlist"] = f"failed: {msg}"
                print(f"[upload] {kind}: playlist add failed ({msg}); upload itself succeeded", flush=True)

        short_index = 0
        for item in items:
            kind = item["kind"]
            entry = get_entry(ledger, kind)
            if kind == MAIN_KIND:
                target_at = main_at
            else:
                target_at = shorts_at[short_index] if short_index < len(shorts_at) else None
                short_index += 1
            record: dict[str, Any] = {"kind": kind, "video": item["video"].relative_to(run_paths.root).as_posix()}

            if is_uploaded(entry) and not force:
                record.update({"action": "skipped_already_uploaded", "video_id": entry["video_id"], "publish_at": entry.get("publish_at")})
                changed = False
                if not dry_run and thumbnail_backfill(item, entry):
                    # Uploaded before Shorts thumbnails were enabled (or the set failed): set it now.
                    apply_thumbnail(item, str(entry["video_id"]), record)
                    changed = True
                if not dry_run and playlist_backfill(item, entry):
                    apply_playlist(item, str(entry["video_id"]), record)
                    changed = True
                if changed:
                    save()
                summary["items"].append(record)
                continue
            if entry and entry.get("status") == STATUS_UPLOADING and not force:
                record.update(
                    {
                        "action": "skipped_possible_duplicate",
                        "message": "A previous upload of this item was interrupted; check YouTube Studio, then re-run with --force-upload.",
                    }
                )
                print(f"[upload] {kind}: previous attempt was interrupted — skipping to avoid a duplicate (use --force-upload)", flush=True)
                summary["items"].append(record)
                continue

            link_main_id = main_id if kind != MAIN_KIND else ""
            body = build_video_body(
                item,
                settings,
                yt_cfg,
                publish_at=target_at,
                privacy=modes.main_privacy if kind == MAIN_KIND else modes.shorts_privacy,
                main_video_id=link_main_id,
                related_field=related_field,
            )
            record.update(
                {
                    "title": body["snippet"]["title"],
                    "publish_at": body["status"].get("publishAt"),
                    "privacy_status": body["status"]["privacyStatus"],
                }
            )
            if kind != MAIN_KIND:
                record["main_video_id"] = link_main_id
            if dry_run:
                record["action"] = "would_upload"
                if playlist_cfg.get("enabled"):
                    pid, pkey, preason = resolve_target_playlist(run_paths, item, playlist_cfg)
                    record["playlist_id"] = pid
                    record["playlist_key"] = pkey
                    record["playlist_reason"] = preason
                if kind != MAIN_KIND:
                    if link_main_id == "<main_video_id>":
                        record["related_video_status"] = "will_link_after_main_upload"
                    elif link_main_id:
                        record["related_video_status"] = LINK_API if related_field else LINK_DESCRIPTION
                    else:
                        record["related_video_status"] = LINK_PENDING
                summary["items"].append(record)
                if kind == MAIN_KIND and not main_id:
                    main_id = "<main_video_id>"
                continue

            assert client is not None
            update_entry(
                ledger,
                kind,
                status=STATUS_UPLOADING,
                title=body["snippet"]["title"],
                publish_at=body["status"].get("publishAt") or "",
                privacy_status=body["status"]["privacyStatus"],
                video_path=record["video"],
                file=file_fingerprint(item["video"]),
                attempts=int((entry or {}).get("attempts", 0)) + 1,
                started_at=to_rfc3339(datetime.now(JST)),
            )
            save()
            print(f"[upload] {kind}: uploading '{body['snippet']['title']}' (publishAt={record['publish_at'] or 'none'})", flush=True)
            try:
                response = client.insert_video(item["video"], body, notify_subscribers=bool(settings.get("notify_subscribers", True)))
            except Exception as exc:  # noqa: BLE001
                message = redact(exc)
                update_entry(ledger, kind, status=STATUS_FAILED, last_error=message)
                save()
                record.update({"action": "failed", "error": message})
                summary["items"].append(record)
                raise YouTubeUploadError(f"{kind}: upload failed: {message}") from None

            video_id = str(response["id"])
            url = (SHORTS_URL if kind != MAIN_KIND else WATCH_URL).format(video_id=video_id)
            update_entry(
                ledger,
                kind,
                status=STATUS_UPLOADED,
                video_id=video_id,
                url=url,
                uploaded_at=to_rfc3339(datetime.now(JST)),
                last_error="",
            )
            record.update({"action": "uploaded", "video_id": video_id, "url": url})

            if kind == MAIN_KIND:
                main_id = video_id
                ledger["main_video_id"] = video_id
                update_entry(ledger, kind, related_video_status=LINK_NOT_APPLICABLE)
            else:
                if link_main_id:
                    if related_field:
                        status_value, reason = LINK_API, f"set via API field {related_field[0]}.{related_field[1]}"
                    else:
                        status_value, reason = LINK_DESCRIPTION, related_reason
                else:
                    status_value, reason = LINK_PENDING, "main video id unknown at upload time; re-run upload after the main video is uploaded"
                update_entry(
                    ledger,
                    kind,
                    main_video_id=link_main_id,
                    related_video_status=status_value,
                    related_video_reason=reason,
                )
                record.update({"related_video_status": status_value, "related_video_reason": reason})
            save()

            # Thumbnail (non-fatal)
            if want_thumbnail(kind) and item.get("thumbnail"):
                apply_thumbnail(item, video_id, record)
                save()

            # Playlist assignment (non-fatal)
            if playlist_cfg.get("enabled"):
                apply_playlist(item, video_id, record)
                save()

            fields = {
                "youtube_video_id": video_id,
                "youtube_url": url,
                "publish_at": body["status"].get("publishAt") or "",
                "privacy_status": body["status"]["privacyStatus"],
            }
            desc = None
            if kind != MAIN_KIND and link_main_id:
                fields.update({"main_video_id": link_main_id, "main_video_url": watch_url(link_main_id)})
                desc = body["snippet"]["description"]
            _write_back_metadata(cfg, item, fields, desc)
            print(f"[upload] {kind}: done → {url}", flush=True)
            summary["items"].append(record)

        # Re-link Shorts that were uploaded before the main video id was known.
        if not dry_run and main_id and client is not None and settings["related_video"].get("relink_existing_shorts", True):
            for item in short_items:
                entry = get_entry(ledger, item["kind"])
                if not is_uploaded(entry) or entry.get("related_video_status") not in {LINK_PENDING, LINK_FAILED}:
                    continue
                summary["items"].append(_relink_short(cfg, client, ledger, item, entry, main_id, related_field, related_reason))
                save()

        summary["main_video_id"] = main_id if main_id != "<main_video_id>" else ""
        if not dry_run:
            ledger["main_video_id"] = ledger.get("main_video_id") or summary["main_video_id"]
            save()
    return summary


def _relink_short(
    cfg: PipelineConfig,
    client: YouTubeClient,
    ledger: dict[str, Any],
    item: dict[str, Any],
    entry: dict[str, Any],
    main_id: str,
    related_field: tuple[str, str] | None,
    related_reason: str,
) -> dict[str, Any]:
    kind = item["kind"]
    video_id = str(entry["video_id"])
    record: dict[str, Any] = {"kind": kind, "action": "relink", "video_id": video_id, "main_video_id": main_id}
    try:
        current = client.get_video(video_id, "snippet")
        if not current:
            raise YouTubeUploadError(f"video {video_id} not found")
        snippet = dict(current.get("snippet") or {})
        snippet["description"] = clip_description(inject_main_url(str(snippet.get("description") or ""), main_id))
        keep = {k: snippet[k] for k in ("title", "description", "tags", "categoryId", "defaultLanguage", "defaultAudioLanguage") if k in snippet}
        body: dict[str, Any] = {"id": video_id, "snippet": keep}
        parts = "snippet"
        if related_field:
            part, field = related_field
            body.setdefault(part, {})[field] = main_id
            if part != "snippet":
                parts += f",{part}"
        client.update_video(body, parts)
        status_value = LINK_API if related_field else LINK_DESCRIPTION
        reason = f"re-linked via videos.update ({'API field' if related_field else 'description'})" + (
            "" if related_field else f"; {related_reason}"
        )
        update_entry(ledger, kind, main_video_id=main_id, related_video_status=status_value, related_video_reason=reason)
        _write_back_metadata(
            cfg,
            item,
            {"main_video_id": main_id, "main_video_url": watch_url(main_id)},
            inject_main_url(str(item["meta"].get("description") or ""), main_id),
        )
        record.update({"related_video_status": status_value, "related_video_reason": reason})
    except Exception as exc:  # noqa: BLE001 - never fail the whole upload on a re-link
        msg = redact(exc)
        update_entry(ledger, kind, main_video_id=main_id, related_video_status=LINK_FAILED, related_video_reason=msg)
        record.update({"related_video_status": LINK_FAILED, "related_video_reason": msg})
        print(f"[upload] {kind}: re-link failed ({msg})", flush=True)
    return record


def plan_status_line(summary: dict[str, Any]) -> str:
    parts = []
    for it in summary.get("items", []):
        parts.append(f"{it['kind']}={it.get('action')}@{it.get('publish_at') or '-'}")
    return ", ".join(parts)


__all__ = [
    "MAIN_URL_PLACEHOLDER",
    "STATUS_PLANNED",
    "build_video_body",
    "collect_upload_items",
    "inject_main_url",
    "resolve_target_playlist",
    "run_upload_stage",
    "upload_settings",
]
