# map-video-studio

地理・土地の歴史解説動画（`@tochinoriyuu` スタイル）を、企画・脚本・ナレーション・多層GIS地図/3D Earth/歴史資料収集・出典構造化・Remotion レンダリングまで一貫生成するパイプラインです。

## ディレクトリ構成

- `config/pipeline.yaml`: モデル、`agy` CLI、TTS バックエンド（`gemini_tts` Charon / `edge_tts` / `aivisspeech` / `voicevox` / `sapi` / `tone_stub`）、画像/NDL資料取得、GSI多層タイル、動画出力設定
- `docs/style_reference.md`: `@tochinoriyuu` チャンネルの構成・ビジュアル・出典表記リファレンス
- `docs/research_and_upgrade_design.md`: 調査レポート・TTS比較・設計方針
- `docs/google_earth_workflow.md`: Google Earth 風 3D カメラワーク（Remotion 3D + KML 連携）および DEM 地形断面図ガイド
- `prompts/`: 外部化されたプロンプト（`theme.md`, `plan.md`, `script.md`）
- `schemas/`: JSON Schema 定義（`theme`, `plan`, `script`, `timings`, `credits`, `sources`）
- `src/`: Python パイプライン本体（`agy_runner.py`, `run_manager.py`, `stages/`, `assets/`）
- `tts/`: 音声合成抽象インターフェース（`base.py`）と無料/APIバックエンド群（`gemini_tts`, `edge_tts`, `aivisspeech`, `voicevox`, `sapi`, `tone_stub`）
- `remotion/`: Remotion (React + TypeScript) 動画描画エンジン（`Earth3DView`, `TerrainProfileView`, `HistoricalMapCompare`, `DocumentArchiveView`, `MapLayer` 等）
- `runs/<YYYYMMDD>_<theme_slug>/`: 実行ごとの隔離出力フォルダ
  - `01_plan.json` / `02_script.json` / `03_audio/` / `04_assets/` (`images/`, `maps/`, `earth/*.kml`, `credits.json`, `sources.json`, `map_data.json`, `fetch_assets.py`) / `05_timings.json` / `logs/` / `out/video.mp4` / `out/description.txt`

## セットアップ

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
cd remotion
npm install
```

Gemini TTS（`Charon`）を使う場合は環境変数 `GEMINI_API_KEY` を設定します（未設定または無料枠到達時は自動で `edge_tts` にフォールバックします）。

## 使い方

### 1. 全自動実行（テーマ自動選定 〜 8〜20分弱の動画・概要欄出力）
`--theme` を省略すると、`runs/` 配下の過去実行履歴との重複を避けつつ `agy` CLI でテーマ候補5案から1案を選定して全工程を実行します。

```powershell
.venv\Scripts\python.exe pipeline.py all
```

### 2. テーマ・尺・TTSを指定して一貫生成

```powershell
.venv\Scripts\python.exe pipeline.py all --theme "なぜ周りに何もない盆地に31万人？ 旭川の成り立ち" --duration-minutes 12
```

### 3. ステージ単位での個別実行・再実行

```powershell
.venv\Scripts\python.exe pipeline.py theme
.venv\Scripts\python.exe pipeline.py plan --theme "テーマ名"
.venv\Scripts\python.exe pipeline.py script --run-id 20261127_asahikawa
.venv\Scripts\python.exe pipeline.py voice --run-id 20261127_asahikawa --tts-backend edge_tts
.venv\Scripts\python.exe pipeline.py assets --run-id 20261127_asahikawa
.venv\Scripts\python.exe pipeline.py render --run-id 20261127_asahikawa
```

## テスト

```powershell
.venv\Scripts\python.exe -m pytest -v
cd remotion; npm run typecheck
```
