# map-video-studio

YouTube チャンネル **「見えてくる地理」** 向けの地理・土地の歴史解説ドキュメンタリー動画パイプラインです。企画（単一都市深掘り／「〇選」複数都市比較／2都市対比／境界ミステリー）・脚本・音声・多層GIS地図/3D Earth/歴史資料収集・出典構造化・明るいイラスト図解サムネイル・Remotion レンダリングまで一貫生成します。

## ディレクトリ構成

- `config/pipeline.yaml`: モデル、LLM CLI（`llm.backend`: `agy` 既定 / `claude`）、TTS バックエンド（最優先 `aivisspeech` 阿井田 茂 Calm / `gemini_tts` Charon / `edge_tts` / `voicevox` / `sapi` / `tone_stub`）、画像/NDL資料取得、GSI多層タイル、動画出力設定
- `docs/style_reference.md`: `@tochinoriyuu` チャンネルの構成・ビジュアル・出典表記リファレンス
- `docs/research_and_upgrade_design.md`: 調査レポート・TTS比較・設計方針
- `docs/google_earth_workflow.md`: Google Earth 風 3D カメラワーク（Remotion 3D + KML 連携）および DEM 地形断面図ガイド
- `config/pronunciation_dict.yaml`: TTS 読み辞書（字幕は漢字のまま、音声合成にだけ正しい読みを適用。個人追加は `config/pronunciation_dict.local.yaml`）
- `prompts/`: 外部化されたプロンプト（`theme.md`, `plan.md`, `script.md`, `thumbnail.md`）
- `schemas/`: JSON Schema 定義（`theme`, `plan`, `script`, `timings`, `credits`, `sources`）
- `src/`: Python パイプライン本体（`llm_runner.py`（`agy` / `claude` 共通ランナー）, `duration_profile.py`（尺→章数・シーン数・文字数・タイムアウト）, `run_manager.py`, `stages/`, `assets/`）
- `tts/`: 音声合成抽象インターフェース（`base.py`）と無料/APIバックエンド群（`gemini_tts`, `edge_tts`, `aivisspeech`, `voicevox`, `sapi`, `tone_stub`）
- `remotion/`: Remotion (React + TypeScript) 動画描画エンジン（`Earth3DView`, `TerrainProfileView`, `HistoricalMapCompare`, `DocumentArchiveView`, `LiteratureCard`, `MeshAndChart`, `TimelineBand`, `MapLayer` 等）
- `.github/workflows/render.yml`: GitHub Actions によるクラウド Remotion レンダリングワークフロー
- `src/remote_render.py`: 軽量アセット抽出・`render/<run_id>` ブランチ作成・Artifact 取得ヘルパー
- `runs/<YYYYMMDD>_<theme_slug>/`: 実行ごとの隔離出力フォルダ
  - `01_plan.json` / `02_script.json` / `03_audio/` / `04_assets/` (`images/`, `maps/`, `earth/*.kml`, `credits.json`, `sources.json`, `map_data.json`, `fetch_assets.py`) / `05_timings.json` / `06_thumbnail.json`（2〜3案） / `logs/` / `out/video.mp4` / `out/thumbnail.png`（推奨案） / `out/thumbnail_1.png`〜`thumbnail_3.png` / `out/youtube_metadata.json` / `out/description.txt` / `out/youtube_post.txt`

