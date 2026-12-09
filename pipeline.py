"""CLI entry point for the map-video-studio generation pipeline."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from src.config import load_config
from src.duration_profile import resolve_target_minutes
from src.llm_runner import BaseLLMRunner, create_llm_runner
from src.file_lock import file_lock
from src.remote_render import (
    fetch_remote_render,
    preflight_remote_render,
    prepare_remote_render,
    run_remote_render,
)
from src.run_manager import (
    RunPaths,
    create_run,
    find_theme_conflict,
    list_past_runs,
    open_run,
    save_run_meta,
    slugify_theme,
)
from src.stages.assets_stage import run_assets_stage
from src.stages.plan_stage import run_plan_stage
from src.stages.render_stage import run_render_stage
from src.stages.script_stage import run_script_stage
from src.stages.shorts_stage import run_shorts_stage, shorts_settings
from src.stages.theme_stage import run_theme_stage
from src.stages.thumbnail_stage import generate_thumbnail_spec, run_thumbnail_stage
from src.stages.upload_stage import run_upload_stage, upload_settings
from src.stages.voice_stage import run_voice_stage
from src.youtube_client import YouTubeUploadError, redact
from tts.aivisspeech_setup import setup_aivisspeech

STAGES = [
    "theme",
    "plan",
    "script",
    "voice",
    "assets",
    "thumbnail",
    "shorts",
    "render",
    "remote-render",
    "prepare-remote",
    "fetch-render",
    "setup-aivisspeech",
    "llm-usage",
    "upload",
    "youtube-auth",
    "all",
]
JST = timezone(timedelta(hours=9))


class ThemeDuplicateError(ValueError):
    """The requested / selected theme completely duplicates a past or archived run."""

THEME_SELECTION_MAX_ROUNDS = 3
THEME_CLAIM_LOCK_TIMEOUT_SEC = 120.0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pipeline.py",
        description="Geography & local history documentary video generator (@tochinoriyuu style)",
    )
    parser.add_argument(
        "stage",
        nargs="?",
        default="all",
        choices=STAGES,
        help="Pipeline stage to execute (default: all)",
    )
    parser.add_argument(
        "--theme",
        type=str,
        default=None,
        help="Explicit video theme. If omitted, `agy` selects a non-duplicate theme from past runs.",
    )
    parser.add_argument(
        "--genre",
        "--format",
        dest="genre",
        type=str,
        default=None,
        help=(
            "theme/all: video genre for automatic theme selection (all 5 candidates must fit it). "
            "Slugs: why_paradox (なぜ〜？), ranking_list (〇選), versus (A vs B), border_mystery (境界・飛び地), "
            "rise_and_fall (逆転・衰退), infrastructure_fork (交通・インフラ), hidden_terrain (足元の地形). "
            "Japanese aliases work (e.g. --genre 〇選). Default: auto, balanced against past runs. "
            "See --list-genres."
        ),
    )
    parser.add_argument(
        "--slug",
        type=str,
        default=None,
        help=(
            "Optional ASCII slug for a new run (run_id = <YYYYMMDD>_<slug>), e.g. --slug nagano-vs-matsumoto. "
            "Default: derived from the theme (Japanese place names / keywords → romaji, no LLM call)."
        ),
    )
    parser.add_argument(
        "--allow-duplicate",
        action="store_true",
        help=(
            "theme/plan/all: allow a theme that completely duplicates a past (or archived) run — same title, "
            "or same places + format + story. Default: refuse (use --run-id to regenerate an existing run)."
        ),
    )
    parser.add_argument(
        "--list-genres",
        action="store_true",
        help="Print the video genre catalog (config/pipeline.yaml → theme_genres) and exit.",
    )
    parser.add_argument(
        "--run-id",
        type=str,
        default=None,
        help="Existing run directory ID (or path) under runs/ to resume or re-run a single stage.",
    )
    parser.add_argument(
        "--config",
        type=str,
        default=None,
        help="Optional path to pipeline.yaml configuration file.",
    )
    parser.add_argument(
        "--tts-backend",
        type=str,
        default=None,
        help="Override TTS backend (gemini_tts, edge_tts, aivisspeech, voicevox, sapi, tone_stub).",
    )
    parser.add_argument(
        "--duration-minutes",
        type=float,
        default=None,
        help=(
            "Target video length in minutes (3-20). >=14 min switches to the long-form profile "
            "(more chapters, deeper evidence, mid-video re-hooks, scaled LLM/render timeouts)."
        ),
    )
    parser.add_argument(
        "--length",
        dest="length_preset",
        type=str,
        default=None,
        choices=["short", "standard", "long", "extended"],
        help="Named duration preset from planning.duration_presets (e.g. long=16 min, extended=18 min).",
    )
    parser.add_argument(
        "--llm-backend",
        "--runner",
        dest="llm_backend",
        type=str,
        default=None,
        choices=["agy", "claude"],
        help="LLM CLI for theme/plan/script/thumbnail stages (default: llm.backend in config/pipeline.yaml, normally 'agy').",
    )
    parser.add_argument(
        "--offline",
        action="store_true",
        help="Disable network downloads during assets stage (use local vector/schematic fallbacks).",
    )
    parser.add_argument(
        "--no-fallback-tts",
        action="store_true",
        help="Fail immediately if the primary TTS backend errors instead of using fallback_backend.",
    )
    parser.add_argument(
        "--skip-render",
        action="store_true",
        help="When running 'all', stop after 'assets' stage so rendering can be offloaded to GitHub Actions.",
    )
    parser.add_argument(
        "--remote-render",
        action="store_true",
        help="Offload rendering to GitHub Actions (stage, push, wait, and download output in one command).",
    )
    parser.add_argument(
        "--keep-remote-branch",
        action="store_true",
        help="Keep the temporary render/<run_id> branch after --remote-render / remote-render completes.",
    )
    parser.add_argument(
        "--keep-artifact",
        action="store_true",
        help="Keep the GitHub Actions artifact after fetch-render / --remote-render (default: auto-delete).",
    )
    parser.add_argument(
        "--exclude-user-bgm",
        action="store_true",
        help="Exclude user_local BGM files from render/<run_id> staging (e.g. when using secrets.BGM_DOWNLOAD_URL).",
    )
    parser.add_argument(
        "--crf",
        type=int,
        default=None,
        help="Override video CRF quality for render/prepare-remote.",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=None,
        help="Override Remotion render worker concurrency.",
    )
    parser.add_argument(
        "--managed-browser",
        action="store_true",
        help="Use Remotion's managed Chrome Headless Shell instead of local Chrome/Edge executable.",
    )
    parser.add_argument(
        "--include-assets",
        action="store_true",
        help="Include 04_assets/ files when staging run inputs for prepare-remote.",
    )
    parser.add_argument(
        "--branch",
        type=str,
        default=None,
        help="Git branch name for prepare-remote (default: render/<run_id>).",
    )
    parser.add_argument(
        "--push",
        action="store_true",
        help="Push the staged render branch to origin during prepare-remote.",
    )
    parser.add_argument(
        "--trigger",
        action="store_true",
        help="Trigger GitHub Actions render.yml via `gh workflow run` during prepare-remote.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Inspect staged files and total size without making git commits/pushes.",
    )
    shorts_toggle = parser.add_mutually_exclusive_group()
    shorts_toggle.add_argument(
        "--with-shorts",
        dest="with_shorts",
        action="store_const",
        const=True,
        default=None,
        help="Also generate YouTube Shorts after 'all' (default: shorts.enabled in config).",
    )
    shorts_toggle.add_argument(
        "--no-shorts",
        dest="with_shorts",
        action="store_const",
        const=False,
        help="Skip YouTube Shorts generation in 'all'.",
    )
    parser.add_argument(
        "--shorts-count",
        "--count",
        dest="shorts_count",
        type=int,
        default=None,
        choices=[1, 2],
        help="Number of Shorts to cut (1 or 2; default shorts.count in config).",
    )
    parser.add_argument(
        "--render-only",
        action="store_true",
        help="shorts: render the existing 07_shorts spec/audio only (no LLM / TTS; used by GitHub Actions). thumbnail: re-render the existing 06_thumbnail.json with the current layout + CTR scoring (no LLM).",
    )
    parser.add_argument(
        "--regenerate",
        action="store_true",
        help="shorts: re-design 07_shorts/shorts.json with the LLM even if it already exists. thumbnail: ask the LLM for 3 fresh variants + title options even if 06_thumbnail.json exists.",
    )
    upload_toggle = parser.add_mutually_exclusive_group()
    upload_toggle.add_argument(
        "--upload",
        "--auto-upload",
        dest="auto_upload",
        action="store_const",
        const=True,
        default=None,
        help=(
            "Upload to YouTube after the video is ready (main video unlisted by default, see --schedule): end of 'all', after "
            "'render' / 'remote-render' / 'fetch-render' / 'shorts' (default: youtube_upload.enabled, 'all' only)."
        ),
    )
    upload_toggle.add_argument(
        "--no-upload",
        dest="auto_upload",
        action="store_const",
        const=False,
        help="Never upload to YouTube in this invocation (overrides youtube_upload.enabled).",
    )
    parser.add_argument(
        "--publish-at",
        "--schedule-at",
        dest="publish_at",
        type=str,
        default=None,
        help=(
            "upload: schedule the main video (private + publishAt) at this JST time instead of the default "
            "unlisted upload. 'YYYY-MM-DD' (18:00 that day), 'HH:MM' (next free day), 'YYYY-MM-DD HH:MM', "
            "or ISO 8601 with offset."
        ),
    )
    parser.add_argument("--publish-date", dest="publish_date", type=str, default=None, help="upload: main video date (YYYY-MM-DD, JST).")
    parser.add_argument("--publish-time", dest="publish_time", type=str, default=None, help="upload: main video time (HH:MM JST, default 18:00).")
    parser.add_argument(
        "--privacy",
        type=str,
        default=None,
        choices=["private", "unlisted", "public"],
        help=(
            "upload: privacy of immediate (unscheduled) uploads; default unlisted "
            "(youtube_upload.main_privacy_status). Scheduled uploads are private until publishAt."
        ),
    )
    schedule_toggle = parser.add_mutually_exclusive_group()
    schedule_toggle.add_argument(
        "--schedule",
        dest="schedule",
        action="store_const",
        const=True,
        default=None,
        help=(
            "upload: schedule the main video (private + publishAt, next free day 18:00 JST) and its Shorts "
            "instead of the default immediate unlisted upload (same as youtube_upload.main_mode: schedule)."
        ),
    )
    schedule_toggle.add_argument(
        "--unlisted",
        dest="schedule",
        action="store_const",
        const=False,
        help="upload: force the immediate unlisted upload even if youtube_upload.main_mode is 'schedule'.",
    )
    parser.add_argument(
        "--no-schedule", action="store_true", help="upload: upload everything now without publishAt (uses --privacy)."
    )
    parser.add_argument(
        "--main-video-id",
        type=str,
        default=None,
        help="upload: videoId of an already-published main video to link the Shorts to (if not in the ledger).",
    )
    parser.add_argument(
        "--shorts-only",
        action="store_true",
        help="upload: upload only the Shorts (link them to the main video from the ledger / --main-video-id).",
    )
    parser.add_argument(
        "--force-upload",
        action="store_true",
        help="upload: upload again even if publish_ledger.json says it was already uploaded (creates a new video).",
    )
    parser.add_argument(
        "--headless",
        action="store_true",
        help="youtube-auth: copy/paste OAuth flow for machines without a local browser.",
    )
    parser.add_argument(
        "--workflow-run-id",
        type=str,
        default=None,
        help="Specific GitHub Actions run ID for fetch-render.",
    )
    return parser


def _prepare_run_for_theme_and_plan(
    cfg,
    args: argparse.Namespace,
    llm_runner: BaseLLMRunner | None = None,
) -> tuple[RunPaths, str, str]:
    """Resolve theme (if new run) and return (run_paths, theme_title, theme_slug)."""
    if args.run_id:
        run_paths = open_run(cfg.runs_dir, args.run_id)
        if run_paths.plan_file.exists():
            plan = json.loads(run_paths.plan_file.read_text(encoding="utf-8"))
            theme = plan["theme"]
            return run_paths, theme["title"], theme["theme_slug"]
        if args.theme:
            return run_paths, args.theme.strip(), slugify_theme(args.theme.strip(), preferred_slug=args.slug)
        sel_file = run_paths.logs_dir / "theme_selection.json"
        if sel_file.exists():
            sel = json.loads(sel_file.read_text(encoding="utf-8"))["selected_theme"]
            return run_paths, sel["title"], sel["theme_slug"]
        raise ValueError(f"Existing run {run_paths.run_id} has no 01_plan.json and --theme was omitted.")

    # Optimistic concurrency: the (slow) LLM theme selection runs without holding the lock so
    # several `pipeline.py all` processes can select in parallel. Only the claim — duplicate
    # check + run directory creation + run_meta — is serialized, and a theme that a parallel
    # process claimed in the meantime triggers a re-selection that sees the new run.
    allow_duplicate = bool(getattr(args, "allow_duplicate", False))
    if args.theme and not allow_duplicate:
        from src.theme_registry import explicit_title_duplicate

        dup = explicit_title_duplicate(args.theme.strip(), list_past_runs(cfg.runs_dir))
        if dup is not None:
            rec, reason = dup
            raise ThemeDuplicateError(
                f"--theme duplicates run {rec['run_id']} ({reason}): 「{rec.get('title', '')}」. "
                f"Regenerate it with --run-id {rec['run_id']}, change the theme, or pass --allow-duplicate."
            )
    max_rounds = 1 if args.theme else THEME_SELECTION_MAX_ROUNDS
    for round_no in range(1, max_rounds + 1):
        known_run_ids = {entry["run_id"] for entry in list_past_runs(cfg.runs_dir)}
        tmp_logs = cfg.runs_dir / (
            f".tmp_theme_{datetime.now(JST).strftime('%Y%m%d_%H%M%S')}_{os.getpid()}_{uuid.uuid4().hex[:6]}"
        )
        try:
            selection = run_theme_stage(
                cfg, args.theme, tmp_logs, agy_runner=llm_runner, genre=getattr(args, "genre_obj", None)
            )
            selected = selection["selected_theme"]
            if getattr(args, "slug", None):
                selected["theme_slug"] = slugify_theme(selected.get("title", ""), preferred_slug=args.slug)
            with file_lock(cfg.runs_dir / ".theme_select.lock", timeout_sec=THEME_CLAIM_LOCK_TIMEOUT_SEC):
                conflict = None if args.theme else find_theme_conflict(cfg.runs_dir, selected, known_run_ids)
                if conflict is not None and round_no == max_rounds and not allow_duplicate:
                    raise ThemeDuplicateError(
                        f"'{selected['title']}' still duplicates run {conflict['run_id']} "
                        f"({conflict.get('duplicate_reason', 'overlap')}) after {max_rounds} selections. "
                        "Pass --genre / --theme for a different subject, or --allow-duplicate."
                    )
                if conflict is None or round_no == max_rounds:
                    if conflict is not None:
                        print(
                            f"[theme] warning: '{selected['title']}' overlaps run {conflict['run_id']} "
                            f"({conflict.get('duplicate_reason', 'overlap')}); kept because of --allow-duplicate.",
                            flush=True,
                        )
                    run_paths = create_run(cfg.runs_dir, selected["theme_slug"])
                    for file_path in tmp_logs.iterdir():
                        if file_path.is_file():
                            shutil.copy2(file_path, run_paths.logs_dir / file_path.name)
                    save_run_meta(
                        run_paths,
                        {
                            "theme_title": selected["title"],
                            "theme_slug": selected["theme_slug"],
                            "target_place": selected.get("target_place", ""),
                            "format_type": selected.get("format_type", ""),
                            "hook_angle": selected.get("hook_angle", ""),
                            "genre": selected.get("genre", ""),
                            "region": selected.get("region", ""),
                            "last_completed_stage": "theme",
                            "pid": os.getpid(),
                        },
                    )
                    break
        finally:
            if tmp_logs.exists():
                shutil.rmtree(tmp_logs, ignore_errors=True)
        print(
            f"[theme] '{selected['title']}' duplicates run {conflict['run_id']} "
            f"({conflict.get('duplicate_reason', 'overlap')}); re-selecting ({round_no + 1}/{max_rounds})",
            flush=True,
        )
    return run_paths, selected["title"], selected["theme_slug"]


def _performance(cfg) -> dict:
    """`performance:` section of config/pipeline.yaml (pre-render parallelism switches)."""
    raw = getattr(cfg, "raw", {}) or {}
    perf = raw.get("performance") if isinstance(raw, dict) else None
    return perf if isinstance(perf, dict) else {}


def _run_parallel(tasks: dict) -> dict:
    """Run named callables in threads; wait for all, then re-raise the first failure (task order)."""
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=max(1, len(tasks)), thread_name_prefix="stage") as pool:
        futures = {name: pool.submit(fn) for name, fn in tasks.items()}
        results: dict = {}
        errors: list[BaseException] = []
        for name, fut in futures.items():
            try:
                results[name] = fut.result()
            except BaseException as exc:  # noqa: BLE001 - re-raised below after every task ended
                print(f"[parallel] {name} failed: {exc}", file=sys.stderr, flush=True)
                errors.append(exc)
    if errors:
        raise errors[0]
    return results


def _run_voice_and_assets(
    cfg,
    run_paths: RunPaths,
    args: argparse.Namespace,
    *,
    extra_tasks: dict | None = None,
) -> None:
    """Voice, assets, and optional independent LLM specs (thumbnail / Shorts) in parallel.

    None of `assets`, `thumbnail-spec`, or `shorts-spec` depend on `05_timings.json`, so
    running all 4 concurrently after `script` removes thumbnail/Shorts LLM latency from the
    critical path; `write_youtube_metadata_outputs` then runs once with timings + thumbnail.
    """
    from src.assets.youtube_metadata import write_youtube_metadata_outputs

    def voice() -> None:
        run_voice_stage(
            cfg,
            run_paths,
            tts_backend_override=args.tts_backend,
            allow_fallback=not args.no_fallback_tts,
        )
        print(f"[voice] wrote {run_paths.timings_file}", flush=True)

    def assets() -> None:
        run_assets_stage(cfg, run_paths, enable_network_override=False if args.offline else None)
        print(f"[assets] wrote {run_paths.credits_file}", flush=True)

    tasks = {"voice": voice, "assets": assets}
    if extra_tasks:
        tasks.update(extra_tasks)
    print(f"[parallel] {' + '.join(tasks)}", flush=True)
    _run_parallel(tasks)
    write_youtube_metadata_outputs(cfg, run_paths)  # chapters / TTS credit / titles from real timings + thumbnail
    save_run_meta(run_paths, {"last_completed_stage": "assets"})


def _thumbnail_and_shorts_specs(cfg, run_paths: RunPaths, args: argparse.Namespace, llm_runner: BaseLLMRunner) -> None:
    """Thumbnail spec and Shorts spec are independent LLM calls: run them side by side.

    `run_shorts_stage` later reuses 07_shorts/shorts.json, so only TTS + metadata remain.
    """
    if args.regenerate or args.offline or not bool(_performance(cfg).get("parallel_llm_specs", True)):
        generate_thumbnail_spec(cfg, run_paths, offline=bool(args.offline), agy_runner=llm_runner)
        return
    from src.stages.shorts_stage import generate_shorts_spec

    print("[parallel] thumbnail spec + shorts spec", flush=True)
    _run_parallel(
        {
            "thumbnail-spec": lambda: generate_thumbnail_spec(cfg, run_paths, offline=False, agy_runner=llm_runner),
            "shorts-spec": lambda: generate_shorts_spec(cfg, run_paths, count=args.shorts_count, agy_runner=llm_runner),
        }
    )


def _run_shorts(cfg, run_paths: RunPaths, args: argparse.Namespace, llm_runner: BaseLLMRunner, *, render: bool) -> dict:
    summary = run_shorts_stage(
        cfg,
        run_paths,
        count=args.shorts_count,
        agy_runner=llm_runner,
        offline=bool(args.offline),
        tts_backend_override=args.tts_backend,
        allow_fallback=not args.no_fallback_tts,
        render=render,
        render_only=bool(args.render_only),
        force=bool(args.regenerate),
        use_managed_browser=True if args.managed_browser else None,
    )
    for item in summary.get("shorts", []):
        print(f"[shorts] {item['short_id']}: {item['title']} ({item['duration_sec']:.1f}s) -> {item['out_dir']}", flush=True)
    return summary


def _upload(cfg, run_paths: RunPaths, args: argparse.Namespace, *, include_shorts: bool | None) -> dict:
    summary = run_upload_stage(
        cfg,
        run_paths,
        publish_at=args.publish_at,
        publish_date=args.publish_date,
        publish_time=args.publish_time,
        include_shorts=include_shorts,
        include_main=not args.shorts_only,
        privacy=args.privacy,
        no_schedule=bool(args.no_schedule),
        schedule=args.schedule,
        main_video_id=args.main_video_id,
        force=bool(args.force_upload),
        dry_run=bool(args.dry_run),
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return summary


def _auto_archive(cfg, run_paths: RunPaths) -> None:
    """Copy the run's lightweight data (plan / script / specs / metadata) to archive/ (git-tracked).

    Never fails the pipeline: archiving is a convenience copy; `scripts/archive_runs.py` redoes it.
    """
    if not bool((cfg.raw.get("archive") or {}).get("auto", True)):
        return
    # Only runs of this checkout's runs/ (a run opened by path elsewhere, e.g. in tests, is not ours).
    if run_paths.root.resolve().parent != cfg.runs_dir.resolve():
        return
    try:
        from src.run_archive import archive_run
        from src.theme_registry import default_archive_dir

        record = archive_run(run_paths.root, default_archive_dir(cfg.runs_dir))
        print(f"[archive] {run_paths.run_id}: {record.get('archived_files', 0)} files → archive/runs/", flush=True)
    except Exception as exc:  # noqa: BLE001 - archiving must never break a finished render
        print(f"[archive] warning: {run_paths.run_id} not archived: {exc}", flush=True)


def _maybe_auto_upload(cfg, run_paths: RunPaths, args: argparse.Namespace, *, include_shorts: bool | None, config_default: bool) -> int:
    """Auto-upload hook used after rendering. Returns a process exit code. Archives the run either way."""
    try:
        return _maybe_auto_upload_inner(cfg, run_paths, args, include_shorts=include_shorts, config_default=config_default)
    finally:
        if not bool(getattr(args, "dry_run", False)):
            _auto_archive(cfg, run_paths)


def _maybe_auto_upload_inner(
    cfg, run_paths: RunPaths, args: argparse.Namespace, *, include_shorts: bool | None, config_default: bool
) -> int:
    enabled = args.auto_upload if args.auto_upload is not None else config_default
    if not enabled:
        return 0
    print(f"[upload] auto-upload to YouTube for {run_paths.run_id}", flush=True)
    try:
        _upload(cfg, run_paths, args, include_shorts=include_shorts)
    except (YouTubeUploadError, ValueError, TimeoutError) as exc:
        print(
            f"[upload] ERROR: {redact(exc)}\n[upload] Rendered files are kept; retry with: "
            f".venv\\Scripts\\python.exe pipeline.py upload --run-id {run_paths.run_id}",
            file=sys.stderr,
            flush=True,
        )
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    cfg = load_config(args.config)
    stage = args.stage
    if args.list_genres:
        from src.theme_genres import format_genre_list

        print(format_genre_list(cfg), flush=True)
        return 0
    try:
        from src.theme_genres import resolve_genre

        args.genre_obj = resolve_genre(cfg, args.genre)
    except ValueError as exc:
        parser.error(str(exc))
    if args.genre_obj is not None and stage not in {"theme", "all"}:
        print(f"[theme] note: --genre only affects 'theme' / 'all' (ignored for '{stage}').", flush=True)
    if args.duration_minutes is not None or args.length_preset:
        try:
            resolve_target_minutes(cfg.planning, args.duration_minutes, args.length_preset)
        except ValueError as exc:
            parser.error(str(exc))
    llm_runner = create_llm_runner(cfg, args.llm_backend)
    want_shorts = (
        bool(args.with_shorts)
        if args.with_shorts is not None
        else bool(shorts_settings(cfg).get("enabled", True))
    )

    upload_cfg_enabled = bool(upload_settings(cfg).get("enabled", False))

    if stage == "all" and args.remote_render:
        preflight_remote_render(
            cfg.repo_root,
            require_remote=True,
            require_gh=True,
            check_gh_auth=True,
        )

    if stage == "theme":
        try:
            run_paths, title, slug = _prepare_run_for_theme_and_plan(cfg, args, llm_runner)
        except ThemeDuplicateError as exc:
            print(f"[theme] ERROR: {exc}", file=sys.stderr, flush=True)
            return 2
        print(f"[theme] run_id={run_paths.run_id} title={title} slug={slug}", flush=True)
        return 0

    if stage == "llm-usage":
        if not args.run_id:
            parser.error("--run-id is required for 'llm-usage'.")
        from src.llm_usage import summarize_llm_usage

        print(json.dumps(summarize_llm_usage(open_run(cfg.runs_dir, args.run_id).logs_dir), ensure_ascii=False, indent=2), flush=True)
        return 0

    if stage == "youtube-auth":
        from src.youtube_client import auth_paths, load_credentials

        settings = upload_settings(cfg)
        try:
            load_credentials(cfg.repo_root, settings, interactive=True, headless=bool(args.headless))
        except YouTubeUploadError as exc:
            print(f"[youtube-auth] ERROR: {exc}", file=sys.stderr, flush=True)
            return 1
        _secret, token = auth_paths(cfg.repo_root, settings)
        print(f"[youtube-auth] OK (token: {token})", flush=True)
        return 0

    if stage == "upload":
        if not args.run_id:
            parser.error("--run-id is required for 'upload'.")
        run_paths = open_run(cfg.runs_dir, args.run_id)
        try:
            _upload(cfg, run_paths, args, include_shorts=args.with_shorts)
        except (YouTubeUploadError, ValueError, TimeoutError) as exc:
            print(f"[upload] ERROR: {redact(exc)}", file=sys.stderr, flush=True)
            return 1
        if not bool(args.dry_run):
            _auto_archive(cfg, run_paths)
        return 0

    if stage == "setup-aivisspeech":
        summary = setup_aivisspeech(cfg)
        print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
        return 0

    if stage in {"plan", "all"}:
        try:
            run_paths, title, slug = _prepare_run_for_theme_and_plan(cfg, args, llm_runner)
        except ThemeDuplicateError as exc:
            print(f"[theme] ERROR: {exc}", file=sys.stderr, flush=True)
            return 2
        print(f"[run] {run_paths.root} (llm={llm_runner.name})", flush=True)
        run_plan_stage(
            cfg,
            run_paths,
            title,
            slug,
            duration_minutes=args.duration_minutes,
            agy_runner=llm_runner,
            length_preset=args.length_preset,
        )
        print(f"[plan] wrote {run_paths.plan_file}", flush=True)
        if stage == "plan":
            return 0
    else:
        if not args.run_id:
            parser.error(f"--run-id is required when running stage '{stage}' individually.")
        run_paths = open_run(cfg.runs_dir, args.run_id)
        print(f"[run] {run_paths.root}", flush=True)

    if stage in {"script", "all"}:
        run_script_stage(
            cfg,
            run_paths,
            duration_minutes=args.duration_minutes,
            agy_runner=llm_runner,
            length_preset=args.length_preset,
        )
        print(f"[script] wrote {run_paths.script_file}", flush=True)
        if stage == "script":
            return 0

    parallel_voice_assets = stage == "all" and bool(_performance(cfg).get("parallel_voice_assets", True))
    specs_ran_in_parallel = False
    if parallel_voice_assets:
        extra_tasks = None
        if not args.offline and not args.regenerate and bool(_performance(cfg).get("parallel_llm_specs", True)):
            extra_tasks = {
                "thumbnail-spec": lambda: generate_thumbnail_spec(cfg, run_paths, offline=False, agy_runner=llm_runner),
            }
            if want_shorts:
                from src.stages.shorts_stage import generate_shorts_spec

                extra_tasks["shorts-spec"] = lambda: generate_shorts_spec(
                    cfg, run_paths, count=args.shorts_count, agy_runner=llm_runner
                )
            specs_ran_in_parallel = True
        _run_voice_and_assets(cfg, run_paths, args, extra_tasks=extra_tasks)
    elif stage in {"voice", "all"}:
        run_voice_stage(
            cfg,
            run_paths,
            tts_backend_override=args.tts_backend,
            allow_fallback=not args.no_fallback_tts,
        )
        print(f"[voice] wrote {run_paths.timings_file}", flush=True)
        if stage == "voice":
            return 0

    if stage in {"assets", "all"}:
        if not parallel_voice_assets:
            run_assets_stage(
                cfg,
                run_paths,
                enable_network_override=False if args.offline else None,
            )
            print(f"[assets] wrote {run_paths.credits_file}", flush=True)
        if stage == "all":
            remote_shorts = want_shorts and (args.skip_render or args.remote_render)
            if not specs_ran_in_parallel:
                if remote_shorts:
                    _thumbnail_and_shorts_specs(cfg, run_paths, args, llm_runner)
                else:
                    generate_thumbnail_spec(cfg, run_paths, offline=bool(args.offline), agy_runner=llm_runner)
            print(f"[thumbnail-spec] wrote {run_paths.thumbnail_spec_file}", flush=True)
            if remote_shorts:
                # Spec + narration are produced locally (LLM, local TTS); rendering happens remotely.
                _run_shorts(cfg, run_paths, args, llm_runner, render=False)
        if stage == "assets" or (stage == "all" and args.skip_render):
            if args.skip_render:
                print(
                    f"[skip-render] Ready for remote render: python pipeline.py prepare-remote --run-id {run_paths.run_id} --dry-run",
                    flush=True,
                )
            return 0

    if stage == "shorts":
        if args.remote_render:
            if not args.render_only:
                _run_shorts(cfg, run_paths, args, llm_runner, render=False)
            summary = run_remote_render(
                run_paths,
                cfg.repo_root,
                include_assets=args.include_assets,
                branch=args.branch,
                crf=args.crf if args.crf is not None else 22,
                concurrency=args.concurrency if args.concurrency is not None else 2,
                cleanup_branch=not args.keep_remote_branch,
                target="shorts",
                delete_artifact=not args.keep_artifact,
                include_user_bgm=not args.exclude_user_bgm,
            )
            print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
            return _maybe_auto_upload(cfg, run_paths, args, include_shorts=True, config_default=False)
        summary = _run_shorts(cfg, run_paths, args, llm_runner, render=True)
        print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
        return _maybe_auto_upload(cfg, run_paths, args, include_shorts=True, config_default=False)

    if stage == "thumbnail":
        thumb_path = run_thumbnail_stage(
            cfg,
            run_paths,
            offline=bool(args.offline),
            use_managed_browser=True if args.managed_browser else None,
            agy_runner=llm_runner,
            force_spec=bool(args.regenerate),
            render_only=bool(args.render_only),
        )
        print(f"[thumbnail] wrote {thumb_path}", flush=True)
        return 0

    if stage == "prepare-remote":
        summary = prepare_remote_render(
            run_paths,
            cfg.repo_root,
            include_assets=args.include_assets,
            branch=args.branch,
            push=args.push,
            trigger=args.trigger,
            dry_run=args.dry_run,
            crf=args.crf if args.crf is not None else 22,
            concurrency=args.concurrency if args.concurrency is not None else 2,
            include_user_bgm=not args.exclude_user_bgm,
        )
        print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
        return 0

    if stage == "fetch-render":
        summary = fetch_remote_render(
            run_paths,
            cfg.repo_root,
            workflow_run_id=args.workflow_run_id,
            delete_artifact=not args.keep_artifact,
        )
        print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
        if not summary.get("downloaded"):
            return 0
        return _maybe_auto_upload(cfg, run_paths, args, include_shorts=args.with_shorts, config_default=False)

    if stage == "remote-render" or (stage in {"render", "all"} and args.remote_render):
        has_shorts = run_paths.shorts_spec_file.exists() and (stage != "all" or want_shorts)
        summary = run_remote_render(
            run_paths,
            cfg.repo_root,
            include_assets=args.include_assets,
            branch=args.branch,
            crf=args.crf if args.crf is not None else 22,
            concurrency=args.concurrency if args.concurrency is not None else 2,
            cleanup_branch=not args.keep_remote_branch,
            target="all" if has_shorts else "main",
            delete_artifact=not args.keep_artifact,
            include_user_bgm=not args.exclude_user_bgm,
        )
        print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
        print(f"[remote-render] wrote {run_paths.video_file}", flush=True)
        return _maybe_auto_upload(
            cfg,
            run_paths,
            args,
            include_shorts=has_shorts,
            config_default=stage == "all" and upload_cfg_enabled,
        )

    if stage in {"render", "all"}:
        video_path = run_render_stage(
            cfg,
            run_paths,
            crf_override=args.crf,
            concurrency_override=args.concurrency,
            use_managed_browser=True if args.managed_browser else None,
        )
        print(f"[render] wrote {video_path}", flush=True)
        if stage == "all":
            thumb_path = run_thumbnail_stage(
                cfg,
                run_paths,
                offline=bool(args.offline),
                use_managed_browser=True if args.managed_browser else None,
                agy_runner=llm_runner,
            )
            print(f"[thumbnail] wrote {thumb_path}", flush=True)
            if want_shorts:
                _run_shorts(cfg, run_paths, args, llm_runner, render=True)
        return _maybe_auto_upload(
            cfg,
            run_paths,
            args,
            include_shorts=want_shorts if stage == "all" else args.with_shorts,
            config_default=stage == "all" and upload_cfg_enabled,
        )

    return 0


if __name__ == "__main__":
    sys.exit(main())
