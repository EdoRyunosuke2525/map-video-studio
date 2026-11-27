# Google Earth 風 3D アニメーション & 地形断面図 運用ガイド

`map-video-studio` で `earth_3d`（Google Earth 風 3D 空撮カメラワーク）および `terrain_profile`（国土地理院 DEM 実標高断面図）をローカル環境で自動生成・レンダリングするための技術仕様と手順です。

---

## 1. 自動生成される 2 つのアプローチ

### A. Remotion 内蔵 3D カメラワーク（既定・完全自動）
`assets` ステージで以下を自動生成し、Remotion の `Earth3DView` コンポーネントがフレーム同期で 3D カメラ移動を描画します。

1. **広域高解像度テクスチャ生成（`04_assets/maps/earth_<scene_id>.png`）**:
   - 対象地点を中心に **2560 × 2560 px** の地理院タイル `seamlessphoto`（全国最新写真）を取得。
   - 同範囲の `hillshademap`（陰影起伏図）を約 22% オーバーレイ合成し、3D 傾斜時の地形立体感を強化。
   - タイルは `runs/.tile_cache/` にキャッシュされるため、再実行時のネットワーク負荷を抑制します。
2. **Remotion 3D 透視カメラリグ（`remotion/src/components/Earth3DView.tsx`）**:
   - `perspective(1150px)` 空間上で `pitch`（俯角 0〜70°）、`bearing_start -> bearing_end`（方位角回転）、`camera_motion`（`fly_in`, `orbit`, `pull_out`, `pan`）を補間。
   - 地平線の大気ヘイズ、立体ピン（地面接地点＋垂直ステム＋ラベル）、コンパス＆テレメトリ HUD（高度・俯角・方位・緯度経度）を重畳表示。
3. **実標高データによる地形断面図（`terrain_profile`）**:
   - 2 点の `waypoints` 間を 48 サンプルに分割し、国土地理院 `dem_png`（標高タイル）の RGB 値から標高（m）を直接デコードして SVG 断面図を描画します。
   - 計算式: $x = 2^{16}R + 2^8G + B$、$x = 2^{23}$ は欠損（水域等として 0m 扱い）、$x > 2^{23}$ は $(x - 2^{24}) \times 0.01\text{ m}$、それ以外は $x \times 0.01\text{ m}$。

### B. Google Earth Pro / Google Earth Studio 連携（KML 自動出力 & MP4 差し替え）
より本格的な 3D 建物・地形起伏ムービーを外部で書き出したい場合に備え、パイプラインはすべての `earth_3d` シーンに対して **Google Earth ツアー用 KML** を自動生成します。

- **出力先**: `runs/<run_id>/04_assets/earth/<scene_id>.kml`
- **含まれる要素**:
  - `<gx:Tour>` / `<gx:Playlist>` / `<gx:FlyTo>`（開始・中間・終了キーフレーム、`heading`・`tilt`・`range` 付き）
  - シーン内の `<Placemark>` マーカー群
- **手動高品質化のワークフロー（任意）**:
  1. `04_assets/earth/<scene_id>.kml` を Google Earth Pro または Google Earth Studio（Project Import）に読み込む。
  2. 1920×1080 / 30fps の MP4 として書き出し、`runs/<run_id>/04_assets/earth/<scene_id>.mp4` として保存する。
  3. `pipeline.py assets --run-id <run_id>`（または `render`）を再実行すると、`Earth3DView` が自動的にその MP4 を `<OffthreadVideo>` として読み込み、テロップ・HUD・音声と同期レンダリングします。

---

## 2. 制約・ライセンス・出典ルール

1. **出典明記（必須）**:
   - 地理院タイル（`seamlessphoto`, `hillshademap`, `dem_png` 等）を使用した場合、画面右下および `04_assets/sources.json` / `out/description.txt` に「出典：国土地理院 地理院タイル（全国最新写真・陰影起伏図・標高タイル）」と URL（`https://maps.gsi.go.jp/development/ichiran.html`）を必ず記録します。
   - Google Earth Studio / Pro の書き出し映像を差し替えた場合は、Google Earth の画面上ロゴ／帰属表示を削除せず、動画内クレジットおよび概要欄に `映像: Google Earth` を明記してください。
2. **ズームレベル制約**:
   - `seamlessphoto` は都市部で z14〜18 まで高精細ですが、山間部・離島や広域俯瞰では z10〜15 が安定します（`geo_processor` / `earth_renderer` 側で自動クランプ）。
   - `ort_old10`（1961–69年）や `gazo1`（1974–78年）の旧版空中写真は一部山間部・離島で未整備のため、有効ピクセル率を検査し、空白域の場合は `gazo1` → `pale` へ自動フォールバックします。
3. **オフライン環境**:
   - `--offline` 指定時やネットワーク不通時は、既存のベクトル海岸線投影＋等高線風シェーディング背景へ安全にフォールバックし、パイプラインは停止しません。
