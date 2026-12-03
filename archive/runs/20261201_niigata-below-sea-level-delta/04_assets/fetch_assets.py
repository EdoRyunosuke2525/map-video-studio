"""Reproducible asset acquisition & conversion script for this run."""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(r"<repo>")
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.config import load_config
from src.run_manager import RunPaths
from src.stages.assets_stage import run_assets_stage


def main() -> None:
    run_root = Path(__file__).resolve().parent.parent
    cfg = load_config()
    run_paths = RunPaths(run_id=run_root.name, root=run_root)
    run_assets_stage(cfg, run_paths)


if __name__ == "__main__":
    main()