## セットアップ

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
cd remotion
npm install
```

### AivisSpeech（最優先ナレーション TTS）のセットアップ

既定ではローカル高品質音声合成 **AivisSpeech**（`阿井田 茂` `Calm` スタイル / `ACML 1.0` 商用利用可・無料）を最優先で使用します。
ローカルに AivisSpeech または AivisSpeech Engine が未導入の場合は、以下のワンコマンドでエンジン本体と選定モデルを自動セットアップできます（起動中の場合は自動接続、未起動時は自動起動します。未導入環境では `gemini_tts` → `edge_tts` へ自動フォールバックします）：

```powershell
.venv\Scripts\python.exe pipeline.py setup-aivisspeech
```

フォールバックや外部 API で Gemini TTS（`Charon`）等を使う場合は、秘密鍵をコードや Git 追跡ファイルに直接書かず、以下の手順で設定してください。

### ローカル環境での API キー設定（`.env` / `secrets.local.yaml`）

1. テンプレートをコピーして `.env` を作成します（`.env` は `.gitignore` で除外されているため誤コミットされません）：
   ```powershell
   Copy-Item .env.example .env
   ```
2. `.env` を開き、`GEMINI_API_KEY=...` に Google AI Studio の API キーを設定します（未設定または無料枠到達時は自動で `edge_tts` にフォールバックします）。
   - 代替として `config/secrets.local.yaml`（同じく `.gitignore` 対象）に `GEMINI_API_KEY: "..."` の形式で保存しても自動読み込みされます。
   - 既に OS の環境変数で `GEMINI_API_KEY` が設定されている場合は、そちらが優先されます。
3. 念のため `git status` で `.env` が追跡対象に含まれていないことを確認してください。

### GitHub Actions での API キー設定（Secrets）

クラウドレンダリング（`.github/workflows/render.yml`）側で API キーを参照する場合は、GitHub リポジトリの **Settings > Secrets and variables > Actions > New repository secret** から以下を登録してください：

- `GEMINI_API_KEY`（Gemini TTS 用）
- 任意: `FREESOUND_API_KEY`（CC0/CC BY BGM・SE 検索用。未設定時は Wikimedia Commons 及びローカル合成音源を使用）
- 任意: `PEXELS_API_KEY` / `UNSPLASH_ACCESS_KEY`（フリー写真 API 用）

### BGM・効果音（SE）の共通一元管理と音量バランス

- すべてのランでファイルを重複保存せず、プロジェクト共通フォルダ **`assets/audio/`**（`assets/audio/bgm/`, `assets/audio/se/`）に BGM・効果音を一元管理します（各ラン側の `04_assets/credits.json` には参照パスとクレジットのみ記録）。
- **BGMer 等の外部 BGM を使う場合**: ダウンロードした `.mp3` / `.wav` ファイルを `assets/audio/bgm/` に置くだけで全動画から自動優先利用されます（詳細は `assets/audio/README.md`）。
- 効果音は **12種類**（`chapter`, `page_turn`, `zoom`, `map_pan`, `map_reveal`, `chart`, `counter_tick`, `card_pop`, `emphasis`, `document`, `timeline`, `conclusion`）を備え、シーン展開やページめくり・数値強調に合わせて自動再生されます。
- 動画冒頭には約 **1.0秒の導入力間（`tts.intro_lead_in_sec`）** を設けてからナレーションを開始し、BGM 音量・ダッキング・SE 音量は `config/pipeline.yaml` の `assets.audio.mix` で調整できます。

## 使い方

### 1. 全自動実行（テーマ自動選定 〜 8〜18分の動画・概要欄出力）
`--theme` を省略すると、`runs/` 配下の過去実行履歴との重複を避けつつ LLM CLI（既定 `agy`、`--llm-backend claude` で Claude Code）でテーマ候補5案から1案を選定して全工程を実行します。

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
.venv\Scripts\python.exe pipeline.py thumbnail --run-id 20261127_asahikawa
.venv\Scripts\python.exe pipeline.py render --run-id 20261127_asahikawa
```

### 3-2. 長尺（15〜18分）動画の生成
`--duration-minutes`（3〜20分）または `--length`（`short`=6 / `standard`=12 / `long`=16 / `extended`=18 分）で尺を指定します。14分以上は**長尺プロファイル**に切り替わり、章数（6〜7章）・シーン数（約35〜45）・目標ナレーション文字数（分×300字）・各章の具体的事実数・中盤の再フック回数・LLM/レンダリングのタイムアウトが自動計算されます（`src/duration_profile.py`、設定は `config/pipeline.yaml` の `planning`）。水増しではなく「具体事例・資料検証・比較・別解検討」の章追加で尺を満たすよう、プロンプトと品質ゲートが調整されています。GitHub Actions の `render.yml` も長尺向けに `timeout-minutes: 180` と Node のメモリ上限拡張を設定済みです。

```powershell
.venv\Scripts\python.exe pipeline.py all --theme "テーマ名" --length extended
.venv\Scripts\python.exe pipeline.py all --theme "テーマ名" --duration-minutes 16 --remote-render
```

### 3-3. LLM CLI の切り替え（`agy` / `claude`）
テーマ選定・企画・脚本・サムネイル設計の LLM 呼び出しは、`agy`（既定）とローカルの **Claude Code CLI（`claude`）** を切り替えられます。どちらでも JSON 抽出・JSON Schema 検証・品質ゲート・リトライ・`logs/<stage>_<runner>_attempt_<n>.json` への記録は共通です（`src/llm_runner.py`）。

```powershell
# 1回だけ claude を使う
.venv\Scripts\python.exe pipeline.py all --theme "テーマ名" --llm-backend claude
# 個別ステージでも指定可能（--runner は別名）
.venv\Scripts\python.exe pipeline.py script --run-id 20261130_xxx --runner claude
```

