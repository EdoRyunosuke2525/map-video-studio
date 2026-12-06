# map-video-studio

YouTube チャンネル **「見えてくる地理」** 向けの地理・土地の歴史解説ドキュメンタリー動画パイプラインです。企画（単一都市深掘り／「〇選」複数都市比較／2都市対比／境界ミステリー）・脚本・音声・多層GIS地図/3D Earth/歴史資料収集・出典構造化・明るいイラスト図解サムネイル・Remotion レンダリングまで一貫生成します。

## ディレクトリ構成

- `config/pipeline.yaml`: モデル、LLM CLI（`llm.backend`: `agy` 既定 / `claude`）、TTS バックエンド（最優先 `aivisspeech` 阿井田 茂 Calm / `gemini_tts` Charon / `edge_tts` / `voicevox` / `sapi` / `tone_stub`）、画像/NDL資料取得、GSI多層タイル、動画出力設定
- `docs/style_reference.md`: `@tochinoriyuu` チャンネルの構成・ビジュアル・出典表記リファレンス
- `docs/research_and_upgrade_design.md`: 調査レポート・TTS比較・設計方針
- `docs/google_earth_workflow.md`: Google Earth 風 3D カメラワーク（Remotion 3D + KML 連携）および DEM 地形断面図ガイド
- `docs/youtube_studio_workflow.md` / `.agents/skills/youtube-studio-ops/SKILL.md`: YouTube Studio ブラウザ運用（6:00/18:00 予約最適化・Shorts 関連動画・終了画面・情報カード）ガイド & スキル
- `config/pronunciation_dict.yaml`: TTS 読み辞書（字幕は漢字のまま、音声合成にだけ正しい読みを適用。個人追加は `config/pronunciation_dict.local.yaml`）
- `prompts/`: 外部化されたプロンプト（`theme.md`, `plan.md`, `script.md`, `thumbnail.md`, `shorts.md`）
- `schemas/`: JSON Schema 定義（`theme`, `plan`, `script`, `timings`, `credits`, `sources`, `thumbnail(_variants)`, `youtube_metadata`, `shorts`, `short_metadata`）
- `src/`: Python パイプライン本体（`llm_runner.py`（`agy` / `claude` 共通ランナー）, `duration_profile.py`（尺→章数・シーン数・文字数・タイムアウト）, `run_manager.py`, `stages/`, `assets/`）
- `tts/`: 音声合成抽象インターフェース（`base.py`）と無料/APIバックエンド群（`gemini_tts`, `edge_tts`, `aivisspeech`, `voicevox`, `sapi`, `tone_stub`）
- `remotion/`: Remotion (React + TypeScript) 動画描画エンジン（`Earth3DView`, `TerrainProfileView`, `HistoricalMapCompare`, `DocumentArchiveView`, `LiteratureCard`, `MeshAndChart`, `TimelineBand`, `MapLayer` 等）
- `.github/workflows/render.yml`: GitHub Actions によるクラウド Remotion レンダリングワークフロー
- `src/remote_render.py`: 軽量アセット抽出・`render/<run_id>` ブランチ作成・Artifact 取得ヘルパー
- `src/stages/upload_stage.py` / `src/youtube_*.py`: YouTube Data API v3 アップロード（既定は本編限定公開／予約投稿モード・スケジュール計算・台帳・OAuth/再開可能アップロード）
- `secrets/`（gitignore）: YouTube OAuth クライアント `youtube_client_secret.json` とトークン `youtube_token.json`
- `runs/<YYYYMMDD>_<theme_slug>/`: 実行ごとの隔離出力フォルダ
  - `01_plan.json` / `02_script.json` / `03_audio/` / `04_assets/` (`images/`, `maps/`, `earth/*.kml`, `credits.json`, `sources.json`, `map_data.json`, `fetch_assets.py`) / `05_timings.json` / `06_thumbnail.json`（2〜3案＋タイトル候補） / `logs/`（`llm_usage.jsonl` 含む） / `out/video.mp4` / `out/thumbnail.png`（推奨案） / `out/thumbnail_1.png`〜`thumbnail_3.png` / `out/youtube_metadata.json` / `out/description.txt` / `out/youtube_post.txt`
  - `publish_ledger.json`: YouTube アップロード台帳（本編/Shorts の videoId・予約時刻・関連動画連携状態。二重投稿防止）
  - Shorts: `07_shorts/shorts.json`（全本数の設計）, `07_shorts/<short_id>/audio/seg_NN.wav`, `07_shorts/<short_id>/timeline.json` → 成果物は `out/shorts/<short_id>/video.mp4`（1080×1920）/ `thumbnail.png`（縦型カバー）/ `youtube_metadata.json` / `youtube_post.txt`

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

#### 動画ジャンルを指定してテーマを自動選定（`--genre` / 別名 `--format`）
テーマは任せつつ「〜はなぜ？系」「〜〇選系」などの**形式だけ**を指定できます。候補5案はすべてそのジャンルに合致するものだけになり（Python 側でも `format_type` × `hook_angle` × タイトル型 × 地名数を検証し、外れた案は不合格・選定対象外）、未指定時は従来どおり履歴のジャンル内訳を見て自動でバランスを取ります。

| `--genre` | 日本語の別名（例） | 内容 | 主な形式 |
| --- | --- | --- | --- |
| `why_paradox` | なぜ / 深掘り / 逆説 | 「なぜ〜に〇万人？」単一都市・極限立地の深掘り | `single_deep_dive` |
| `ranking_list` | 〇選 / 選 / ランキング | 同じ物差しで5〜7都市を比較し共通法則を回収 | `multi_city_list` |
| `versus` | vs / 比較 / 対決 | A vs B、2都市・2地域の明暗と分岐点 | `versus_compare` |
| `border_mystery` | 境界 / 県境 / 飛び地 | 不自然な県境・飛び地を旧河道・古地図で解く | `boundary_mystery` |
| `rise_and_fall` | 逆転 / 衰退 / 日本一 | かつての県内一・日本一の転落と転機 | `single_deep_dive` / `versus_compare` |
| `infrastructure_fork` | 交通 / 鉄道 / 新幹線 / 港 | 鉄道・港・道路がなぜそこを通った／通らなかったか | 単一・対比・〇選 |
| `hidden_terrain` | 地形 / 暗渠 / 消えた / 干拓 | 足元の旧河道・谷埋め盛土・消えた湖 | `single_deep_dive` / `multi_city_list` |

