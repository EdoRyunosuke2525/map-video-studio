"""Assets stage: multi-layer GIS, 3D Earth/DEM, archival image acquisition, and sources."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from src.assets.audio_fetcher import fetch_audio_assets
from src.assets.geo_processor import build_map_data, write_per_run_asset_script
from src.assets.illustration_generator import generate_scene_illustration
from src.assets.image_fetcher import fetch_scene_image
from src.assets.source_registry import build_sources_registry
from src.assets.youtube_metadata import write_youtube_metadata_outputs
from src.config import PipelineConfig, resolve_ffmpeg_executables
from src.run_manager import RunPaths, save_run_meta
from src.schema_validator import assert_valid_json

JST = timezone(timedelta(hours=9))


def run_assets_stage(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    enable_network_override: bool | None = None,
) -> dict[str, Any]:
    """Build map_data.json, fetch archival/photo images, and write credits.json & sources.json."""
    if not run_paths.script_file.exists():
        raise FileNotFoundError(f"02_script.json not found in {run_paths.root}. Run 'script' stage first.")

    script_data = json.loads(run_paths.script_file.read_text(encoding="utf-8"))
    plan_data = (
        json.loads(run_paths.plan_file.read_text(encoding="utf-8"))
        if run_paths.plan_file.exists()
        else None
    )
    timings_data = (
        json.loads(run_paths.timings_file.read_text(encoding="utf-8"))
        if run_paths.timings_file.exists()
        else None
    )

    assets_cfg = dict(cfg.assets)
    if enable_network_override is not None:
        assets_cfg["enable_network_fetch"] = enable_network_override

    enable_network = bool(assets_cfg.get("enable_network_fetch", True))
    map_data, geo_sources = build_map_data(
        script_data=script_data,
        assets_dir=run_paths.assets_dir,
        gsi_config=assets_cfg.get("gsi", {}),
        enable_network_fetch=enable_network,
        timeout_sec=int(assets_cfg.get("request_timeout_sec", 20)),
        width=int(cfg.video.get("width", 1920)),
        height=int(cfg.video.get("height", 1080)),
    )
    run_paths.map_data_file.write_text(
        json.dumps(map_data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    write_per_run_asset_script(run_paths.assets_dir, cfg.repo_root)

    image_records: list[dict[str, Any]] = []
    used_urls: set[str] = set()
    for scene in script_data["scenes"]:
        vspec = scene.get("visual_spec", {})
        vtype = scene.get("visual_type", "")
        raw_media_kind = (vspec.get("media_kind") or "auto").strip().lower()
        doc_meta = vspec.get("document_meta") if isinstance(vspec.get("document_meta"), dict) else None
        ill_prompt = (vspec.get("illustration_prompt") or "").strip()
        ill_style = (vspec.get("illustration_style") or "editorial_diagram").strip()
        callouts = vspec.get("diagram_callouts") if isinstance(vspec.get("diagram_callouts"), list) else []

        is_illustration = vtype == "illustration_diagram" or raw_media_kind == "illustration"
        prefer_docs = raw_media_kind == "archive" or (
            raw_media_kind == "auto" and vtype in {"document_archive", "literature_quote"}
        )
        effective_media_kind = "illustration" if is_illustration else ("archive" if prefer_docs else "photo")

        query = (vspec.get("image_query") or "").strip()
        if is_illustration and (ill_prompt or query):
            record = generate_scene_illustration(
                scene_id=scene["scene_id"],
                prompt=ill_prompt,
                query=query,
                caption=(vspec.get("image_caption") or vspec.get("headline") or query or ill_prompt),
                style=ill_style,
                callouts=callouts,
                images_dir=run_paths.images_dir,
                assets_config=assets_cfg,
                role="primary",
                used_urls=used_urls,
            )
            image_records.append(record)
        elif query:
            record = fetch_scene_image(
                scene_id=scene["scene_id"],
                query=query,
                caption=(vspec.get("image_caption") or vspec.get("headline") or query),
                images_dir=run_paths.images_dir,
                assets_config=assets_cfg,
                role="primary",
                prefer_documents=prefer_docs,
                document_meta=doc_meta,
                used_urls=used_urls,
                media_kind=effective_media_kind,
            )
            image_records.append(record)

        sec_query = (vspec.get("secondary_image_query") or "").strip()
        if sec_query:
            if is_illustration:
                sec_record = generate_scene_illustration(
                    scene_id=scene["scene_id"],
                    prompt=sec_query,
                    query=sec_query,
                    caption=(vspec.get("secondary_image_caption") or vspec.get("headline") or sec_query),
                    style=ill_style,
                    callouts=[],
                    images_dir=run_paths.images_dir,
                    assets_config=assets_cfg,
                    role="secondary",
                    used_urls=used_urls,
                )
            else:
                sec_record = fetch_scene_image(
                    scene_id=scene["scene_id"],
                    query=sec_query,
                    caption=(vspec.get("secondary_image_caption") or vspec.get("headline") or sec_query),
                    images_dir=run_paths.images_dir,
                    assets_config=assets_cfg,
                    role="secondary",
                    prefer_documents=prefer_docs,
                    document_meta=doc_meta,
                    used_urls=used_urls,
                    media_kind=effective_media_kind,
                )
            image_records.append(sec_record)

    ffmpeg_exe, ffprobe_exe = resolve_ffmpeg_executables(cfg)
    shared_audio_rel = str(assets_cfg.get("audio", {}).get("shared_dir") or "assets/audio")
    shared_audio_dir = cfg.resolve_path(shared_audio_rel)
    audio_records = fetch_audio_assets(
        assets_audio_dir=None,
        assets_config=assets_cfg,
        shared_audio_dir=shared_audio_dir,
        repo_root=cfg.repo_root,
        enable_network_fetch=enable_network,
        ffmpeg_executable=ffmpeg_exe,
        ffprobe_executable=ffprobe_exe,
        selection_key=run_paths.run_id,
    )

    credits = {
        "generated_at": datetime.now(JST).isoformat(),
        "images": image_records,
        "geo_sources": geo_sources,
        "audio": audio_records,
    }
    assert_valid_json(credits, cfg.resolve_path(cfg.schemas["credits"]))
    run_paths.credits_file.write_text(
        json.dumps(credits, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    sources_data = build_sources_registry(
        plan_data=plan_data,
        script_data=script_data,
        image_records=image_records,
        geo_sources=geo_sources,
        audio_records=audio_records,
    )
    sources_schema_rel = cfg.schemas.get("sources")
    if sources_schema_rel:
        assert_valid_json(sources_data, cfg.resolve_path(sources_schema_rel))
    run_paths.sources_file.write_text(
        json.dumps(sources_data, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    yt_meta = write_youtube_metadata_outputs(
        cfg,
        run_paths,
        plan_data=plan_data,
        script_data=script_data,
        timings_data=timings_data,
        sources_data=sources_data,
        credits_data=credits,
    )

    image_audit = {
        "total": len(image_records),
        "downloaded": sum(1 for r in image_records if r.get("status") == "downloaded"),
        "fallback": sum(1 for r in image_records if r.get("status") == "fallback_generated"),
        "total_rejected_candidates": sum(int(r.get("rejected_candidates") or 0) for r in image_records),
        "low_confidence": [
            {
                "scene_id": r.get("scene_id"),
                "query": r.get("query", ""),
                "title": r.get("title", ""),
                "relevance_score": r.get("relevance_score"),
            }
            for r in image_records
            if r.get("status") == "downloaded"
            and r.get("relevance_score") is not None
            and float(r["relevance_score"]) < 0.55
        ],
    }

    (run_paths.logs_dir / "assets_log.json").write_text(
        json.dumps(
            {
                "gsi_backdrop": map_data.get("gsi_backdrop", ""),
                "geo_layers": [g.get("layer") for g in geo_sources],
                "image_count": len(image_records),
                "downloaded_count": sum(1 for r in image_records if r["status"] == "downloaded"),
                "ai_generated_count": sum(1 for r in image_records if r["status"] == "ai_generated"),
                "audio_count": len(audio_records),
                "audio_downloaded_count": sum(1 for r in audio_records if r["status"] == "downloaded"),
                "sources_count": len(sources_data["sources"]),
                "geo_verification": map_data.get("verification", {}),
                "image_audit": image_audit,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    save_run_meta(
        run_paths,
        {
            "last_completed_stage": "assets",
            "image_count": len(image_records),
            "audio_count": len(audio_records),
            "sources_count": len(sources_data["sources"]),
        },
    )
    return credits
