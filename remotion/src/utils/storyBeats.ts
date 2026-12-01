import { StoryBeat } from "../types";

/**
 * Default retention-cue labels shown as a small pill above a scene headline.
 * Only beats that change how the viewer should listen get a badge; ordinary
 * evidence/episode scenes stay clean. Keep in sync with prompts/script.md (beat_badge).
 */
export const STORY_BEAT_BADGES: Partial<Record<StoryBeat, string>> = {
  viewer_question: "Q. 考えてみよう",
  misconception: "よくある誤解",
  twist: "意外な事実",
  rehook: "ここからが核心",
  aha_reveal: "答え",
  counter_argument: "別の見方",
  conclusion: "まとめ",
};

/** Explicit `beat_badge` wins ("" hides); otherwise derive from story_beat. */
export const resolveBeatBadge = (explicit: string | undefined, beat: StoryBeat | undefined): string => {
  if (typeof explicit === "string") return explicit.trim().slice(0, 12);
  return beat ? STORY_BEAT_BADGES[beat] ?? "" : "";
};