```powershell
.venv\Scripts\python.exe pipeline.py all --genre ranking_list
.venv\Scripts\python.exe pipeline.py theme --genre 飛び地
.venv\Scripts\python.exe pipeline.py --list-genres
```
ジャンル定義（別名・形式・切り口・タイトル型・地名数・構成の型）は `config/pipeline.yaml` の `theme_genres` にあり、追加・調整はコード変更なしで行えます。選ばれたジャンルは `logs/theme_selection.json` / `run_meta.json` に記録され、企画（plan）にも「構成の型」として渡ります。

### 2. テーマ・尺・TTSを指定して一貫生成

```powershell
.venv\Scripts\python.exe pipeline.py all --theme "なぜ周りに何もない盆地に31万人？ 旭川の成り立ち" --duration-minutes 12
```

`--theme` を日本語で直接指定しても、`run_id` は**内容が一目で分かる ASCII 名**になります（LLM 呼び出しなし。`src/theme_slug.py` が `config/slug_dictionary.yaml` の地名ローマ字・地理キーワード・都道府県の英語名から生成）。同じテーマを続けて実行すると `-2`, `-3` が付き、`--slug` で任意の名前も指定できます。

| `--theme` | `run_id`（例） |
| --- | --- |
| 仙台一極集中 | `20261202_sendai-concentration` |
| 長野 vs 松本 | `20261202_nagano-vs-matsumoto` |
| なぜ駅が1つもない？ 14万人の街5選 | `20261202_no-station-towns-5` |
| 東京の暮らしやすい路線5選 | `20261202_tokyo-livable-rail-lines-5` |
| 熊本・阿蘇地下水 | `20261202_kumamoto-aso-groundwater` |

（従来は `20261201_5-1ad0a6` / `theme-3b62f5` のようなハッシュ名になっていました。新しい地名やキーワードは `config/slug_dictionary.yaml` に追記するだけで反映されます。）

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
- プロンプトは**標準入力**で渡すため、Windows のコマンドライン長制限（約32K文字）に影響されません。`claude.max_inline_schema_chars` 以下のスキーマは注釈を除いたスリム版を `--json-schema`（構造化出力のツール定義）**だけ**で渡し、プロンプトへの二重埋め込みはしません（超える場合のみプロンプトに埋め込み。`claude.embed_schema_in_prompt: true` で従来動作）。
- 事前に `claude` でログイン（または `ANTHROPIC_API_KEY` を設定）しておいてください。

### 3-4. TTS の読み間違い対策（例: 弘前→ひろさき）
字幕は漢字のまま、音声合成に渡すテキストだけに正しい読みを適用します。
1. 共通辞書 `config/pronunciation_dict.yaml`（要注意地名・地理用語・人物を収録。`表記: よみ` を追記するだけで反映。誤置換を防ぐ `not_before` / `no_kanji_before` 等のガード付き）
2. 個人用辞書 `config/pronunciation_dict.local.yaml`（gitignore 済み、同じ書式）
3. 脚本ごとの `02_script.json` → `reading_overrides`（脚本生成時に LLM が難読地名・人名・史料名の読みを出力）

読みの確認: AivisSpeech Engine を起動した状態で次を実行すると、エンジンに渡す文と実際の読み（カタカナ）が1文ずつ `runs/<id>/logs/tts_readings.tsv` に出力されます。誤読だけを辞書に登録してください（正しく読める語までかなにすると、直後の助詞「は」が「ハ」になる等の副作用があります）。

```powershell
.venv\Scripts\python.exe scripts/check_readings.py --run-id 20261128_matsuyama-vs-takamatsu-shikoku
```

四国回で指摘された誤読（松山駅→ソンサンエキ、松山市駅→マツヤマイチエキ、15万石→マンゼキ、大坂→ダイサカ、塩田→シオタ、DID→ディド、41.8万人→ハチバンニン 等）はこの方法で特定し、辞書と `tts/text_normalize.py` で修正済みです。

後のものが優先されます。適用結果は `logs/voice_log.json` の `applied_readings` / `tts_text` で確認できます。AivisSpeech では `tts.aivisspeech.pronunciation_strategy` で `substitute`（既定・かな置換）/ `user_dict`（エンジンのユーザー辞書に登録し漢字の文脈を保持）/ `both` を選べます。

### 3-5. サムネイル 3 案（テイスト別）の同時生成と CTR 自動選定
`thumbnail` ステージは構図・配色・訴求軸がはっきり異なる3案を作り、`out/thumbnail_1.png`〜`thumbnail_3.png` をレンダリングしたうえで **CTR スコアが最も高い案を `out/thumbnail.png`（＝YouTube にアップロードされる画像）に確定**します。

| 案 | `concept` | 見た目 | 訴求軸 |
| --- | --- | --- | --- |
| 1 | `map_focus` | 明るい色別標高図＋赤塗り／番号ピン、黄赤の縁取り文字 | 場所の不思議さ（どこ？） |
| 2 | `illustration_compare` | 左に数値カード（14.2万人／駅0 等）＋右に淡い地図、シアン×黄 | 数字・構造の差 |
| 3 | `hook_banner` | 暗いデュオトーン地図＋白帯/赤帯の2段バナー、金×白 | 意外性・問い |

