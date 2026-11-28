# 共通 BGM・効果音（SE）ライブラリ (`assets/audio/`)

すべての動画ラン（`runs/<run_id>/`）は、この共通フォルダの BGM・効果音を一元参照します（ランごとに音声ファイルを複製しません）。

## 1. BGMer などの市販・フリー BGM を使う場合
1. ダウンロードした BGM ファイル（`.mp3` / `.wav` / `.ogg` / `.m4a` / `.flac`）を **`assets/audio/bgm/`** に配置してください。
   - 自動生成された `bgm_default.wav` より、ユーザーが配置したファイルが常に優先されます。
2. クレジット表記をカスタマイズしたい場合は、`assets/audio/credits.json`（任意）を以下の形式で作成できます：
   ```json
   {
     "bgm": {
       "title": "曲名",
       "author": "BGMer",
       "source_platform": "BGMer",
       "license": "BGMer利用規約準拠（商用利用可）",
       "page_url": "https://bgmer.net/",
       "attribution_text": "BGM: 曲名 / BGMer"
     }
   }
   ```
   - `credits.json` が未作成の場合はファイル名をそのまま使ってクレジット自動生成されます。

## 2. カスタム効果音（SE）を使う場合
- `assets/audio/se/` に `se_<役割>.mp3` または `se_<役割>.wav` を配置すると優先使用されます（未配置の役割は自動取得またはローカル合成WAVを共通生成して再利用します）。
- 対応役割一覧（12種）：
  - `chapter`（章カード・場面転換チャイム）
  - `page_turn`（資料・年表・章のページめくり音）
  - `zoom`（地図ズームイン／ズームアウト）
  - `map_pan`（地図移動・パン）
  - `map_reveal`（地図オーバーレイ・エリア強調）
  - `chart`（グラフ・統計・断面図表示）
  - `counter_tick`（数値カウントアップ・重要数値強調）
  - `card_pop`（図解カード・都市比較アイテム出現）
  - `emphasis`（注目ポイント強調）
  - `document`（古地図・公文書・写真アーカイブ表示）
  - `timeline`（年表イベント展開）
  - `conclusion`（まとめ・結論）
