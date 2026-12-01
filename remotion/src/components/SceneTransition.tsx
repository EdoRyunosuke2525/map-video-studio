import React from "react";
import { AbsoluteFill, Easing, interpolate, useCurrentFrame } from "remotion";
import { TOCHI_THEME } from "../theme";
import { SceneTransitionType, StoryBeat, VisualType } from "../types";

/**
 * Entry transitions between scenes.
 *
 * Scenes are laid out back-to-back (no overlapping Sequences, so narration timing stays exact),
 * which used to produce a hard cut on every scene boundary. Each scene now eases in over a
 * short window (≤ 16 frames ≈ 0.5 s) with a motion chosen from its role:
 *   - maps / 3D views  → "push"     (camera settles in from a slight over-zoom)
 *   - cards / charts   → "slide_up" (editorial plate rises into place)
 *   - photos / docs    → "fade"
 *   - first content after a chapter card → "wipe" (left-to-right reveal with an accent edge)
 *   - aha_reveal / twist beats → "flash" (soft white flash + punch-in, marks the payoff)
 * `visual_spec.transition` overrides the automatic choice ("none" keeps the old hard cut).
 */

export const TRANSITION_FRAMES: Record<Exclude<SceneTransitionType, "auto">, number> = {
  none: 0,
  fade: 10,
  push: 16,
  slide_up: 14,
  slide_left: 14,
  wipe: 16,
  flash: 14,
};

const MAP_TYPES = new Set<VisualType>([
  "map_elevation",
  "map_route",
  "map_aerial",
  "map_standard",
  "map_historical_compare",
  "map_coastline_glow",
  "map_vector_compare",
  "map_hydrology",
  "map_choropleth",
  "map_night_lights",
  "earth_3d",
  "terrain_profile",
]);

const CARD_TYPES = new Set<VisualType>([
  "mesh_chart",
  "timeline",
  "literature_quote",
  "illustration_diagram",
  "summary_card",
]);

export interface ResolveTransitionInput {
  requested?: SceneTransitionType;
  visualType: VisualType;
  storyBeat?: StoryBeat;
  afterChapterCard: boolean;
}

export const resolveSceneTransition = ({
  requested,
  visualType,
  storyBeat,
  afterChapterCard,
}: ResolveTransitionInput): Exclude<SceneTransitionType, "auto"> => {
  if (requested && requested !== "auto") return requested;
  if (afterChapterCard) return "wipe";
  if (storyBeat === "aha_reveal" || storyBeat === "twist") return "flash";
  if (visualType === "comparison_split") return "slide_left";
  if (MAP_TYPES.has(visualType)) return "push";
  if (CARD_TYPES.has(visualType)) return "slide_up";
  return "fade";
};

const ease = Easing.bezier(0.22, 1, 0.36, 1); // easeOutQuint-like: fast start, soft landing

export const SceneTransitionIn: React.FC<{
  type: Exclude<SceneTransitionType, "auto">;
  children: React.ReactNode;
}> = ({ type, children }) => {
  const frame = useCurrentFrame();
  const total = TRANSITION_FRAMES[type];
  if (total <= 0 || frame >= total) {
    return <AbsoluteFill>{children}</AbsoluteFill>;
  }
  const p = interpolate(frame, [0, total], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
    easing: ease,
  });

  let style: React.CSSProperties = {};
  let overlay: React.ReactNode = null;
  switch (type) {
    case "fade":
      style = { opacity: p };
      break;
    case "push":
      style = { opacity: 0.35 + 0.65 * p, transform: `scale(${1.045 - 0.045 * p})` };
      break;
    case "slide_up":
      style = { opacity: 0.25 + 0.75 * p, transform: `translateY(${(1 - p) * 46}px)` };
      break;
    case "slide_left":
      style = { opacity: 0.25 + 0.75 * p, transform: `translateX(${(1 - p) * 70}px)` };
      break;
    case "wipe": {
      const edge = p * 100;
      style = { clipPath: `inset(0 ${100 - edge}% 0 0)` };
      overlay =
        p < 0.999 ? (
          <div
            style={{
              position: "absolute",
              top: 0,
              bottom: 0,
              left: `calc(${edge}% - 6px)`,
              width: 12,
              backgroundColor: TOCHI_THEME.accentYellow,
              boxShadow: "0 0 24px rgba(229, 179, 36, 0.75)",
            }}
          />
        ) : null;
      break;
    }
    case "flash": {
      style = { transform: `scale(${1.06 - 0.06 * p})` };
      const flash = interpolate(frame, [0, 2, total], [0.0, 0.62, 0], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
      });
      overlay = <AbsoluteFill style={{ backgroundColor: "#FFFFFF", opacity: flash, pointerEvents: "none" }} />;
      break;
    }
    default:
      break;
  }

  return (
    <AbsoluteFill style={{ backgroundColor: TOCHI_THEME.bgDeep }}>
      <AbsoluteFill style={{ ...style, transformOrigin: "50% 50%" }}>{children}</AbsoluteFill>
      {overlay}
    </AbsoluteFill>
  );
};
