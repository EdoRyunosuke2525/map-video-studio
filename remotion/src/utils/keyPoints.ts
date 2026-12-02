import { SubtitleChunk } from "../types";

export interface KeyPointCue {
  text: string;
  /** Frame (relative to the scene content sequence) at which the point is spoken. */
  revealFrame: number;
}

/**
 * Narration-synced key points for side panels: each highlight token appears when the
 * subtitle chunk that first contains it starts. Tokens never spoken are dropped (unless
 * none are spoken, then all appear staggered at the start).
 */
export const buildKeyPointCues = (
  tokens: string[] | undefined,
  chunks: SubtitleChunk[] | undefined,
  offsetFrames: number,
  maxPoints = 4
): KeyPointCue[] => {
  const unique: string[] = [];
  for (const raw of tokens ?? []) {
    const token = (raw || "").trim();
    if (!token || token.length > 28 || unique.includes(token)) continue;
    if (unique.some((u) => u.includes(token))) continue;
    unique.push(token);
  }
  const spoken: KeyPointCue[] = [];
  for (const token of unique) {
    const chunk = (chunks ?? []).find((c) => (c.text || "").includes(token));
    if (chunk) spoken.push({ text: token, revealFrame: Math.max(0, chunk.start_frame - offsetFrames) });
  }
  const cues = spoken.length
    ? spoken.sort((a, b) => a.revealFrame - b.revealFrame)
    : unique.map((text, idx) => ({ text, revealFrame: 12 + idx * 10 }));
  return cues.slice(0, maxPoints);
};
