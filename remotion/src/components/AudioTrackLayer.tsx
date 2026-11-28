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
  se_chapter: ["se_chapter", "se_page_turn", "se_emphasis"],
  se_page_turn: ["se_page_turn", "se_document", "se_chapter"],
  se_conclusion: ["se_conclusion", "se_emphasis", "se_chapter"],
  se_timeline: ["se_timeline", "se_page_turn", "se_chart", "se_emphasis"],
  se_document: ["se_document", "se_page_turn", "se_chart", "se_emphasis"],
  se_card_pop: ["se_card_pop", "se_chart", "se_emphasis"],
  se_counter_tick: ["se_counter_tick", "se_emphasis", "se_chart"],
  se_chart: ["se_chart", "se_card_pop", "se_emphasis"],
  se_map_reveal: ["se_map_reveal", "se_zoom", "se_emphasis"],
  se_map_pan: ["se_map_pan", "se_zoom", "se_map_reveal"],
  se_zoom: ["se_zoom", "se_map_pan", "se_map_reveal"],
  se_emphasis: ["se_emphasis", "se_counter_tick", "se_chart"],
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

  const bgmVol = audioMix?.bgm_volume ?? 0.22;
  const bgmDuckedVol = audioMix?.bgm_ducked_volume ?? 0.125;
  const fadeInFrames = Math.max(1, Math.round((audioMix?.bgm_fade_in_sec ?? 1.2) * fps));
  const fadeOutFrames = Math.max(1, Math.round((audioMix?.bgm_fade_out_sec ?? 2.5) * fps));
  const seVol = audioMix?.se_volume ?? 0.25;
  const seDuringNarrationVol = audioMix?.se_during_narration_volume ?? 0.145;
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
    const narrationOffset = t.narration_offset_frames ?? cardFrames;
    const start = t.start_frame + narrationOffset;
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

    // Smooth 8-frame ducking before narration starts, 10-frame swell back after narration ends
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

  // Build deduplicated, fatigue-controlled SE cue schedule across 12 cue roles
  const cues: SeCue[] = [];
  let prevContentRole = "";
  let prevChapterNo: number | undefined;
  let prevItemIdx: number | undefined;
  let lastContentSeFrame = -9999;
  const lastRoleFrame = new Map<string, number>();

  const scheduleSe = (key: string, cueFrame: number, preferredRole: string, volMultiplier = 1.0): boolean => {
    if (cueFrame < 0 || cueFrame >= totalFrames) return false;
    const audio = resolveSeCredit(seByRole, preferredRole);
    if (!audio) return false;
    const cueType = audio.cue_type || preferredRole.replace(/^se_/, "");
    const roleScale = roleVolumes[cueType] ?? 1.0;
    const baseVol = isDuringNarration(cueFrame) ? seDuringNarrationVol : seVol;
    const finalVol = Math.max(0, Math.min(1, baseVol * roleScale * volMultiplier));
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
    const narrationOffset = timing.narration_offset_frames ?? cardFrames;
    const contentStart = timing.start_frame + cardFrames;
    const chapterChanged = prevChapterNo !== undefined && prevChapterNo !== scene.chapter_no;
    const itemChanged =
      scene.item_index !== undefined && prevItemIdx !== undefined && prevItemIdx !== scene.item_index;

    // 1. Opening intro lead-in SE during initial 1s pause
    if (idx === 0 && narrationOffset > 10 && !timing.show_chapter_card) {
      if (scheduleSe(`se-intro-${timing.scene_id}`, timing.start_frame + 4, "se_map_reveal")) {
        lastContentSeFrame = timing.start_frame + 4;
        lastRoleFrame.set("se_map_reveal", timing.start_frame + 4);
        prevContentRole = "se_map_reveal";
      }
    }

    // 2. Chapter card entrance chime + page-turn when opening chapter content
    if (timing.show_chapter_card && cardFrames > 8) {
      scheduleSe(`se-ch-${timing.scene_id}`, timing.start_frame + 2, "se_chapter");
    }

    const vtype = scene.visual_type;
    const motion = scene.visual_spec.map_view?.camera_motion ?? "zoom_in";
    const isFinal = idx === timings.scenes.length - 1 || scene.chapter_no === 99;
    const hasCounterOrCallout =
      Boolean(scene.visual_spec.counter?.enabled) ||
      Boolean((scene.visual_spec.callout_value || "").trim());

    let preferredRole = "";
    let altRole = "";
    let cueOffset = 2;

    if (isFinal && idx === timings.scenes.length - 1) {
      preferredRole = "se_conclusion";
      cueOffset = 3;
    } else if (itemChanged) {
      preferredRole = "se_card_pop";
      altRole = "se_page_turn";
    } else if (vtype === "timeline") {
      preferredRole = "se_timeline";
      altRole = "se_page_turn";
    } else if (vtype === "literature_quote" || vtype === "document_archive") {
      preferredRole = prevContentRole === "se_page_turn" ? "se_document" : "se_page_turn";
      altRole = "se_document";
    } else if (vtype === "illustration_diagram" || vtype === "comparison_split" || vtype === "photo_archive") {
      preferredRole = "se_card_pop";
      altRole = "se_document";
    } else if (DOCUMENT_SE_TYPES.has(vtype)) {
      preferredRole = "se_document";
      altRole = "se_page_turn";
    } else if (CHART_SE_TYPES.has(vtype)) {
      preferredRole = "se_chart";
      altRole = "se_card_pop";
    } else if (MAP_REVEAL_SE_TYPES.has(vtype)) {
      preferredRole = motion === "pan" ? "se_map_pan" : "se_map_reveal";
      altRole = "se_page_turn";
    } else if (ZOOM_SE_TYPES.has(vtype)) {
      preferredRole = motion === "pan" ? "se_map_pan" : "se_zoom";
      altRole = "se_map_reveal";
    } else if (chapterChanged) {
      preferredRole = "se_page_turn";
    } else if (hasCounterOrCallout) {
      preferredRole = "se_emphasis";
      cueOffset = 4;
    }

    if (preferredRole) {
      const cueFrame = contentStart + cueOffset;
      const sinceLastAny = cueFrame - lastContentSeFrame;
      let chosenRole = preferredRole;
      if (chosenRole === prevContentRole && altRole) {
        chosenRole = altRole;
      }
      const sinceSameRole = cueFrame - (lastRoleFrame.get(chosenRole) ?? -9999);
      const allowSameRole = chosenRole !== prevContentRole || sinceSameRole >= 110;
      const minGapOk = sinceLastAny >= 28 || chosenRole === "se_conclusion";

      if (minGapOk && allowSameRole) {
        if (scheduleSe(`se-${chosenRole}-${timing.scene_id}`, cueFrame, chosenRole)) {
          lastContentSeFrame = cueFrame;
          lastRoleFrame.set(chosenRole, cueFrame);
          prevContentRole = chosenRole;
        }
      }
    }

    // 3. Mid-scene numeric counter / stat accent tick (subtle, ducked during narration)
    if (
      hasCounterOrCallout &&
      !isFinal &&
      timing.duration_frames - cardFrames >= Math.round(4.0 * fps) &&
      preferredRole !== "se_emphasis"
    ) {
      const midFrame = contentStart + Math.round(0.85 * fps);
      if (midFrame - lastContentSeFrame >= 24) {
        const tickRole = scene.visual_spec.counter?.enabled ? "se_counter_tick" : "se_emphasis";
        if (scheduleSe(`se-mid-${timing.scene_id}`, midFrame, tickRole, 0.85)) {
          lastContentSeFrame = midFrame;
          lastRoleFrame.set(tickRole, midFrame);
        }
      }
    }

    prevChapterNo = scene.chapter_no;
    if (scene.item_index !== undefined) {
      prevItemIdx = scene.item_index;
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
