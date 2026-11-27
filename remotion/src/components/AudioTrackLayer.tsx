import React from "react";
import { Audio, Sequence, interpolate, staticFile } from "remotion";
import { AudioCredit, AudioMixConfig, CreditsData, ScriptData, ScriptScene, TimingsData } from "../types";

interface AudioTrackLayerProps {
  script: ScriptData;
  timings: TimingsData;
  credits: CreditsData;
  audioMix?: AudioMixConfig;
  assetBase: string;
}

interface NarrationWindow {
  start: number;
  end: number;
}

interface SeCue {
  key: string;
  frame: number;
  durationFrames: number;
  localPath: string;
  volume: number;
}

const CHART_SE_TYPES = new Set([
  "mesh_chart",
  "timeline",
  "terrain_profile",
  "literature_quote",
  "illustration_diagram",
  "comparison_split",
]);

const ZOOM_SE_TYPES = new Set([
  "earth_3d",
  "map_historical_compare",
  "map_route",
  "map_elevation",
  "map_aerial",
  "map_standard",
]);

export const AudioTrackLayer: React.FC<AudioTrackLayerProps> = ({
  script,
  timings,
  credits,
  audioMix,
  assetBase,
}) => {
  const audioCredits = credits.audio ?? [];
  if (audioCredits.length === 0) {
    return null;
  }

  const fps = Math.max(1, timings.fps || 30);
  const totalFrames = Math.max(1, timings.total_frames || 1);

  const bgmVol = audioMix?.bgm_volume ?? 0.13;
  const bgmDuckedVol = audioMix?.bgm_ducked_volume ?? 0.065;
  const fadeInFrames = Math.max(1, Math.round((audioMix?.bgm_fade_in_sec ?? 1.5) * fps));
  const fadeOutFrames = Math.max(1, Math.round((audioMix?.bgm_fade_out_sec ?? 2.5) * fps));
  const seVol = audioMix?.se_volume ?? 0.22;
  const seDuringNarrationVol = audioMix?.se_during_narration_volume ?? 0.16;

  const bgmCredit = audioCredits.find((a) => a.role === "bgm" && a.local_path);
  const seByRole = new Map<string, AudioCredit>();
  for (const item of audioCredits) {
    if (item.role !== "bgm" && item.local_path) {
      seByRole.set(item.role, item);
    }
  }

  const narrationWindows: NarrationWindow[] = timings.scenes.map((t) => {
    const cardFrames = t.show_chapter_card ? t.chapter_card_frames : 0;
    const start = t.start_frame + cardFrames;
    const end = start + Math.max(1, Math.ceil((t.audio_duration_sec || 0) * fps));
    return { start, end };
  });

  const sceneById = new Map<string, ScriptScene>();
  for (const sc of script.scenes) {
    sceneById.set(sc.scene_id, sc);
  }

  const isDuringNarration = (frame: number): boolean =>
    narrationWindows.some((w) => frame >= w.start && frame <= w.end);

  const computeBgmVolume = (frame: number): number => {
    const fadeIn =
      frame < fadeInFrames
        ? interpolate(frame, [0, fadeInFrames], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" })
        : 1;
    const fadeOutStart = Math.max(0, totalFrames - fadeOutFrames);
    const fadeOut =
      frame > fadeOutStart
        ? interpolate(frame, [fadeOutStart, totalFrames], [1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" })
        : 1;

    // Smooth 8-frame ducking into narration, 10-frame release after narration
    let duckFactor = 0; // 0 = full BGM, 1 = ducked
    for (const w of narrationWindows) {
      if (frame >= w.start - 8 && frame <= w.end + 10) {
        if (frame < w.start) {
          duckFactor = Math.max(duckFactor, (frame - (w.start - 8)) / 8);
        } else if (frame > w.end) {
          duckFactor = Math.max(duckFactor, 1 - (frame - w.end) / 10);
        } else {
          duckFactor = 1;
        }
      }
    }
    const baseLevel = bgmVol + (bgmDuckedVol - bgmVol) * Math.max(0, Math.min(1, duckFactor));
    return Math.max(0, baseLevel * fadeIn * fadeOut);
  };

  // Build deduplicated SE cue schedule
  const cues: SeCue[] = [];
  let prevVisualType = "";
  let lastZoomCueFrame = -9999;

  for (const timing of timings.scenes) {
    const scene = sceneById.get(timing.scene_id);
    if (!scene) continue;

    const cardFrames = timing.show_chapter_card ? timing.chapter_card_frames : 0;
    const contentStart = timing.start_frame + cardFrames;

    if (timing.show_chapter_card && cardFrames > 8) {
      const chAudio = seByRole.get("se_chapter");
      if (chAudio) {
        const cueFrame = timing.start_frame + 2;
        const durFrames = Math.min(Math.max(12, Math.ceil((chAudio.duration_sec || 0.6) * fps) + 4), totalFrames - cueFrame);
        if (durFrames > 0) {
          cues.push({
            key: `se-ch-${timing.scene_id}`,
            frame: cueFrame,
            durationFrames: durFrames,
            localPath: chAudio.local_path,
            volume: isDuringNarration(cueFrame) ? seDuringNarrationVol : seVol,
          });
        }
      }
    }

    let firedContentSe = false;
    const vtype = scene.visual_type;

    if (CHART_SE_TYPES.has(vtype)) {
      const chartAudio = seByRole.get("se_chart");
      if (chartAudio) {
        const cueFrame = contentStart + 2;
        if (cueFrame < totalFrames) {
          const durFrames = Math.min(Math.max(10, Math.ceil((chartAudio.duration_sec || 0.4) * fps) + 4), totalFrames - cueFrame);
          cues.push({
            key: `se-chart-${timing.scene_id}`,
            frame: cueFrame,
            durationFrames: durFrames,
            localPath: chartAudio.local_path,
            volume: isDuringNarration(cueFrame) ? seDuringNarrationVol : seVol,
          });
          firedContentSe = true;
        }
      }
    } else if (ZOOM_SE_TYPES.has(vtype)) {
      const cueFrame = contentStart + 2;
      const shouldFireZoom = vtype !== prevVisualType || cueFrame - lastZoomCueFrame >= 180;
      const zoomAudio = seByRole.get("se_zoom");
      if (shouldFireZoom && zoomAudio && cueFrame < totalFrames) {
        const durFrames = Math.min(Math.max(10, Math.ceil((zoomAudio.duration_sec || 0.5) * fps) + 4), totalFrames - cueFrame);
        cues.push({
          key: `se-zoom-${timing.scene_id}`,
          frame: cueFrame,
          durationFrames: durFrames,
          localPath: zoomAudio.local_path,
          volume: isDuringNarration(cueFrame) ? seDuringNarrationVol : seVol,
        });
        lastZoomCueFrame = cueFrame;
        firedContentSe = true;
      }
    }

    const hasEmphasis =
      Boolean(scene.visual_spec.counter?.enabled) ||
      Boolean((scene.visual_spec.callout_value || "").trim());
    if (!firedContentSe && hasEmphasis) {
      const emphAudio = seByRole.get("se_emphasis");
      const cueFrame = contentStart + 4;
      if (emphAudio && cueFrame < totalFrames) {
        const durFrames = Math.min(Math.max(10, Math.ceil((emphAudio.duration_sec || 0.5) * fps) + 4), totalFrames - cueFrame);
        cues.push({
          key: `se-emph-${timing.scene_id}`,
          frame: cueFrame,
          durationFrames: durFrames,
          localPath: emphAudio.local_path,
          volume: isDuringNarration(cueFrame) ? seDuringNarrationVol : seVol,
        });
      }
    }

    prevVisualType = vtype;
  }

  return (
    <>
      {bgmCredit ? (
        <Audio
          src={staticFile(`${assetBase}/${bgmCredit.local_path}`)}
          loop
          volume={computeBgmVolume}
        />
      ) : null}

      {cues.map((cue) => (
        <Sequence key={cue.key} from={cue.frame} durationInFrames={cue.durationFrames}>
          <Audio src={staticFile(`${assetBase}/${cue.localPath}`)} volume={cue.volume} />
        </Sequence>
      ))}
    </>
  );
};
