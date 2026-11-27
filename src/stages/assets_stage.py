"""Assets stage: generate GIS map data, fetch GSI backdrop & free licensed images."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from src.assets.geo_processor import build_map_data, write_per_run_asset_script
from src.assets.image_fetcher import fetch_scene_image
from src.config import PipelineConfig
from src.run_manager import RunPaths, save_run_meta
from src.schema_validator import assert_valid_json

JST = timezone(timedelta(hours=9))


def run_assets_stage(
    cfg: PipelineConfig,
    run_paths: RunPaths,
    enable_network_override: bool | None = None,
) -> dict[str, Any]:
    """Build 04_assets/map_data.json, fetch free images, and write 04_assets/credits.json."""
    if not run_paths.script_file.exists():
        raise FileNotFoundError(f"02_script.json not found in {run_paths.root}. Run 'script' stage first.")

    script_data = json.loads(run_paths.script_file.read_text(encoding="utf-8"))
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
    for scene in script_data["scenes"]:
        vspec = scene.get("visual_spec", {})
        query = (vspec.get("image_query") or "").strip()
        if not query:
            continue
        record = fetch_scene_image(
            scene_id=scene["scene_id"],
            query=query,
            caption=(vspec.get("image_caption") or vspec.get("headline") or query),
            images_dir=run_paths.images_dir,
            assets_config=assets_cfg,
        )
        image_records.append(record)

    credits = {
        "generated_at": datetime.now(JST).isoformat(),
        "images": image_records,
        "geo_sources": geo_sources,
    }
    assert_valid_json(credits, cfg.resolve_path(cfg.schemas["credits"]))
    run_paths.credits_file.write_text(
        json.dumps(credits, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    (run_paths.logs_dir / "assets_log.json").write_text(
        json.dumps(
            {
                "gsi_backdrop": map_data.get("gsi_backdrop", ""),
                "image_count": len(image_records),
                "downloaded_count": sum(1 for r in image_records if r["status"] == "downloaded"),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    save_run_meta(run_paths, {"last_completed_stage": "assets", "image_count": len(image_records)})
    return credits
