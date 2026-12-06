---
name: youtube-studio-ops
description: >-
  YouTube Studio browser workflow for channel 見えてくる地理 (UCyXLYMKoBrRqRSCf_H-Gohg):
  inspecting analytics & scheduled queues, optimizing 06:00/18:00 JST schedules,
  linking Shorts related videos & custom thumbnails, and setting End Screens and
  Info Cards in the YouTube Studio Editor. Use whenever asked to schedule,
  rebalance, or configure uploaded videos/Shorts via the browser.
---

# YouTube Studio Browser Operations (`見えてくる地理`)

Follow [docs/youtube_studio_workflow.md](../../../docs/youtube_studio_workflow.md) and [docs/hit_analysis.md](../../../docs/hit_analysis.md) when operating YouTube Studio via the `browser` subagent.

## Channel & URLs
- Channel ID: `UCyXLYMKoBrRqRSCf_H-Gohg` (`見えてくる地理`)
- Dashboard: `https://studio.youtube.com/channel/UCyXLYMKoBrRqRSCf_H-Gohg`
- Videos / Shorts lists: `/videos/upload`, `/videos/short` (switch rows/page to `50`)
- Edit details: `https://studio.youtube.com/video/<VIDEO_ID>/edit`
- Video Editor: `https://studio.youtube.com/video/<VIDEO_ID>/editor`

## Local Lookup (PowerShell 5.1 Safe)
Use a PowerShell here-string to inspect `runs/*/publish_ledger.json`, `06_thumbnail.json`, `05_timings.json` (`start_frame / fps`), and `02_script.json` without quoting errors:

```powershell
@'
import json, glob, os
for p in sorted(glob.glob("runs/*/publish_ledger.json")):
    rid = os.path.basename(os.path.dirname(p))
    e = json.load(open(p, encoding="utf-8")).get("entries", {})
    m = e.get("main", {})
    ss = [f'{k}={v.get("video_id")}({v.get("privacy_status")})' for k, v in e.items() if k != "main"]
    print(f'{rid} | {m.get("video_id")} {m.get("privacy_status")} | {m.get("title")} | {", ".join(ss)}')
'@ | .venv\Scripts\python.exe -
```

## Scheduling Rules (JST)
- **Long-form**: Daily at **`06:00`** and **`18:00`**.
- **Shorts (2 per long-form)**:
  - Main at `06:00` -> `short_01` **same day `07:00`**, `short_02` **next day `14:30`**.
  - Main at `18:00` -> `short_01` **same day `19:00`**, `short_02` **next day `12:00`**.
- **Moving existing videos**: Whenever rescheduling an already-scheduled long-form video, **always reschedule both of its Shorts** to match the rule above.
- **Optimization**: Prioritize Tier-S `都市対立 × 常識の肩書き＋人口逆転 × 4点セット` videos into near-term `18:00` and weekend (`Fri/Sat/Sun 18:00`) slots; avoid back-to-back same-region or same-genre pairs.

## Critical YouTube Studio UI Gotchas
1. **Authentication**: Never try to bypass `accounts.google.com`. Pause immediately, ask the user to sign in on the browser pane, then resume the **same** browser subagent (`Model: "flash"`) via `send_message`.
2. **Related Video Order (CRITICAL)**: Set each Short's `関連動画` **WHILE** its parent long-form video is still `限定公開` (Unlisted), **BEFORE** changing the parent to `公開予約` (Scheduled). The `特定の動画の選択` dialog shows `限定公開` and `公開` videos and may omit `公開予約` videos. Once linked, changing the parent to `公開予約` preserves the link.
3. **Shorts Thumbnails**: Check `アップロードされたサムネイル` on `/edit` (usually already set by `upload_stage.py`). If missing/needs replacement, stage `runs/<run_id>/out/shorts/<short_id>/thumbnail.png` into `<Artifact Directory>/browser_sandbox/uploads/<filename>` and upload via thumbnail `その他メニュー` -> `変更`.
4. **Editor Timecode Format (`MM:SS:FF`)**: The Editor timeline and Info Card timestamp box use **`MM:SS:FF`** (minutes:seconds:frames), **NOT** `HH:MM:SS` (e.g., 8m26s = `08:26:00`). Always verify the `ⓘ` marker position on the timeline ticks (`03:00:00`, `06:00:00`, `09:00:00`).
5. **End Screen Standard**: Apply **Template 1** (`1 本の動画, 1 件のチャンネル登録` bottom layout), ensure Video = `視聴者に適したコンテンツ`, click `チャンネル登録要素`, and **check `[x] ポップアップの概要を表示`**. Click `保存` in Editor before navigating to `/edit`.
6. **Info Cards Standard**: Add 2 **already-`公開` (Published)** related videos at `03:00:00`+ scene transitions (never in the first 2 minutes, never link unreleased `限定公開`/`公開予約` videos) with concise `ティーザー テキスト` (< 30 chars).
7. **Batch Size**: Keep browser subagent prompts concise (~3-6 videos per `send_message`) so context compaction never truncates later IDs or timestamps. Always run a final verification pass on `/videos/upload`, `/videos/short`, and spot-check one Short's `関連動画` after parent scheduling.