常に `claude` を使う場合は `config/pipeline.yaml` の `llm.backend: claude` に変更します。`claude:` セクションで `model`（`opus` / `sonnet` / フルモデルID）、`effort`、`timeout_seconds`、`max_budget_usd` などを調整できます。
- 実行コマンド: `claude -p --output-format json --tools "" --no-session-persistence --disable-slash-commands [--json-schema <inline>] [--model ...]`
- プロンプトは**標準入力**で渡すため、Windows のコマンドライン長制限（約32K文字）に影響されません。JSON Schema はプロンプト末尾にも埋め込み、`claude.max_inline_schema_chars` 以下のスキーマは `--json-schema` でも渡します。
- 事前に `claude` でログイン（または `ANTHROPIC_API_KEY` を設定）しておいてください。

### 3-4. TTS の読み間違い対策（例: 弘前→ひろさき）
字幕は漢字のまま、音声合成に渡すテキストだけに正しい読みを適用します。
1. 共通辞書 `config/pronunciation_dict.yaml`（要注意地名・地理用語・人物を収録。`表記: よみ` を追記するだけで反映。誤置換を防ぐ `not_before` / `no_kanji_before` 等のガード付き）
2. 個人用辞書 `config/pronunciation_dict.local.yaml`（gitignore 済み、同じ書式）
3. 脚本ごとの `02_script.json` → `reading_overrides`（脚本生成時に LLM が難読地名・人名・史料名の読みを出力）

後のものが優先されます。適用結果は `logs/voice_log.json` の `applied_readings` / `tts_text` で確認できます。AivisSpeech では `tts.aivisspeech.pronunciation_strategy` で `substitute`（既定・かな置換）/ `user_dict`（エンジンのユーザー辞書に登録し漢字の文脈を保持）/ `both` を選べます。

### 3-5. サムネイル 2〜3 案の同時生成
`thumbnail` ステージは「地図フォーカス型（`map_focus`）」「イラスト対比型（`illustration_compare`）」「2段バナー型（`hook_banner`）」の最大3案を設計し、`out/thumbnail_1.png`〜`thumbnail_3.png` と推奨案の `out/thumbnail.png` を出力します（案数は `thumbnail.variant_count`）。背景地図の位置・ズームは**サムネイルに描く赤塗り地域・比較拠点・番号ピンの座標から逆算**してフレーミングし、画面外の赤塗りや対象外を指す矢印は自動で検出・除去されます（検証結果は `logs/thumbnail_framing_report.json`）。

### 4. クラウドレンダリング運用（ローカルPC司令塔 ＋ GitHub Actions レンダラー）
ローカルPCのCPU負荷と数十分〜1時間のレンダリング待ちを避けるため、企画〜音声・アセットまでをローカルで生成し、Remotion レンダリングのみを GitHub Actions（`ubuntu-latest`）へ自動オフロードできます（要 Git リモート `origin` 設定・`gh` CLI ログイン済み。一時ブランチは隔離インデックスで `HEAD` から作成するため作業ツリーは切り替えずに実行されますが、未コミットのコード変更をクラウド側へ反映したい場合は先にコミットしてください）。

#### ワンコマンド実行（推奨）
`--remote-render` を付けるだけで、素材生成 → `render/<run_id>` ブランチへの Push → GitHub Actions の完了待機 → `runs/<run_id>/out/` へのダウンロード → 一時ブランチ削除までを一括実行します。

```powershell
.venv\Scripts\python.exe pipeline.py all --remote-render
# テーマ・尺を指定する場合
.venv\Scripts\python.exe pipeline.py all --theme "テーマ名" --duration-minutes 12 --remote-render
```

すでに素材生成済みの run をクラウドレンダリングする場合は、以下を実行します：

```powershell
.venv\Scripts\python.exe pipeline.py render --run-id 20261127_asahikawa --remote-render
```

#### 手動でステップ実行する場合
1. **ローカルで素材生成まで実行（レンダリングはスキップ）**:
   ```powershell
   .venv\Scripts\python.exe pipeline.py all --theme "テーマ名" --skip-render
   ```