- **背景のタイル切れを根絶**（`src/assets/thumbnail_backdrop.py`）: 低ズームでは色別標高図タイルが日本周辺にしか無く、欠けたタイルが濃紺の帯（「海が途中で切れる」）になっていました。背景は連続した海のグラデーション＋日本の陸地マスク＋標高タイルで合成し、タイルが欠ける場合は標高を陸地だけに使うため、直線のタイル境界が海に出ません。描画後の画像は `detect_backdrop_defects`（端の単色帯・長い直線の色段差を検出）で自動検査します。
- **離れた2都市の比較は左右分割**（`thumbnail.split_compare`）: 大阪と横浜のように 200km 以上離れた2都市を1枚の地図に入れると、どちらも小さなピンになり間の山地ばかりが映ります。この場合は左右2枚のパネル（それぞれ都市ズームの地図＋市域の赤／青塗り）を斜めの境界線と「VS」バッジでつなぎ、下部に「横浜市 378万人」の大きなタグを置きます。両パネルは同じ縮尺なので、市域の広さの違いもそのまま見えます。
- **動画の 3D 地図も2都市を収める**: `earth_3d` シーンの中心が2都市の中間（大阪＋横浜→愛知）になり、どちらも映らない問題を修正。マーカー・強調市域がカメラ移動中ずっと画面内に入るよう、中心とズーム（最小 `gsi.earth_3d_min_zoom`）を自動調整します。
- **沖縄など遠隔地のインセット**（`plan_inset_framing`）: 対象都市が離れた複数の群（例: 沖縄3市＋関東2市）に分かれ、全部を1枚に入れるとズームが2段以上下がる場合は、主要な群を読めるズーム（例: z5→z9〜10）で大きく見せ、残りを右下の枠付き小窓（ラベル「沖縄」「関東」等）に拡大表示します。
- **文字と地図の衝突防止**: 見出しブロックは y≈445（1920×1080 換算）まで占めるため、地図の安全領域を `thumbnail.safe_area.y0: 470` に修正（旧 300 ではピン①②や「神栖市」が見出しの下に潜っていた）。ピンのラベルは見出し・インセット・他ラベルを避けて配置し、インセット内のピンのラベルは枠内に収めます。見出しと同じ語のバッジ（「14万人の街5選」＋「5選」）は自動で非表示、意味の薄い右上の◎エンブレムは廃止しました。
- **実測で勝った4点セット**（[docs/hit_analysis.md](docs/hit_analysis.md)、松山vs高松で CTR 9.5%）: 概念バッジ（「人口逆転」）＋両者の見出し（「なぜ高松より松山が」）＋**差の数字**に強調語（「**9.4万人**も多い謎」）＋大きな「？」。`hit_formula` が欠けた要素ごとに減点し、`promise_kept` が**サムネの数字が冒頭（最初の2シーン）のナレーションで読まれない案**を減点します（「9.4万人」↔「約9万4千人」のような表記ゆれも照合）。versus の `map_focus` 案は明るい標高図＋2都市の実座標にサイズ差のある建物（`compare_buildings`）が勝ち構図です。
- **CTR スコア**（`src/assets/thumbnail_ctr.py`、0〜100）＝ コピー規則 45%（スマホで読める文字数・数字・地名・問い/落差・ジャンル適合・誇張語なし・バッジ重複なし・タイトル丸写しなし・上の4点セット・冒頭での数字回収）＋ 実レンダリング品質 40%（タイル帯/継ぎ目・枠外/欠けた被写体・情報密度・海だらけの引き画）＋ LLM 自己評価 15%（同じ呼び出しで出す `ctr_estimate`、追加の LLM 呼び出しなし）。各案のスコアと理由は `06_thumbnail.json`（`variants[].ctr`, `ctr_selection`）、`logs/thumbnail_framing_report.json`、`out/youtube_post.txt` に記録され、アップロード時は `recommended_index` の `thumbnail_<n>.png` を送信して台帳に `thumbnail_file` / `thumbnail_ctr_score` を残します。
- **既存ランの作り直し**:
```powershell
# 既存の 06_thumbnail.json を新レイアウト（タイル補完・インセット・テイスト別・CTR 再採点）で描き直す（LLM なし）
.venv\Scripts\python.exe pipeline.py thumbnail --run-id 20261201_zero-station-big-cities-5 --render-only
# LLM に新基準の3案＋タイトル候補を作り直させる
.venv\Scripts\python.exe pipeline.py thumbnail --run-id 20261201_zero-station-big-cities-5 --regenerate
```

#### 都道府県境・市町村境の線（境界が主題の動画）
県境・飛び地・「4県が接する」・隣接市町村の対比など**境界そのものが証拠になるテーマ**では、サムネイル地図に行政界の線と県名・市町村名ラベルを自動で重ねます（例: 渡良瀬遊水地＝埼玉・群馬・栃木・茨城の4県境が赤塗り地域に収束）。
- 06_thumbnail.json の各案に `boundary_overlay`（`mode`: `on`/`off`/`auto`、`level`: `prefecture`/`municipality`/`both`、`emphasize`: 強調する県・市町村、`line_style`: `white_casing_dark_dash`（既定）/`white_casing_dark_solid`/`white_casing_red_dash`、`show_labels`, `label_names`）。LLM が指定しない場合はテーマ文（県境・飛び地・合併・「〇県」）と `format_type` から自動判定し、境界が主題でない動画では描画しません（過密防止）。
- 線は国土数値情報（N03 行政区域、`runs/.vector_cache/n03/` に県単位キャッシュ）からサムネイル自身のフレーミングで投影・クリップし、県ごとの簡略化差は近接判定で1本に統合、海岸線は除外します（オフライン時は Natural Earth の県境で代替）。
- レイヤー順: 地図タイル → 境界線（白い太縁＋濃紺破線） → 赤塗り・矢印 → 県名ラベル（見出し帯・赤塗り・他ラベルを避けて配置） → タイトル文字。出典表記に「行政区域: 国土数値情報」を自動追記します。

