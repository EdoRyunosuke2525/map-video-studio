# AGENTS.md — Coding Agent Guide for `map-video-studio`

This repository implements an end-to-end documentary video generation pipeline in the style of `@tochinoriyuu` (Japanese geography & local history), spanning theme selection, research planning, scriptwriting, TTS narration, GIS/free-image acquisition, and Remotion video rendering.

## 1. Core Design Principles

1. **Follow `@tochinoriyuu` Reference & Externalized Configuration**:
   - Read [docs/style_reference.md](docs/style_reference.md) before modifying tone, narrative structure, visual design, or chapter rules.
   - Keep prompts, tone rules, model settings, TTS selection, and video parameters in [config/pipeline.yaml](config/pipeline.yaml) and [prompts/](prompts/) (`theme.md`, `plan.md`, `script.md`) — never hardcode prompt copy or tuning parameters in Python.
2. **Schema-First Contracts**:
   - Cross-stage data formats are enforced via JSON Schemas in [schemas/](schemas/) (`theme.schema.json`, `plan.schema.json`, `script.schema.json`, `timings.schema.json`, `credits.schema.json`, `sources.schema.json`).
   - Whenever changing `02_script.json`, `05_timings.json`, `map_data.json`, `credits.json`, or `sources.json` structure, update **both** the corresponding schema in `schemas/` and TypeScript interfaces in [remotion/src/types.ts](remotion/src/types.ts).
3. **Strict Run Isolation (`runs/<YYYYMMDD>_<theme_slug>/`)**:
   - Every pipeline execution must keep all artifacts isolated under its own `runs/<run_id>/` directory:
     - `01_plan.json`, `02_script.json`, `03_audio/`, `04_assets/` (`images/`, `maps/`, `earth/`, `credits.json`, `sources.json`, `map_data.json`, `fetch_assets.py`), `05_timings.json`, `logs/`, `out/video.mp4`, `out/description.txt`.
   - `runs/` contents (except `runs/.gitkeep`) and `remotion/public/run_assets/` are gitignored. Never manually commit generated videos/audio or write persistent source files into `remotion/public/run_assets/` (it is cleared and repopulated by `stage_assets_for_remotion()` before each render).

## 2. Repository Map

- [pipeline.py](pipeline.py) — CLI orchestrator (`theme`, `plan`, `script`, `voice`, `assets`, `render`, `prepare-remote`, `fetch-render`, `all`; supports `--skip-render`)
- [src/config.py](src/config.py) — YAML config loader and executable auto-discovery (`agy`, `ffmpeg`, `ffprobe`, Chrome/Edge/Chromium)
- [src/run_manager.py](src/run_manager.py) — Run directory creation, ASCII-safe slugification, and past-run indexing for theme deduplication
- [src/remote_render.py](src/remote_render.py) — Lightweight run staging (`render/<run_id>`), size guardrails, and GitHub Actions artifact download
- [src/agy_runner.py](src/agy_runner.py) — Non-interactive `agy` CLI invocation, JSON extraction, schema validation, retries, and `logs/` recording
- [src/stages/](src/stages/) — Stage runners (`theme_stage.py`, `plan_stage.py`, `script_stage.py`, `voice_stage.py`, `assets_stage.py`, `render_stage.py`)
- [src/assets/](src/assets/) — Web Mercator projection (`japan_geo.py`), GSI tile cache (`gsi_tiles.py`), 3D Earth/KML/DEM (`earth_renderer.py`), GIS processor (`geo_processor.py`), NDL IIIF (`ndl_fetcher.py`), free image fetcher (`image_fetcher.py`), structured sources (`source_registry.py`), YouTube description (`description_builder.py`)
- [tts/](tts/) — `TTSBackend` ABC ([tts/base.py](tts/base.py)), factory ([tts/factory.py](tts/factory.py)), duration probe ([tts/audio_probe.py](tts/audio_probe.py)), and backends in [tts/backends/](tts/backends/) (`gemini_tts`, `edge_tts`, `aivisspeech`, `voicevox`, `sapi`, `tone_stub`)
- [remotion/src/](remotion/src/) — Remotion compositions (`Root.tsx`, `MainVideo.tsx`, `theme.ts`, `types.ts`, `components/*.tsx` including `LiteratureCard.tsx`, `MeshAndChart.tsx`, `TimelineBand.tsx`)
- [.github/workflows/render.yml](.github/workflows/render.yml) — Cloud Remotion rendering workflow (`ubuntu-latest`, `fonts-noto-cjk`, `ffmpeg`, artifact upload)
- [tests/test_pipeline.py](tests/test_pipeline.py) — Pytest unit and integration tests

## 3. Environment & Windows-Specific Guardrails

- **Python venv**: Use `.venv\Scripts\python.exe` (installed deps in [requirements.txt](requirements.txt)).
- **PowerShell 5.1**: Do not chain commands with `&&` in Windows PowerShell 5.1; use `;` or separate statements.
- **`agy` CLI non-interactive flags**:
  - Pass `--print-timeout <N>s` with a duration unit (e.g., `300s`); bare numbers fail flag parsing.
  - Ensure any `--json-schema` file is UTF-8 **without BOM** (`encoding="utf-8"` in Python; avoid PowerShell `Set-Content -Encoding utf8` which emits a BOM).
  - Do not combine `--mode plan` with `--disable-slash-commands`.
  - When prompts exceed ~20 KB, `AgyRunner` writes the prompt to `logs/<stage>_prompt_attempt_<n>.txt` and passes a file reference to `-p`.
- **Remotion + Local Chrome**:
  - When passing a system Chrome/Edge binary via `--browser-executable`, also pass `--chrome-mode=chrome-for-testing` (already handled in [src/stages/render_stage.py](src/stages/render_stage.py)).
- **Offline / Sandboxed Testing**:
  - `agy`, `edge_tts`, GSI tiles, Wikimedia Commons API, and Chrome rendering require network or external process privileges.
  - For offline/local verification of audio & asset stages without external APIs, use `--tts-backend tone_stub` and `--offline`.

## 4. Extending Components

- **Adding a TTS backend**: Subclass `TTSBackend` in `tts/backends/<name>_backend.py`, implement `synthesize(text, output_stem) -> TTSResult`, register it in `tts/factory.py`, and add config defaults under `tts:` in `config/pipeline.yaml`.
- **Adding visual scene types**: Add the enum value to `schemas/script.schema.json` and `remotion/src/types.ts`, document usage in `prompts/script.md`, and handle rendering in `remotion/src/MainVideo.tsx`.
- **Asset attribution**: Every image downloaded in `assets_stage.py` must record license and author metadata into `04_assets/credits.json` and pass `schemas/credits.schema.json`. Only commercial-use-allowed licenses (Public Domain, CC0, CC BY, CC BY-SA, etc.) are permitted from Wikimedia Commons.

## 5. Verification & Git Workflow

Run the verification suite after code changes and before committing:

```powershell
.venv\Scripts\python.exe -m pytest -v
cd remotion; npm run typecheck
```

Commit changes in meaningful, focused units with clear commit messages, and verify `git status --short` is clean when done.