2. **軽量入力だけを専用ブランチ `render/<run_id>` にステージング＆Push**:
   ```powershell
   # まずは対象ファイルと容量を確認（--dry-run）
   .venv\Scripts\python.exe pipeline.py prepare-remote --run-id 20261127_asahikawa --dry-run

   # 問題なければ render/<run_id> ブランチへコミット＆Push（自動で render.yml が起動）
   .venv\Scripts\python.exe pipeline.py prepare-remote --run-id 20261127_asahikawa --push
   ```
   - デフォルト（軽量モード）では `01_plan.json`, `02_script.json`, `05_timings.json`, `03_audio/*` のみを Push し、重い地図タイルや画像は GitHub Actions 側で `pipeline.py assets` により再取得します（Git 履歴肥大化を防止）。
   - 手動配置した 3D Earth 動画（`04_assets/earth/*.mp4`）等も含めたい場合は `--include-assets` を付けてください（`out/` や `logs/`、`fetch_assets.py` は自動除外されます）。
   - GitHub Actions の無料枠（月2,000分・Artifact 容量制限）に配慮し、`render.yml` の既定値は `crf=22`, `concurrency=2`, `retention-days=7` としています。
3. **完了後にローカルへ動画・概要欄を取得**:
   ```powershell
   # GitHub CLI (gh) を使って Artifact から runs/<run_id>/out/ へ取得
   .venv\Scripts\python.exe pipeline.py fetch-render --run-id 20261127_asahikawa
   ```
   取得後は不要になったリモートの一時ブランチ（`render/<run_id>`）を削除するとリポジトリを綺麗に保てます：
   ```powershell
   git push origin --delete render/20261127_asahikawa
   git branch -D render/20261127_asahikawa
   ```

## 主なビジュアル表現（図解・グラフ・文献解説）

- **テレビ教養番組レベルの高度地図表現**:
  - `map_coastline_glow` (`CoastlineGlowMap`): 暗い衛星画像上の二重発光海岸線・広域ハイライト
  - `map_vector_compare` (`VectorCompareMap`): コーラル二重縁取り領域＋白縁赤ベクトル矢印＋引き出し線ラベル
  - `map_hydrology` (`HydrologicalMap`): 陰影起伏図＋OSM/国土地理院の実座標トレース精密水系＋分水路強調帯＋縦アクセントバー統計カード
  - `map_choropleth` (`ChoroplethRankingMap`): 47都道府県コロプレス階級区分図＋沖縄インセット＋左右整列コールアウト
  - `map_night_lights` (`NightLightMap`): NASA VIIRS Black Marble・国勢調査都市人口データに基づく暗背景×暖色光点の夜景ビジュアル＋地域比較数値・定義注記・イメージ注記自動表示
- **YouTube サムネイル自動生成 (`ThumbnailComposition` / `thumbnail` ステージ)**:
  - **明るい色別標高図・地図＋イラストベース（`illustrated_map` / `illustrated_compare`）をデフォルト最優先**とし、対象地域の赤塗り強調・太い路線/水路・太い黄色矢印・建物/港/新幹線イラストや比較タグ（`¥？`, `7選`等）＋外向き黒縁取り（`paint-order="stroke fill"` + `Noto Sans JP Black`）で `1280×720` PNG を自動書き出し。
- **YouTube 投稿用メタデータ構造化出力 (`out/youtube_metadata.json` / `out/description.txt` / `out/youtube_post.txt`)**:
  - クリックされやすいタイトル＆候補3案、実測タイムスタンプ目次（`00:00` 起点）、厳選した5〜10個の検索タグ＆3〜4個のハッシュタグ、AI支援・合成音声利用の簡潔注記、厳選した主要出典、項目別（声・地図・写真・資料画像・イラスト・サムネイル）クレジットを YouTube Data API v3 連携可能な JSON（`schemas/youtube_metadata.schema.json`）およびコピペ用テキストで自動出力。
- **ポップ＆視認性の高い日本語タイポグラフィ (`@fontsource`)**: `M PLUS Rounded 1c` / `Zen Maru Gothic` / `Dela Gothic One` / `Noto Sans JP` を同梱。
- **横軸タイムライン年表 (`TimelineBand`)**: 中央矢印軸上に重要年と簡潔ラベルを配置し、箇条書きを排除した年表を表示。
- **統計グラフ・地図比較 (`MeshAndChart`)**: 明色カード縦棒グラフ（`bar`：0人起点注記・破線棒・変換点注釈対応）、時系列イベントフラッグ付き推移グラフ（`line`）、地図上のハイライト地域と連動する右下横棒比較（`map_bar`）、横棒ランキング（`horizontal_bar`）、メッシュ表示（`mesh`）。
- **文献・史料解説カード (`LiteratureCard` / `literature_quote`)**: 一次史料・自治体史・統計資料の抜粋文、重要語句ハイライト、解説の焦点、画面右下の出典表記を `04_assets/sources.json`・概要欄と連動して描画。

## テスト

```powershell
.venv\Scripts\python.exe -m pytest -v
cd remotion; npm run typecheck
```