### 3-6. YouTube タイトルの CTR 最適化
タイトルはサムネイル設計と**同じ1回の LLM 呼び出し**で 3〜5 案（`question` 疑問型 / `number_gap` 数字ギャップ型 / `contrast` 対比型 / `list` 〇選型 / `reveal` 種明かし予告型）を生成し、`src/assets/title_optimizer.py` が次の基準でスコアリングして推奨タイトルを選びます。
- スマホ一覧で切れない**冒頭28文字に数字・問い・対比・地名**があるか、全体 28〜52 文字か
- サムネイル文言（`top_hook`/`bottom_impact`）の**丸写しを減点**（サムネ＝視覚的な疑問、タイトル＝数字・地名・謎の輪郭で補完）
- 「衝撃」「ヤバい」「誰も知らない」等の誇張語・他チャンネル名は大幅減点
- **ジャンル別の勝ちパターン**（`GENRE_HEAD_RULES`）: 冒頭28字に `why_paradox`＝なぜ＋逆説、`ranking_list`＝〇選、`versus`＝A vs B／明暗、`border_mystery`＝県境・飛び地、`rise_and_fall`＝かつての栄光と転落、`infrastructure_fork`＝駅・新幹線・港、`hidden_terrain`＝足元の地形 があるかを加点（ジャンルは企画の `format_type` から推定）
- **最初の10字**に地名・数字・問いがない、「〜について」「徹底解説」「〜の歴史」などの説明調、【】・！？などの記号の多用を減点。サムネイルが見せない2つ目の事実（別の数字・地名）をタイトル前半で補うと加点
- **実測の勝ち構文「常識の肩書き＋逆転」を加点**（`status_reversal`）: 「なぜ四国の玄関口・高松より松山の方が人口が多い？」（CTR 9.5%）のように、玄関口・県庁所在地・日本一・第2の都市などの地位と、それを裏切る「〜より〜の方が／なのに／抜かれた」を冒頭32字に置く案。サムネの強調数字（差）をタイトル冒頭で繰り返す案は減点（サムネ＝差の数字、タイトル＝肩書きと両者の実数）。どの企画にも付く汎用の締め（「標高図と古地図で解く街の謎」）は減点
- **地名判定の修正**: 「愛媛県松山市・香川県高松市」から「松山」「高松」も地名として扱います（旧判定は県名付きの「愛媛県松山」でしか照合できず、実際にヒットしたタイトルを「地名がない」と3位に落とし、汎用テンプレを推奨していました）
`out/youtube_metadata.json` の `title_candidates` と `title_analysis`（型・スコア・スマホ表示の先頭28文字・狙い）、`out/youtube_post.txt` に一覧されます。

### 3-7. YouTube Shorts（縦型 1〜2 本）の自動生成
長尺の企画・脚本・アセット・読み辞書を流用し、本編へ誘導する Shorts（1080×1920、約35〜55秒）を生成します。
- **1本＝1つの驚き**: 1本目は冒頭の最大の謎、2本目は中盤の意外な事実・比較など、切り口とシーンが重ならない 1〜2 本を**1回の LLM 呼び出し**でまとめて設計（`07_shorts/shorts.json`）。
- 冒頭1〜2秒のフック見出し、`tts/pronunciation.py` の読み辞書＋`reading_overrides` を適用したテンポの良いナレーション、上下・右側の Shorts UI を避けたセーフエリア（見出し → 本編シーンの地図/図版パネル → 数字ピル → 大きな字幕）、ラストの「続きは本編で」カード。
- `out/shorts/<short_id>/` に動画・縦型カバー画像・`youtube_metadata.json`（`#Shorts` 付きタイトル、本編への導線、主な出典・クレジット簡潔版）・`youtube_post.txt` を出力します。

```powershell
# 既存ラン（01_plan.json / 02_script.json がある run）から Shorts だけを生成
.venv\Scripts\python.exe pipeline.py shorts --run-id 20261201_watarase-river-border-mystery --count 2 --llm-backend claude
# クラウドでレンダリング（設計・ナレーションはローカル、描画のみ GitHub Actions → out/shorts/ へ自動ダウンロード）
.venv\Scripts\python.exe pipeline.py shorts --run-id 20261201_watarase-river-border-mystery --remote-render
# 全自動実行では既定で Shorts も生成（shorts.enabled）。--no-shorts で無効化、--shorts-count 1 で1本
.venv\Scripts\python.exe pipeline.py all --remote-render --shorts-count 1
```
既存の設計を作り直す場合は `--regenerate`、描画だけやり直す場合は `--render-only` を付けます。設定は `config/pipeline.yaml` の `shorts:`（秒数・文字数予算・TTS 速度・BGM 音量・ハッシュタグ）。

### 3-8. AI 使用量（トークン・呼び出し回数）の最適化
- **スタイルガイドはステージ別抜粋**（`prompts.style_sections`）: 全文 ≈10K 字 → テーマ ≈4K / サムネ ≈1.5K 字。`full` で全文に戻せます。
- **前段 JSON はダイジェスト/ミニファイ**: サムネイルは企画の要約（≈2K 字、従来は整形済み全文 ≈15K 字）、脚本は minify した企画 JSON、Shorts はシーン要約（ナレーション冒頭150字）だけを渡します。
- **JSON Schema は1回だけ**: `claude` は `--json-schema`（注釈除去・`$ref` 展開済みスリム版）のみ、`agy` も `logs/<stage>.schema.min.json` のスリム版を渡します。
- **リトライ削減**: 機械的に直せる不備（`reading_overrides` 欠落、図解吹き出し4件以上、海岸線ルートの誤指定、範囲外マーカー等）は `autofix` で修正してから検証し、高価な脚本（Opus）の再生成を回避。リトライ時の修正指示はプロンプト末尾に追記し、重複を除いて最大25件に圧縮（プロンプト前方一致でキャッシュが効く）。
- **モデル配分**: 脚本のみ Opus、テーマ/企画/サムネ/Shorts は Sonnet（`claude.stage_overrides`、`agy.stage_overrides` も同形式で指定可）。Shorts 1〜2 本は1回の呼び出し、タイトル案はサムネイル呼び出しに同梱（追加呼び出しゼロ）。
- **脚本の出力トークン削減（コンパクト出力契約）**: 最も高価な脚本呼び出し（Opus の出力）で、判断の要らないフィールドを LLM に書かせません。スキーマの `x-llm-optional`（LLM へ渡すスキーマでだけ必須を外す）＋ `src/script_compaction.py` の自動補完で、`02_script.json` の形式は従来と完全に同じです。
  - `subtitle_lines` はナレーションの句読点・助詞から 14〜26 字で決定論的に生成
  - 出典は企画の `primary_sources` を番号付きカタログ（URL・メモなし）で渡し、シーンは `source_ids: [0, 2]` で参照 → `source_refs` を自動展開
  - `map_credit` は `map_style` から自動、`show_chapter_card` / `chapter_subtitle` は章頭から自動、未使用の空プレースホルダ（`counter` / `chart_data` / `document_meta` / `timeline_events` / 画像クエリ等）は省略可
  - 脚本プロンプトのスタイルガイド抜粋から描画専用部分（配色・フォント・コンポーネント一覧）を除外（`4:脱スライド` のみ）
  - 実測（既存 12 ランの平均、同一推定器）: **脚本の出力 ≈22.5K → ≈16.0K トークン（−29%）**、脚本の入力（プロンプト＋スキーマ）≈22.1K → ≈21.3K（−3%、AVD ルール追加後でも減少）
