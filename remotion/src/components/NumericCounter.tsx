import React from "react";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { CounterConfig } from "../types";
import { TOCHI_THEME } from "../theme";

interface NumericCounterProps {
  headline: string;
  calloutValue: string;
  calloutLabel: string;
  counter: CounterConfig;
  compact?: boolean;
}

export const NumericCounter: React.FC<NumericCounterProps> = ({
  headline,
  calloutValue,
  calloutLabel,
  counter,
  compact = false,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const slide = spring({ frame, fps, config: { damping: 18, stiffness: 120 } });
  const translateY = interpolate(slide, [0, 1], [-16, 0]);

  let displayValue = calloutValue;
  if (counter?.enabled) {
    const progress = interpolate(frame, [4, 42], [0, 1], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    });
    const rawVal = counter.start_value + (counter.end_value - counter.start_value) * progress;
    const formatted =
      counter.decimals > 0
        ? rawVal.toFixed(counter.decimals)
        : Math.round(rawVal).toLocaleString();
    displayValue = `${counter.prefix}${formatted}${counter.suffix}`;
  }

  return (
    <div
      style={{
        position: "absolute",
        top: compact ? 24 : 34,
        left: 56,
        maxWidth: compact ? 1320 : 1140,
        transform: `translateY(${translateY}px)`,
        fontFamily: TOCHI_THEME.displayFontFamily,
        zIndex: 20,
      }}
    >
      {/* Yellow accent bar + bold headline */}
      <div
        style={{
          width: compact ? 52 : 70,
          height: compact ? 5 : 7,
          backgroundColor: TOCHI_THEME.accentYellow,
          borderRadius: 4,
          marginBottom: compact ? 6 : 10,
        }}
      />
      {headline ? (
        <div
          style={{
            fontSize: compact ? 36 : 46,
            fontWeight: TOCHI_THEME.weightBlack,
            color: TOCHI_THEME.textWhite,
            textShadow: TOCHI_THEME.textOutlineStrong,
            lineHeight: 1.24,
            marginBottom: compact ? 8 : 14,
            letterSpacing: "0.01em",
          }}
        >
          {headline}
        </div>
      ) : null}

      {/* Paired yellow value pill + navy context pill */}
      {!compact && (displayValue || calloutLabel) ? (
        <div style={{ display: "flex", alignItems: "center", gap: 14, flexWrap: "wrap" }}>
          {displayValue ? (
            <div
              style={{
                backgroundColor: TOCHI_THEME.accentYellow,
                color: "#0F172A",
                fontSize: 36,
                fontWeight: TOCHI_THEME.weightBlack,
                padding: "8px 26px",
                borderRadius: 999,
                boxShadow: "0 8px 22px rgba(0, 0, 0, 0.5)",
                border: "2px solid rgba(15, 23, 42, 0.25)",
              }}
            >
              {displayValue}
            </div>
          ) : null}
          {calloutLabel ? (
            <div
              style={{
                backgroundColor: TOCHI_THEME.pillDark,
                color: TOCHI_THEME.textWhite,
                border: "2px solid rgba(248, 250, 252, 0.35)",
                fontSize: 28,
                fontWeight: 800,
                padding: "8px 22px",
                borderRadius: 999,
                boxShadow: "0 6px 18px rgba(0, 0, 0, 0.45)",
              }}
            >
              {calloutLabel}
            </div>
          ) : null}
        </div>
      ) : null}
    </div>
  );
};
