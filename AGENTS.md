# AGENTS.md — Coding Agent Guide for `map-video-studio`

This repository implements an end-to-end documentary video generation pipeline in the style of `@tochinoriyuu` (Japanese geography & local history), spanning theme selection, research planning, scriptwriting, TTS narration, GIS/free-image acquisition, and Remotion video rendering.

## 1. Core Design Principles

1. **Follow `@tochinoriyuu` Reference & Externalized Configuration**:
   - Read [docs/style_reference.md](docs/style_reference.md) before modifying tone, narrative structure, visual design, or chapter rules.
   - Keep prompts, tone rules, model settings, TTS selection, and video parameters in [config/pipeline.yaml](config/pipeline.yaml) and [prompts/](prompts/) (`theme.md`, `plan.md`, `script.md`, `thumbnail.md`) — never hardcode prompt copy or tuning parameters in Python.
2. **Schema-First Contracts**:
   - Cross-stage data formats are enforced via JSON Schemas in [schemas/](schemas/) (`theme.schema.json`, `plan.schema.json`, `script.schema.json`, `timings.schema.json`, `credits.schema.json`, `sources.schema.json`).
   - Whenever changing `02_script.json`, `05_timings.json`, `map_data.json`, `credits.json`, or `sources.json` structure, update **both** the corresponding schema in `schemas/` and TypeScript interfaces in [remotion/src/types.ts](remotion/src/types.ts).
3. **Strict Run Isolation (`runs/<YYYYMMDD>_<theme_slug>/`)**:
   - Every pipeline execution must keep all artifacts isolated under its own `runs/<run_id>/` directory:
     - `01_plan.json`, `02_script.json`, `03_audio/`, `04_assets/` (`images/`, `maps/`, `earth/`, `credits.json`, `sources.json`, `map_data.json`, `fetch_assets.py`), `05_timings.json`, `logs/`, `out/video.mp4`, `out/description.txt`.
   - `runs/` contents (except `runs/.gitkeep`) and `remotion/public/run_assets/` are gitignored. Never manually commit generated videos/audio or write persistent source files into `remotion/public/run_assets/` (it is cleared and repopulated by `stage_assets_for_remotion()` before each render).

## 2. Repository Map

- [pipeline.py](pipeline.py) — CLI orchestrator (`theme`, `plan`, `script`, `voice`, `assets`, `thumbnail`, `render`, `prepare-remote`, `fetch-render`, `all`; supports `--skip-render`, `--duration-minutes` / `--length`, `--llm-backend {agy,claude}`)
- [src/config.py](src/config.py) — YAML config loader and executable auto-discovery (`agy`, `ffmpeg`, `ffprobe`, Chrome/Edge/Chromium)
- [src/run_manager.py](src/run_manager.py) — Run directory creation, ASCII-safe slugification, and past-run indexing for theme deduplication
- [src/remote_render.py](src/remote_render.py) — Lightweight run staging (`render/<run_id>`), size guardrails, and GitHub Actions artifact download
- [src/llm_runner.py](src/llm_runner.py) — Shared non-interactive LLM runner contract (`BaseLLMRunner`) with `AgyRunner` and `ClaudeRunner`: JSON extraction, schema validation, quality-gate retries, `logs/<stage>_<runner>_attempt_<n>.json`. [src/agy_runner.py](src/agy_runner.py) is a backwards-compatible re-export.
- [src/duration_profile.py](src/duration_profile.py) — Single source of truth for length budgets (chapters, scenes, narration chars, key facts, re-hooks, LLM/render timeouts) incl. the 15–18 min long-form profile
- [src/stages/](src/stages/) — Stage runners (`theme_stage.py`, `plan_stage.py`, `script_stage.py`, `voice_stage.py`, `assets_stage.py`, `render_stage.py`)
- [src/assets/](src/assets/) — Web Mercator projection (`japan_geo.py`), GSI tile cache (`gsi_tiles.py`), 3D Earth/KML/DEM (`earth_renderer.py`), GIS processor (`geo_processor.py`), NDL IIIF (`ndl_fetcher.py`), free image fetcher (`image_fetcher.py`), structured sources (`source_registry.py`), YouTube description (`description_builder.py`)
- [tts/](tts/) — `TTSBackend` ABC ([tts/base.py](tts/base.py)), factory ([tts/factory.py](tts/factory.py)), duration probe ([tts/audio_probe.py](tts/audio_probe.py)), TTS-only reading dictionary ([tts/pronunciation.py](tts/pronunciation.py) + [config/pronunciation_dict.yaml](config/pronunciation_dict.yaml)), and backends in [tts/backends/](tts/backends/) (`gemini_tts`, `edge_tts`, `aivisspeech`, `voicevox`, `sapi`, `tone_stub`)
- [remotion/src/](remotion/src/) — Remotion compositions (`Root.tsx`, `MainVideo.tsx`, `theme.ts`, `types.ts`, `components/*.tsx` including `LiteratureCard.tsx`, `MeshAndChart.tsx`, `TimelineBand.tsx`)
- [.github/workflows/render.yml](.github/workflows/render.yml) — Cloud Remotion rendering workflow (`ubuntu-latest`, `fonts-noto-cjk`, `ffmpeg`, artifact upload)
- [tests/test_pipeline.py](tests/test_pipeline.py), [tests/test_upgrades.py](tests/test_upgrades.py) — Pytest unit and integration tests

## 3. Environment & Windows-Specific Guardrails