- **使用量の確認**: 各呼び出しの入出力トークン・コストは `logs/llm_usage.jsonl` に記録され、次で集計できます。
```powershell
.venv\Scripts\python.exe pipeline.py llm-usage --run-id 20261201_watarase-river-border-mystery
```

### 3-8b. ナレーション音声の自然さ（TTS）
実際の AivisSpeech 出力を `tts/audio_metrics.py`（話速・無音・ピーク・クリップ・語尾切れ・音量差）で計測しながら調整しています。

| 項目 | 変更前 | 変更後 |
| --- | --- | --- |
| 話速（ポーズ込み） | 約336字/分（早口） | 約308字/分（`speed_scale` 0.96→0.86） |
| ピーク／クリップ | 0.0 dBFS・各シーンで音割れ | −2 dBFS 前後・0 |
| シーン間の音量差 | 0.65 dB | 0.03 dB（話声 −16.5 dBFS に統一） |
| 語尾切れ | 0 | 0（無音トリムは余白 220ms を残す） |

- **1本の動画で声が変わらない**: 並列実行時に別プロセスが共有の AivisSpeech Engine を終了させ（`ConnectionResetError`）、Gemini（クォータ切れ）→ Edge と途中で3種類の声に切り替わる事故が過去7本で起きていました。エンジンは終了させず（`keep_engine_running`）、接続断は再起動・再試行（`engine_retries`）してから初めてフォールバックし、それでも混在した場合は最終的な音声エンジンで全シーンを合成し直します（`tts.single_voice_per_video`）。
- **読み上げ前処理**（字幕は元のまま、`tts/text_normalize.py`）: `-2m`→「マイナス2メートル」（従来はマイナスが消えていた）、`東京〜横浜`→「東京から横浜」、`——`/`……`/`（）`→自然な間、`vs`→「たい」。文末記号（。？！）は変えないので字幕同期は崩れません。
- **間（ポーズ）の設計**（`tts.prosody`）: 文の間 400ms、問いの後 640ms、短い断定文の後 480ms、`aha_reveal`/`twist` では答えの一文の直前に 760ms の溜め、シーン末の余白は `story_beat` 別（問いかけ 1.1 秒、種明かし 0.95 秒など、`tts.beat_padding_sec`）。読点の間は `pause_length_scale` 1.15、抑揚 1.08・緩急 1.08。
- **仕上げ**（`tts.finish`）: 文ごとのつなぎ目に 8ms のフェード（クリックノイズ防止）、シーン単位で同じゲインをかけて話声を −16.5 dBFS に揃え、ソフトリミッターで −1.5 dBFS を超えないようにします。BGM のダッキング量（`bgm_ducked_volume` 0.105）も合わせて調整済みです。

### 3-9. 脚本の品質ルール（未確認の告知を削る・視聴維持率）
- **「〜は、この動画では確かめられていません」等を読み上げない**: 事実を捏造しない原則は維持したまま、確認できない論点は「断定しない」ではなく「語らない」に変更（`docs/style_reference.md` / `prompts/plan.md` / `prompts/script.md`）。企画の `epistemic_caveats` は「台本で言及しない論点」のメモ扱い。
- **自動修正＋品質ゲート**: `autofix_script` が「この動画では〜確かめられていません」型のメタ免責文を必ず削除し、その他の「確認できません／見方が分かれる」系は動画全体で `planning.max_unverified_sentences`（既定 1）文まで残して削除（字幕も再生成）。それでも残る場合だけゲートで再生成。
- **最後まで見てしまう構成**: 冒頭30秒以内に「最後まで見ると何が分かるか」を約束して `aha_reveal` で回収、「常識的な予想→データでの裏切り→地図上の決定的証拠→人の判断のドラマ→今の街の痕跡」のうねり、画面の変化を一緒に覗き込む語り（指差し・タメ・短い断定・身近な比喩）。〇選は後半ほど意外な順に並べ、都市ごとに入り方を変え（章カードがあるので「第N選は〜」で始めない）、最後に全都市の共通法則を回収します。過去の〇選6本はすべて同じ書き出しの繰り返しだったため、`validate_list_variety` が同様の書き出しを検出して `run_meta.json` の `script_warnings` に記録します（再生成はしない＝コスト増なし）。
- **冒頭60秒の予算（実測の初期ドロップ対策）**: 松山vs高松は1:00以降の維持率が最後まで約40%で水平でしたが、0:00〜1:00で離脱が集中（導入84秒・3シーン・統計の定義3つ・答えの列挙）。全24ランの導入が58〜88秒だった原因は1シーンの最低文字数が導入にも効いていたことなので、導入を独立予算にしました（`planning.opening`: cold open 16秒≈80字・導入50秒≈250字・3〜4シーン・1シーン20秒≈100字。尺の9%を上限）。プロンプトに数値で渡し、`validate_opening_pace` が超過・答えの列挙・同じ visual の連続を `run_meta.json` の `script_warnings` に記録します（`planning.opening.enforce_gate: true` で再生成ゲート化、既定はコストを抑えて警告のみ）。
- **章末オープンループ**: ヒットは本編章末の4/5を `bridge_question` の疑問文で終えていました（他ランは約45%）。プロンプトで必須化し、`validate_open_loops` が比率（`open_loop_min_ratio` 既定0.6）を検査、`autofix_script` が「〜でしょうか。」を「〜でしょうか？」に直して焼き込み字幕に「？」を出します（字幕オフ視聴71%）。企画の `bridge_question` も autofix で「？」終わりに揃えます。
- **AVD（平均視聴時間）向けの台本ルール**: 冒頭30〜45秒で「答えの輪郭の先出し・画面で見える違和感・身近な比較」により自分事化、章ごとに「仮説が崩れる→新しい地図/史料→さらに深い謎」の階段状展開で小さな答えを渡す、論文調の接続詞と要約の言い直しを禁止して数字の落差と地図の変化を言葉で指差す、まとめは要約の重複を削って最後の1文まで新しい発見で締める。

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
   - Shorts を含める場合は `07_shorts/`（設計・ナレーション音声・タイムライン）もステージングされ、`render_request.json`（`main` / `shorts` / `all`）でワークフローの描画対象が決まります（手動起動時は `render_target` 入力）。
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

