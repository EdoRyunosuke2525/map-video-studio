import React from "react";
import { useCurrentFrame } from "remotion";
import { TOCHI_THEME } from "../theme";
import { SceneTiming } from "../types";

export interface ChapterSpan {
  chapterNo: number;
  startFrame: number;
  endFrame: number;
}

/** Collapse consecutive scenes of the same chapter into [start, end) frame spans. */
export const buildChapterSpans = (scenes: SceneTiming[]): ChapterSpan[] => {
  const spans: ChapterSpan[] = [];
  for (const sc of scenes) {
    const end = sc.start_frame + sc.duration_frames;
    const last = spans[spans.length - 1];
    if (last && last.chapterNo === sc.chapter_no && !sc.show_chapter_card) {
      last.endFrame = Math.max(last.endFrame, end);
    } else {
      spans.push({ chapterNo: sc.chapter_no, startFrame: sc.start_frame, endFrame: end });
    }
  }
  return spans;
};

/**
 * Thin segmented progress bar along the top edge: one segment per chapter, the current one
 * filled in accent yellow. Gives long-form viewers a sense of "where am I / how much is left"
 * (a known retention aid) without competing with the map or headline (6 px, top edge only).
 */
export const ChapterProgressBar: React.FC<{ spans: ChapterSpan[]; hidden?: boolean }> = ({ spans, hidden }) => {
  const frame = useCurrentFrame();
  if (hidden || spans.length < 2) return null;
  const total = Math.max(1, spans[spans.length - 1].endFrame - spans[0].startFrame);
  const origin = spans[0].startFrame;
  const gap = 4;
  return (
    <div
      style={{
        position: "absolute",
        left: 0,
        top: 0,
        width: 1920,
        height: 6,
        display: "flex",
        gap,
        zIndex: 40,
        pointerEvents: "none",
      }}
    >
      {spans.map((sp) => {
        const widthPct = ((sp.endFrame - sp.startFrame) / total) * 100;
        const fill = Math.max(0, Math.min(1, (frame - sp.startFrame) / Math.max(1, sp.endFrame - sp.startFrame)));
        const active = frame >= sp.startFrame && frame < sp.endFrame;
        return (
          <div
            key={`${sp.chapterNo}-${sp.startFrame - origin}`}
            style={{
              flex: `0 0 calc(${widthPct}% - ${gap}px)`,
              height: "100%",
              backgroundColor: "rgba(16, 24, 36, 0.55)",
              overflow: "hidden",
            }}
          >
            <div
              style={{
                width: `${fill * 100}%`,
                height: "100%",
                backgroundColor: active ? TOCHI_THEME.accentYellow : "rgba(229, 179, 36, 0.62)",
              }}
            />
          </div>
        );
      })}
    </div>
  );
};
