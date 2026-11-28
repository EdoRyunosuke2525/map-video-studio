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
  "terrain_profile",
  "comparison_split",
]);

const DOCUMENT_SE_TYPES = new Set([
  "document_archive",
  "literature_quote",
  "photo_archive",
  "illustration_diagram",
]);

const MAP_REVEAL_SE_TYPES = new Set([
  "map_coastline_glow",
  "map_vector_compare",
  "map_hydrology",
  "map_choropleth",
  "map_night_lights",
  "map_historical_compare",
]);

const ZOOM_SE_TYPES = new Set([
  "earth_3d",
  "map_elevation",
  "map_aerial",
  "map_standard",
  "map_route",
]);

const SE_FALLBACK_CHAIN: Record<string, string[]> = {
  se_chapter: ["se_chapter", "se_emphasis"],
  se_conclusion: ["se_conclusion", "se_emphasis", "se_chapter"],
  se_timeline: ["se_timeline", "se_chart", "se_emphasis"],
  se_document: ["se_document", "se_chart", "se_emphasis"],
  se_chart: ["se_chart", "se_emphasis"],
  se_map_reveal: ["se_map_reveal", "se_zoom", "se_emphasis"],
  se_zoom: ["se_zoom", "se_map_reveal"],
  se_emphasis: ["se_emphasis", "se_chart"],
};

function resolveSeCredit(seByRole: Map<string, AudioCredit>, preferredRole: string): AudioCredit | undefined {
  const chain = SE_FALLBACK_CHAIN[preferredRole] ?? [preferredRole];
  for (const role of chain) {
    const found = seByRole.get(role);
    if (found) return found;
  }
  return undefined;
}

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

  const bgmVol = audioMix?.bgm_volume ?? 0.24;
  const bgmDuckedVol = audioMix?.bgm_ducked_volume ?? 0.135;
  const fadeInFrames = Math.max(1, Math.round((audioMix?.bgm_fade_in_sec ?? 1.5) * fps));
  const fadeOutFrames = Math.max(1, Math.round((audioMix?.bgm_fade_out_sec ?? 2.5) * fps));
  const seVol = audioMix?.se_volume ?? 0.24;
  const seDuringNarrationVol = audioMix?.se_during_narration_volume ?? 0.15;
  const roleVolumes = audioMix?.se_role_volumes ?? {};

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

  // Build deduplicated, fatigue-controlled SE cue schedule
  const cues: SeCue[] = [];
  let prevContentRole = "";
  let lastContentSeFrame = -9999;
  const lastRoleFrame = new Map<string, number>();

  const scheduleSe = (key: string, cueFrame: number, preferredRole: string): boolean => {
    if (cueFrame < 0 || cueFrame >= totalFrames) return false;
    const audio = resolveSeCredit(seByRole, preferredRole);
    if (!audio) return false;
    const cueType = audio.cue_type || preferredRole.replace(/^se_/, "");
    const roleScale = roleVolumes[cueType] ?? 1.0;
    const baseVol = isDuringNarration(cueFrame) ? seDuringNarrationVol : seVol;
    const finalVol = Math.max(0, Math.min(1, baseVol * roleScale));
    const durFrames = Math.min(
      Math.max(10, Math.ceil((audio.duration_sec || 0.5) * fps) + 4),
      totalFrames - cueFrame
    );
    if (durFrames <= 0) return false;
    cues.push({
      key,
      frame: cueFrame,
      durationFrames: durFrames,
      localPath: audio.local_path,
      volume: finalVol,
    });
    return true;
  };

  for (let idx = 0; idx < timings.scenes.length; idx++) {
    const timing = timings.scenes[idx];
    const scene = sceneById.get(timing.scene_id);
    if (!scene) continue;

    const cardFrames = timing.show_chapter_card ? timing.chapter_card_frames : 0;
    const contentStart = timing.start_frame + cardFrames;

    if (timing.show_chapter_card && cardFrames > 8) {
      scheduleSe(`se-ch-${timing.scene_id}`, timing.start_frame + 2, "se_chapter");
    }

    const vtype = scene.visual_type;
    const isFinal = idx === timings.scenes.length - 1 || scene.chapter_no === 99;
    const hasEmphasis =
      Boolean(scene.visual_spec.counter?.enabled) ||
      Boolean((scene.visual_spec.callout_value || "").trim());

    let preferredRole = "";
    let cueOffset = 2;
    if (isFinal && idx === timings.scenes.length - 1) {
      preferredRole = "se_conclusion";
      cueOffset = 3;
    } else if (vtype === "timeline") {
      preferredRole = "se_timeline";
    } else if (DOCUMENT_SE_TYPES.has(vtype)) {
      preferredRole = "se_document";
    } else if (CHART_SE_TYPES.has(vtype)) {
      preferredRole = "se_chart";
    } else if (MAP_REVEAL_SE_TYPES.has(vtype)) {
      preferredRole = "se_map_reveal";
    } else if (ZOOM_SE_TYPES.has(vtype)) {
      preferredRole = "se_zoom";
    } else if (hasEmphasis) {
      preferredRole = "se_emphasis";
      cueOffset = 4;
    }

    if (preferredRole) {
      const cueFrame = contentStart + cueOffset;
      const sinceLastAny = cueFrame - lastContentSeFrame;
      const sinceSameRole = cueFrame - (lastRoleFrame.get(preferredRole) ?? -9999);
      const allowSameRole = preferredRole !== prevContentRole || sinceSameRole >= 150;
      const minGapOk = sinceLastAny >= 45 || preferredRole === "se_conclusion";

      if (minGapOk && allowSameRole) {
        if (scheduleSe(`se-${preferredRole}-${timing.scene_id}`, cueFrame, preferredRole)) {
          lastContentSeFrame = cueFrame;
          lastRoleFrame.set(preferredRole, cueFrame);
          prevContentRole = preferredRole;
        }
      }
    }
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