### 5. YouTube 自動アップロード（既定は限定公開・予約投稿も可・本編との紐づけ）
YouTube Data API v3（`videos.insert` の再開可能アップロード＋`thumbnails.set`）で、長尺本編と Shorts をアップロードします（実装: `src/stages/upload_stage.py`, `src/youtube_schedule.py`, `src/youtube_ledger.py`, `src/youtube_client.py`）。

**既定の挙動：長尺本編は「限定公開（`unlisted`）」で即時アップロード**されます（`youtube_upload.main_mode: unlisted`）。URL を知っている人だけが見られる状態で内容を確認し、YouTube Studio で公開・予約に切り替える運用です。Shorts は既定で本編に合わせます（`shorts_mode: follow_main` → 本編が限定公開なら Shorts も限定公開）。

| やりたいこと | 指定方法 |
| --- | --- |
| 本編を限定公開で即時アップロード（既定） | 何も付けない（`--unlisted` で設定に関わらず強制） |
| 予約投稿（`private` + `publishAt`、次の空き日 18:00 JST） | `--schedule`、または `--publish-at` / `--publish-date` / `--publish-time` を指定（いずれも予約モードになる）。常に予約にするなら `youtube_upload.main_mode: schedule` |
| 本編は限定公開のまま Shorts だけ予約 | `youtube_upload.shorts_mode: schedule`（本編に `publishAt` が無いので、Shorts の枠は本編のアップロード時刻＝台帳の `uploaded_at`／初回は現在時刻を起点に計算） |
| すべて即時・任意の公開設定 | `--no-schedule --privacy public`（`private` / `unlisted` / `public`） |

本編が限定公開でも Shorts の概要欄への本編 URL 追記・台帳の `main_video_id` 記録・後からの再リンクは予約時と同じく行われ、限定公開の本編は他ランの予約日の重複判定に数えません。

