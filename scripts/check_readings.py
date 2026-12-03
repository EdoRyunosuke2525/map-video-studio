"""Audit how AivisSpeech will read a run's narration, sentence by sentence.

Applies exactly what voice_stage sends to the engine (reading dictionary + TTS normaliser), asks the
local AivisSpeech Engine for `/audio_query`, and writes one line per sentence:

    scene_id <TAB> text sent to TTS <TAB> engine reading (katakana, accent phrases split by /)

Read the third column for misreadings (e.g. 松山駅 → 「ソンサンエキ」) and add fixes to
config/pronunciation_dict.yaml (kana only, only for words the engine gets wrong) or per video to
`reading_overrides` in 02_script.json. Requires a running AivisSpeech Engine (tts.aivisspeech.base_url).

    .venv\\Scripts\\python.exe scripts/check_readings.py --run-id 20261128_matsuyama-vs-takamatsu-shikoku
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

import requests

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from src.config import load_config  # noqa: E402
from src.stages.voice_stage import prepare_tts_text  # noqa: E402
from tts.pronunciation import build_pronunciation_dictionary  # noqa: E402


def engine_reading(base_url: str, text: str, speaker: int, timeout: float = 60.0) -> str:
    """Katakana reading of `text` from AivisSpeech `/audio_query` ('/' between accent phrases)."""
    resp = requests.post(f"{base_url}/audio_query", params={"text": text, "speaker": speaker}, timeout=timeout)
    resp.raise_for_status()
    parts: list[str] = []
    for ap in resp.json().get("accent_phrases") or []:
        parts.append("".join(m.get("text", "") for m in ap.get("moras") or []))
        if ap.get("pause_mora"):
            parts.append("、")
    return "/".join(parts)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--run-id", required=True)
    ap.add_argument("--out", help="TSV path (default: runs/<id>/logs/tts_readings.tsv)")
    args = ap.parse_args()

    cfg = load_config()
    run_dir = REPO / "runs" / args.run_id
    script = json.loads((run_dir / "02_script.json").read_text(encoding="utf-8"))
    tts_cfg = cfg.raw.get("tts", {})
    aivis = tts_cfg.get("aivisspeech", {})
    base_url = str(aivis.get("base_url", "http://127.0.0.1:10101")).rstrip("/")
    speaker = int(aivis.get("speaker_id"))
    dictionary = build_pronunciation_dictionary(tts_cfg, script, cfg.resolve_path)

    rows: list[str] = []
    for scene in script.get("scenes", []):
        tts_text, _ = prepare_tts_text(scene.get("narration", ""), dictionary)
        for sentence in (s for s in re.split(r"(?<=[。！？])", tts_text) if s.strip()):
            rows.append(f"{scene['scene_id']}\t{sentence.strip()}\t{engine_reading(base_url, sentence, speaker)}")

    out = Path(args.out) if args.out else run_dir / "logs" / "tts_readings.tsv"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(rows) + "\n", encoding="utf-8")
    print(f"{len(rows)} sentences -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
