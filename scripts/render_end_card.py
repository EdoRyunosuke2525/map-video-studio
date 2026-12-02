"""Render the channel end card on its own, with narration + BGM + tap SE.

    .venv\Scripts\python.exe scripts/render_end_card.py [--out-dir exports/end_card] [--tts-backend tone_stub]

Narration is synthesized with the normal TTS chain (`tts:` in config/pipeline.yaml), so the card
uses the same voice as the videos. Texts come from `video.end_card`.
"""

from __future__ import annotations

import argparse
import json
import math
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.config import load_config, resolve_browser_executable, resolve_ffmpeg_executables  # noqa: E402
from src.stages.render_stage import _resolve_remotion_cli, end_card_props  # noqa: E402
from src.stages.voice_stage import NarrationSynthesizer  # noqa: E402
from tts.audio_probe import measure_audio_duration  # noqa: E402

FPS = 30


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out-dir", default="exports/end_card")
    ap.add_argument("--tts-backend", default=None)
    args = ap.parse_args()

    cfg = load_config()
    ec = dict(cfg.video.get("end_card") or {})
    out_dir = ROOT / args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    remotion_dir = ROOT / (cfg.video.get("remotion_dir") or "remotion")
    pub = remotion_dir / "public" / "run_assets" / "end_card"
    shutil.rmtree(pub, ignore_errors=True)
    pub.mkdir(parents=True)

    duration_sec = float(ec.get("duration_sec", 10.0))
    parts = [str(ec.get("narration_thanks") or ""), str(ec.get("narration_cta") or "")]
    synth = NarrationSynthesizer(cfg, None, tts_backend_override=args.tts_backend)
    try:
        durations: list[float] = []
        files: list[Path] = []
        for i, text in enumerate(p for p in parts if p):
            res, *_ = synth.synthesize(text, out_dir / f"_part{i}", label=f"end_card_{i}")
            durations.append(measure_audio_duration(res.audio_path, ffprobe_executable=synth.ffprobe_exe))
            files.append(Path(res.audio_path))
    finally:
        synth.close()

    # Join parts (0.35 s gap) into one narration file.
    ffmpeg, _ = resolve_ffmpeg_executables(cfg)
    narration = pub / "narration.wav"
    inputs: list[str] = []
    for f in files:
        inputs += ["-i", str(f)]
    filt = "".join(f"[{i}:a]" for i in range(len(files)))
    gap = 0.35
    parts_f = ";".join(f"[{i}:a]apad=pad_dur={gap if i < len(files) - 1 else 0}[a{i}]" for i in range(len(files)))
    filt = parts_f + ";" + "".join(f"[a{i}]" for i in range(len(files))) + f"concat=n={len(files)}:v=0:a=1[out]"
    subprocess.run([ffmpeg, "-y", *inputs, "-filter_complex", filt, "-map", "[out]", str(narration)], check=True, capture_output=True)
    for f in files:
        f.unlink(missing_ok=True)

    start = 12  # frames
    thanks = durations[0] + gap if len(durations) > 1 else 0.0
    cta = durations[-1]
    total_voice = thanks + cta
    like_tap = start + round((thanks + cta * 0.42) * FPS)
    sub_tap = start + round((thanks + cta * 0.78) * FPS)
    need_sec = (start / FPS) + total_voice + 1.2
    duration_sec = max(duration_sec, math.ceil(need_sec))

    audio: dict = {
        "narrationSrc": "run_assets/end_card/narration.wav",
        "narrationStartFrame": start,
        "likeTapFrame": like_tap,
        "subscribeTapFrame": sub_tap,
    }
    audio_cfg = cfg.assets.get("audio", {})
    bgm_dir = ROOT / str(audio_cfg.get("bgm_dir", "assets/audio/bgm"))
    bgm = next(iter(sorted(bgm_dir.glob("*.mp3")) + sorted(bgm_dir.glob("*.wav"))), None)
    if bgm:
        shutil.copy2(bgm, pub / bgm.name)
        audio["bgmSrc"] = f"run_assets/end_card/{bgm.name}"
        audio["bgmVolume"] = float(audio_cfg.get("mix", {}).get("bgm_ducked_volume", 0.105))
    se = ROOT / str(audio_cfg.get("se_dir", "assets/audio/se")) / "se_card_pop.wav"
    if se.exists():
        shutil.copy2(se, pub / se.name)
        audio["tapSeSrc"] = f"run_assets/end_card/{se.name}"

    props_file = out_dir / "_props.json"
    props_file.write_text(
        json.dumps({"endCard": end_card_props(cfg), "audio": audio, "durationSec": duration_sec}, ensure_ascii=False),
        encoding="utf-8",
    )
    target = out_dir / "end_card.mp4"
    cmd = [*_resolve_remotion_cli(remotion_dir), "render", "src/index.ts", "EndCardPreview", str(target),
           f"--props={props_file}", "--crf=20"]
    browser = resolve_browser_executable(cfg)
    if browser:
        cmd.append(f"--browser-executable={browser}")
        if "headless-shell" not in browser.lower():
            cmd.append("--chrome-mode=chrome-for-testing")
    proc = subprocess.run(cmd, cwd=str(remotion_dir), check=False)
    props_file.unlink(missing_ok=True)
    shutil.rmtree(pub, ignore_errors=True)
    if proc.returncode != 0 or not target.exists():
        print("render failed", file=sys.stderr)
        return 1
    print(f"[end-card] wrote {target} ({duration_sec:.0f}s, narration {total_voice:.1f}s, taps at {like_tap}/{sub_tap})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
