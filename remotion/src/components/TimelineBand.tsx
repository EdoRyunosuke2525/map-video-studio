import React from "react";
import { interpolate, useCurrentFrame } from "remotion";
import { TimelineEvent } from "../types";
import { TOCHI_THEME } from "../theme";

interface TimelineBandProps {
  events: TimelineEvent[];
}

export const TimelineBand: React.FC<TimelineBandProps> = ({ events }) => {
  const frame = useCurrentFrame();
  if (!events || events.length === 0) return null;

  const lineProgress = interpolate(frame, [4, 40], [0, 100], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <div
      style={{
        position: "absolute",
        left: 72,
        right: 72,
        top: 250,
        bottom: 210,
        backgroundColor: "rgba(11, 22, 34, 0.92)",
        border: "2px solid rgba(148, 163, 184, 0.28)",
        borderRadius: 18,
        padding: "36px 44px",
        fontFamily: TOCHI_THEME.fontFamily,
        display: "flex",
        flexDirection: "column",
        justifyContent: "center",
      }}
    >
      {/* Horizontal timeline bar */}
      <div
        style={{
          position: "relative",
          height: 8,
          backgroundColor: "rgba(148, 163, 184, 0.25)",
          borderRadius: 4,
          marginBottom: 42,
        }}
      >
        <div
          style={{
            height: "100%",
            width: `${lineProgress}%`,
            background: `linear-gradient(90deg, ${TOCHI_THEME.accentCyan}, ${TOCHI_THEME.accentYellow})`,
            borderRadius: 4,
          }}
        />
      </div>

      {/* Event cards */}
      <div
        style={{
          display: "grid",
          gridTemplateColumns: `repeat(${Math.min(events.length, 5)}, 1fr)`,
          gap: 20,
        }}
      >
        {events.slice(0, 5).map((ev, idx) => {
          const opacity = interpolate(frame, [idx * 8, idx * 8 + 14], [0, 1], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
          });
          return (
            <div
              key={`${ev.year}-${idx}`}
              style={{
                opacity,
                backgroundColor: ev.highlight
                  ? "rgba(234, 88, 12, 0.2)"
                  : "rgba(30, 41, 59, 0.85)",
                border: ev.highlight
                  ? `2px solid ${TOCHI_THEME.accentYellow}`
                  : "1px solid rgba(148, 163, 184, 0.28)",
                borderRadius: 14,
                padding: "20px 18px",
              }}
            >
              <div
                style={{
                  display: "inline-block",
                  backgroundColor: ev.highlight
                    ? TOCHI_THEME.accentYellow
                    : TOCHI_THEME.oceanGlow,
                  color: ev.highlight ? "#0F172A" : TOCHI_THEME.textWhite,
                  fontWeight: 900,
                  fontSize: 22,
                  padding: "4px 14px",
                  borderRadius: 999,
                  marginBottom: 14,
                }}
              >
                {ev.year}
              </div>
              <div
                style={{
                  fontSize: 23,
                  fontWeight: 800,
                  color: TOCHI_THEME.textWhite,
                  lineHeight: 1.35,
                  marginBottom: 10,
                }}
              >
                {ev.title}
              </div>
              <div
                style={{
                  fontSize: 18,
                  color: TOCHI_THEME.textMuted,
                  lineHeight: 1.5,
                }}
              >
                {ev.detail}
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );
};
