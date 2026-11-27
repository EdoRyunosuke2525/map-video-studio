"""Assets stage: multi-layer GIS, 3D Earth/DEM, archival image acquisition, and sources."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from src.assets.audio_fetcher import fetch_audio_assets
from src.assets.description_builder import build_youtube_description
from src.assets.geo_processor import build_map_data, write_per_run_asset_script
from src.assets.image_fetcher import fetch_scene_image
from src.assets.source_registry import build_sources_registry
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
        prefer_docs = vtype in {"document_archive", "literature_quote"}
        doc_meta = vspec.get("document_meta") if isinstance(vspec.get("document_meta"), dict) else None

        query = (vspec.get("image_query") or "").strip()
        if query:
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
            )
            image_records.append(record)

        sec_query = (vspec.get("secondary_image_query") or "").strip()
        if sec_query:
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
            )
            image_records.append(sec_record)

    ffmpeg_exe, ffprobe_exe = resolve_ffmpeg_executables(cfg)
    audio_records = fetch_audio_assets(
        assets_audio_dir=run_paths.assets_audio_dir,
        assets_config=assets_cfg,
        enable_network_fetch=enable_network,
        ffmpeg_executable=ffmpeg_exe,
        ffprobe_executable=ffprobe_exe,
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

    description_text = build_youtube_description(
        plan_data=plan_data,
        script_data=script_data,
        timings_data=timings_data,
        sources_data=sources_data,
        credits_data=credits,
    )
    run_paths.assets_description_file.write_text(description_text, encoding="utf-8")
    run_paths.description_file.write_text(description_text, encoding="utf-8")

    (run_paths.logs_dir / "assets_log.json").write_text(
        json.dumps(
            {
                "gsi_backdrop": map_data.get("gsi_backdrop", ""),
                "geo_layers": [g.get("layer") for g in geo_sources],
                "image_count": len(image_records),
                "downloaded_count": sum(1 for r in image_records if r["status"] == "downloaded"),
                "audio_count": len(audio_records),
                "audio_downloaded_count": sum(1 for r in audio_records if r["status"] == "downloaded"),
                "sources_count": len(sources_data["sources"]),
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