#### 5-1. 初回セットアップ（OAuth 2.0 認証）
1. [Google Cloud Console](https://console.cloud.google.com/) でプロジェクトを作成し、**YouTube Data API v3** を有効化します。
2. 「OAuth 同意画面」を設定し（外部・テストユーザーに投稿先チャンネルの Google アカウントを追加）、「認証情報 → OAuth クライアント ID → **デスクトップ アプリ**」を作成して JSON をダウンロードします。
3. ダウンロードした JSON を **`secrets/youtube_client_secret.json`** に保存します（`secrets/`・`client_secret*.json`・`*youtube_token*.json` は `.gitignore` 済み。保存先は環境変数 `YOUTUBE_CLIENT_SECRET_FILE` / `YOUTUBE_TOKEN_FILE` か `youtube_upload.auth` で変更可）。
4. 一度だけ認証してトークンを保存します：
   ```powershell
   .venv\Scripts\python.exe pipeline.py youtube-auth
   ```
   - ブラウザが開き、許可するとリフレッシュトークン付きの `secrets/youtube_token.json` が作成されます（以後は自動更新）。
   - **ヘッドレス環境**（ブラウザの無いサーバー等）では `--headless` を付けると認可 URL が表示されます。別の端末のブラウザで開いて許可し、最後に表示される `http://localhost:1/?...` の URL（ページはエラー表示で問題ありません）を貼り付けてください。ローカル PC で作った `secrets/youtube_token.json` を安全な経路でコピーしても構いません。
5. 注意点
   - 未審査（Unverified）の API プロジェクトからのアップロードは YouTube 側で**非公開に固定**されます。予約公開を使うには [API 監査](https://support.google.com/youtube/contact/yt_api_form) を通すか、本番前に限定公開で動作確認してください。
   - カスタムサムネイル（`thumbnails.set`）は電話番号確認済みのチャンネルが必要です（失敗してもアップロード自体は成功扱いで、台帳に `thumbnail_status: failed` を記録）。2 MB を超える PNG は自動で JPEG に再圧縮します。
   - 既定のクォータは 1 日 10,000 ユニットで、`videos.insert` は 1 本あたり大きく消費します（本編＋Shorts 2本＝3回の insert）。
   - トークン・クライアントシークレットはログ・エラー・台帳に出力されません（`redact()` でアクセストークン／リフレッシュトークン／`client_secret`／認可コードを伏せ字化）。

#### 5-2. 使い方①：既に作成済みのランをアップロード
```powershell
# まずは予定だけ確認（API も認証も使わない）
.venv\Scripts\python.exe pipeline.py upload --run-id 20261128_kitayama-enclave-village-mystery --dry-run
# 本番（既定：本編・Shorts とも限定公開で即時アップロード）
.venv\Scripts\python.exe pipeline.py upload --run-id 20261128_kitayama-enclave-village-mystery
# 予約投稿（日付・時刻を省略すると「台帳に本編が予約されていない直近の日」の 18:00 JST）
.venv\Scripts\python.exe pipeline.py upload --run-id 20261128_kitayama-enclave-village-mystery --schedule
# 公開日時を指定して予約（JST）。YYYY-MM-DD / HH:MM / "YYYY-MM-DD HH:MM" / ISO 8601（+09:00, Z 可）
.venv\Scripts\python.exe pipeline.py upload --run-id 20261128_kitayama-enclave-village-mystery --publish-at 2026-12-24
.venv\Scripts\python.exe pipeline.py upload --run-id 20261128_kitayama-enclave-village-mystery --publish-date 2026-12-24 --publish-time 20:00
# 本編だけ / Shorts だけ（Shorts は台帳または --main-video-id の本編に紐づけ）
.venv\Scripts\python.exe pipeline.py upload --run-id 20261128_kitayama-enclave-village-mystery --no-shorts
.venv\Scripts\python.exe pipeline.py upload --run-id 20261128_kitayama-enclave-village-mystery --shorts-only --main-video-id AbCdEfGhIjk
```
- アップロード対象: `out/video.mp4`＋`out/youtube_metadata.json`（タイトル・概要欄・タグ・カテゴリ）＋`out/thumbnail.png`、および `out/shorts/short_0N/`（`video.mp4`＋`youtube_metadata.json`）。
- そのほか: `--no-schedule --privacy unlisted`（予約せず即時アップロード）、`--force-upload`（台帳上アップロード済みでも再投稿＝新しい動画になる）、`--schedule-at`（`--publish-at` の別名）。

#### 5-3. 使い方②：動画生成時に自動アップロード
```powershell
# 1回だけ有効化（ローカルレンダリング → サムネイル → Shorts → YouTube 限定公開アップロードまで完走）
.venv\Scripts\python.exe pipeline.py all --upload
# 予約投稿で完走させる場合
.venv\Scripts\python.exe pipeline.py all --upload --schedule
# GitHub Actions レンダリング併用：完了待ち → 成果物を out/ へ回収 → そのまま予約投稿
.venv\Scripts\python.exe pipeline.py all --remote-render --auto-upload --publish-at 2026-12-24
# 回収だけ後から行った場合も --upload で続けて投稿
.venv\Scripts\python.exe pipeline.py fetch-render --run-id 20261201_xxx --upload
```
- 常に自動投稿する場合は `config/pipeline.yaml` の `youtube_upload.enabled: true`（既定は安全のため `false`）。`--no-upload` で1回だけ無効化できます。`enabled` が効くのは `all` のみで、`render` / `remote-render` / `fetch-render` / `shorts` は `--upload` を明示したときだけ投稿します。
- アップロードに失敗しても動画ファイルは残り、終了コード 1 と再実行コマンド（`pipeline.py upload --run-id ...`）が表示されます。台帳によりアップロード済みの分は再投稿されません。

#### 5-4. 予約時刻のルール（予約モード時。JST `Asia/Tokyo` → RFC 3339 `+09:00`）
| 対象 | 既定の公開時刻 |
| --- | --- |
| 長尺本編 | **18:00**。日付未指定なら「今から `min_lead_minutes`（60分）以上先」かつ「他ランの台帳で本編が予約されていない」最も近い日 |
| Shorts 2本 | 1本目 = 本編と**同じ日の 19:00**、2本目 = **翌日 12:00** |
| Shorts 1本 | `single_short_slot`（既定: 同じ日の 19:00） |

- 安全ガード: Shorts は本編の `min_gap_after_main_minutes`（60分）以上後・Shorts 同士は `min_gap_between_shorts_minutes`（120分）以上空けて**必ず本編より後**に公開されます（例: 本編 20:30 指定 → Shorts1 21:30 / Shorts2 翌12:00、本編 23:30 → Shorts1 翌0:30 / Shorts2 翌12:00）。既に公開済みの本編に後から Shorts を足す場合、過ぎた枠は時刻を保ったまま翌日以降へ繰り下げます。
- 予約投稿は API 仕様どおり `privacyStatus: private` ＋ `publishAt` で登録され、指定時刻に YouTube が自動公開します。時刻・枠は `youtube_upload.schedule` で変更できます。

#### 5-5. 本編 → Shorts 2本の「関連動画」連携
1. 必ず **① 本編をアップロードして `videoId` を確定 → ② その `main_video_id` を Shorts 1本目・2本目に付けて順にアップロード** します（並列ランのアップロードは `runs/.youtube_upload.lock` で直列化）。
2. **API での関連動画設定**: YouTube Data API v3（同梱ディスカバリー文書 rev. 20261104 で確認）の `Video` リソースには Shorts の「関連動画」を指定するフィールドがありません（YouTube Studio の UI でのみ設定可能）。そこで実行時に API のディスカバリー文書を調べ、`youtube_upload.related_video.api_field_candidates`（`relatedVideoId` 等）に該当するフィールドが将来追加されていれば自動でそのフィールドに本編 ID をセットします（台帳 `related_video_status: api_linked`）。
3. **フォールバック（現行 API ではこちら）**: Shorts の概要欄の「▶ 本編（フル解説）」直下にあるプレースホルダー行を `https://www.youtube.com/watch?v=<main_video_id>` に置き換えてアップロードし（`description_linked`）、理由を `related_video_reason` に記録します。`out/shorts/short_0N/youtube_metadata.json`（`main_video_id` / `main_video_url` / `youtube_video_id` / `publish_at`）と `youtube_post.txt` にも反映されるので、YouTube Studio で関連動画を手動設定する際の確認に使えます。
4. 本編 ID が分からない状態で Shorts だけ先に上げた場合は `pending_main_video` として記録され、後で本編をアップロード（または `--main-video-id` 指定で再実行）すると `videos.update` で Shorts の概要欄に本編 URL を追記して再紐づけします。既存ランで本編が台帳にあれば、Shorts 生成時点で概要欄に本編 URL が直接入ります。

#### 5-6. 台帳 `runs/<run_id>/publish_ledger.json`（二重投稿防止）
- `main` / `short_01` / `short_02` ごとに `status`（`uploading` / `uploaded` / `failed`）・`video_id`・`url`・`publish_at`・`privacy_status`・`main_video_id`・`related_video_status` / `related_video_reason`・`thumbnail_status`・`attempts`・`last_error`・動画ファイルの指紋（サイズ＋先頭 8 MiB の SHA-256）を記録します（`schemas/publish_ledger.schema.json`）。
- `uploaded` 済みはスキップ、`failed` は再実行で再試行、`uploading` のまま中断したものは**二重投稿の恐れがあるためスキップ**（YouTube Studio で確認後 `--force-upload`）。
- 台帳はラン直下に置くため `fetch-render` の `out/` 上書きでも消えません。自動日付決定は全ランの台帳を走査して本編が重ならない日を選びます。

## 主なビジュアル表現（図解・グラフ・文献解説）

- **テレビ教養番組レベルの高度地図表現**:
  - `map_coastline_glow` (`CoastlineGlowMap`): 発光海岸線・広域ハイライト。海岸線は**国土地理院 最適化ベクトルタイルの `coastline` レイヤー（z14、1/2,500 相当）**を台本の waypoints に沿ってトレース（`src/assets/coastline_tracer.py`）。背景の地理院タイルと同じ測量データなのでピクセル単位で重なり、取得するのは対象区間の回廊内タイルだけ（湾全体や別の岸は描かない）。河口・港口の切れ目は経路探索にだけ使い描画では途切れさせ、広域ズームでは岩礁などの毛羽を除去。密な測量線は平滑化せず直線で描き、濃色の縁取り＋細いコア線で砂浜・航空写真上でも読める。取得できない場合は OSM 海岸線（同じ回廊内）→ Natural Earth の該当区間のみ、の順にフォールバックし、どれも無ければ線を描かずに警告（旧実装の「島全体の輪郭を描く」「waypoints を直線で結ぶ」は廃止）。
    - **検証**: assets ステージが各シーンで `04_assets/coastline_check.json` を出力。①範囲チェック（画面外率・waypoints 範囲からのはみ出し率）②背景画像との位置合わせ（線の法線方向に色の段差＝陸海境界を探し、中央値ずれ・2px 以内率・系統的ずれベクトル）。基準外は `map_data.json` の `verification.warnings` に記録。実フレーム確認では東京湾（航空写真 z13）・鳥取砂丘（色別標高図 z14）・三保（陰影起伏図 z13）で系統ずれ ≤1.1px。z10 の標準地図はタイル側が総描されているため警告になる（台本プロンプトは z11〜14 を推奨）。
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

### 演出・グラフィックの改善（シーン遷移・章プログレス・Shorts のメリハリ）
- **シーン遷移（`SceneTransition`）**: 従来はシーン境界がすべてハードカットでした。`visual_spec.transition`（`auto` / `none` / `fade` / `push` / `slide_up` / `slide_left` / `wipe` / `flash`、省略時 `auto`）で切り替え方を指定できます。`auto` の場合は次のように自動で選ばれます。
  - 章カード直後 → 黄色の縁が走る `wipe`
  - `aha_reveal` / `twist` → 白フラッシュ＋パンチイン（`flash`）
  - 比較 → `slide_left`、地図・3D → `push`、グラフ・カード → `slide_up`、それ以外 → `fade`
- **ストーリービート・バッジ**: 見出し左上に「Q. 考えてみよう」「よくある誤解」「意外な事実」「ここからが核心」「答え」「別の見方」「まとめ」を `story_beat` から自動表示します。文言は `visual_spec.beat_badge`（12字以内、`""` で非表示）で上書きできます。見出しを持たない地図タイプ（年表・文献カード・発光海岸線ほか）には表示されません。
- **章プログレスバー（`ChapterProgressBar`）**: 画面上端に章ごとのセグメントバーを表示し、現在の章が黄色で埋まっていきます。`video.show_chapter_progress` で ON/OFF を切り替えます。
- **カメラワーク**: 2D 地図のカメラ（`MapLayer`）と 3D Earth に緩急（イーズイン／アウト）を付けました。これまで `zoom_in` と同じ動きになっていた `fly_in`（減速して止まる）と `orbit`（±0.9°回転）も、それぞれ本来の動きをするようになりました。ラベル配置が崩れないよう、拡大率は 6.5% 以内です。
- **数値・比較の演出**: 数値は減速しながら確定し、確定時にポップ＋グロー（等幅数字）で強調します。比較分割では、左カード → 矢印 → 右カードの順に登場します。
- **はみ出し対策（`textFit`）**: 見出し・章タイトルとサブタイトル・Shorts の数字ピルを 2 行以内に自動縮小します。日本語の改行で「4 / 県」「700 / 個分」のように数字と助数詞が分かれないようにし、末尾 1〜2 字だけの孤立行も防ぎます。
- **Shorts**:
  - フック直下にストーリー進行バーを追加しました。
  - 2カット目以降は暗転フェードをやめ、パンチイン＋フラッシュに変更しました。
  - 数字ピルとクレジットを右側 UI（いいね・コメント欄）を避けたセーフエリアに収め、クレジットは最小 20px にしました。
  - 30fps 決め打ちだったタイミング計算を、実際の fps で計算するよう修正しました。
- **プロンプト修正**: `prompts/script.md` に、スキーマで不正な `camera_motion: "pull_out"` を指示していた箇所がありました。これを `zoom_out` に直し、脚本の強制リトライの原因を取り除きました。

### テレビ・スマホでの読みやすさ（実測: テレビ40.9%・スマホ32.8%・字幕オフ71%）
- 焼き込み字幕が実質の主字幕なので **42px → 48px** に拡大し、字幕の下に控えめな下地グラデーション（下端 42% → 上方 0%）を敷きました。明るい標高図・生成り紙面の上でも縁取りだけに頼らず読めます。
- グラフ数値・注記・出典などの最小文字を **20px → 22px**（`FONT_SIZES.minCaption`）にし、コンポーネントに散らばっていた 20〜21px の固定値 40 か所以上をトークンに統一しました（`tests/test_hit_patterns.py` が固定値の再混入を検出）。
- コロプレス図の凡例が右上のウォーターマークの下に潜っていた重なりを解消しました。

## 実測ヒット分析と次回企画（松山vs高松）
CTR 9.5%・ブラウジング流入96.3%・1:00以降の水平維持率を出した `20261128_matsuyama-vs-takamatsu-shikoku` を他23ランと比較した分析（成功要因・冒頭1分の課題・音声の混在・反映した改修・次回企画5案と `--theme` コマンド）は [docs/hit_analysis.md](docs/hit_analysis.md) にまとめています。プロンプトに入る要約は `docs/style_reference.md` の「実測ヒットの型」と構成ルール8です。

## テスト

```powershell
.venv\Scripts\python.exe -m pytest -v
cd remotion; npm run typecheck
```