- **Python venv**: Use `.venv\Scripts\python.exe` (installed deps in [requirements.txt](requirements.txt)).
- **PowerShell 5.1**: Do not chain commands with `&&` in Windows PowerShell 5.1; use `;` or separate statements.
- **`agy` CLI non-interactive flags**:
  - Pass `--print-timeout <N>s` with a duration unit (e.g., `300s`); bare numbers fail flag parsing.
  - Ensure any `--json-schema` file is UTF-8 **without BOM** (`encoding="utf-8"` in Python; avoid PowerShell `Set-Content -Encoding utf8` which emits a BOM).
  - Do not combine `--mode plan` with `--disable-slash-commands`.
  - When prompts exceed ~20 KB, `AgyRunner` writes the prompt to `logs/<stage>_prompt_attempt_<n>.txt` and passes a file reference to `-p`.
- **LLM CLI backends (`agy` / `claude`)**:
  - Default is `llm.backend: agy`; switch per run with `--llm-backend claude` (alias `--runner`). Stages accept any `BaseLLMRunner` via their `agy_runner=` parameter — in new code obtain runners with `create_llm_runner(cfg, backend)` instead of instantiating `AgyRunner` directly.
  - `claude` runs as `claude -p --output-format json --tools "" --no-session-persistence --disable-slash-commands`, with the prompt on **stdin** (no Windows command-line limit) and the schema embedded in the prompt; it is also passed inline via `--json-schema` only when ≤ `claude.max_inline_schema_chars`. Envelope parsing handles `structured_output`, `result` and `is_error`.
  - Model/effort are chosen per stage: `claude.model` / `claude.effort` are the defaults (Sonnet, medium) and `claude.stage_overrides.<stage>` overrides them (script → Opus). Keep the expensive model limited to the script stage so parallel runs stay within plan usage limits.
- **Parallel runs**: Several `pipeline.py all [--remote-render] [--llm-backend claude]` processes may run at once. Theme selection runs the LLM unlocked and only claims the run under `runs/.theme_select.lock` (`find_theme_conflict` re-selects if a parallel run took the same slug/title/place). Git staging + push for remote renders is serialized by `.git/remote_render.lock`. Local `render` / `thumbnail` share `remotion/public/run_assets/` and must not run in parallel.
- **Remotion + Local Chrome**:
  - When passing a system Chrome/Edge binary via `--browser-executable`, also pass `--chrome-mode=chrome-for-testing` (already handled in [src/stages/render_stage.py](src/stages/render_stage.py)).
- **Offline / Sandboxed Testing**:
  - `agy`, `edge_tts`, GSI tiles, Wikimedia Commons API, and Chrome rendering require network or external process privileges.
  - For offline/local verification of audio & asset stages without external APIs, use `--tts-backend tone_stub` and `--offline`.

## 4. Extending Components

- **Adding a TTS backend**: Subclass `TTSBackend` in `tts/backends/<name>_backend.py`, implement `synthesize(text, output_stem) -> TTSResult`, register it in `tts/factory.py`, and add config defaults under `tts:` in `config/pipeline.yaml`.
- **Adding visual scene types**: Add the enum value to `schemas/script.schema.json` and `remotion/src/types.ts`, document usage in `prompts/script.md`, and handle rendering in `remotion/src/MainVideo.tsx`.
- **Pronunciation fixes**: Add readings to `config/pronunciation_dict.yaml` (kana only; use `not_before` / `not_after` / `no_kanji_before` / `allow_after` guards for ambiguous surfaces). Readings are applied only to TTS input in `voice_stage.py`; subtitles and segment timings keep the original kanji. Per-video readings come from `reading_overrides` in `02_script.json`.
- **Duration / long-form**: Change length budgets in `config/pipeline.yaml` → `planning` and `src/duration_profile.py`; prompts receive them as `{{min_scenes}}`, `{{target_scenes}}`, `{{retention_beats}}`, `{{long_form_guidance}}`, etc. Keep `.github/workflows/render.yml` `timeout-minutes` in sync with `remote_wait_timeout_seconds()`.
- **Thumbnails**: `06_thumbnail.json` stores `variants` (1–3; concepts `map_focus` / `illustration_compare` / `hook_banner`) plus `recommended_index`; top-level fields mirror the recommended variant. Map framing must come from the thumbnail's own subjects (`src/assets/thumbnail_framing.py`); never reuse a scene backdrop that does not contain every drawn subject.
- **Story beats**: Scripts tag every scene with `story_beat`; for ≥8 min videos the quality gate requires a `cold_open`, mid-video `rehook`s, an `aha_reveal` and a `viewer_question` (see `validate_story_beats`).
- **Generated text plates**: Use `src/assets/text_layout.py` (Python) / `remotion/src/utils/textFit.ts` (Remotion) for wrapping and auto-shrinking Japanese text; never place text near plate edges or show text-bearing images with `object-fit: cover`.
- **Asset attribution**: Every image downloaded in `assets_stage.py` must record license and author metadata into `04_assets/credits.json` and pass `schemas/credits.schema.json`. Only commercial-use-allowed licenses (Public Domain, CC0, CC BY, CC BY-SA, etc.) are permitted from Wikimedia Commons.

## 5. Verification & Git Workflow

Run the verification suite after code changes and before committing:

```powershell
.venv\Scripts\python.exe -m pytest -v
cd remotion; npm run typecheck
```

Commit changes in meaningful, focused units with clear commit messages, and verify `git status --short` is clean when done.
