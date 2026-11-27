# map-video-studio

地理・土地の歴史解説動画（`@tochinoriyuu` スタイル）を、企画・脚本・ナレーション・地図/統計/フリー画像収集・Remotion レンダリングまで一貫生成するパイプラインです。

## ディレクトリ構成

- `config/pipeline.yaml`: モデル、`agy` CLI、TTS バックエンド、画像取得、動画出力解像度・FPS 等の設定
- `docs/style_reference.md`: `@tochinoriyuu` チャンネルの構成・ビジュアル・テロップ分析リファレンス
- `prompts/`: 外部化されたプロンプト（`theme.md`, `plan.md`, `script.md`）
- `schemas/`: JSON Schema 定義（`theme`, `plan`, `script`, `timings`, `credits`）
- `src/`: Python パイプライン本体（`agy_runner.py`, `run_manager.py`, `stages/`, `assets/`）
- `tts/`: 音声合成抽象インターフェース（`base.py`）と無料バックエンド群（`edge_tts`, `voicevox`, `sapi`, `tone_stub`）
- `remotion/`: Remotion (React + TypeScript) 動画描画エンジン
- `runs/<YYYYMMDD>_<theme_slug>/`: 実行ごとの隔離出力フォルダ
  - `01_plan.json` / `02_script.json` / `03_audio/` / `04_assets/` (`images/`, `credits.json`, `map_data.json`, `fetch_assets.py`) / `05_timings.json` / `logs/` / `out/video.mp4`

## セットアップ

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
cd remotion
npm install
```

## 使い方

### 1. 全自動実行（テーマ自動選定 〜 動画出力）
`--theme` を省略すると、`runs/` 配下の過去実行履歴との重複を避けつつ `agy` CLI でテーマ候補5案から1案を選定して全工程を実行します。

```powershell
.venv\Scripts\python.exe pipeline.py all
```

### 2. テーマを指定して一貫生成

```powershell
.venv\Scripts\python.exe pipeline.py all --theme "なぜ周りに何もない盆地に31万人？ 旭川の成り立ち"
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
