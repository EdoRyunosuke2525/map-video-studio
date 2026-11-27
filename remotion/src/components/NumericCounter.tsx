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
        top: compact ? 28 : 42,
        left: 52,
        maxWidth: compact ? 1320 : 1120,
        transform: `translateY(${translateY}px)`,
        fontFamily: TOCHI_THEME.fontFamily,
        zIndex: 20,
      }}
    >
      {/* Yellow accent bar + bold headline */}
      <div
        style={{
          width: compact ? 48 : 64,
          height: compact ? 5 : 6,
          backgroundColor: TOCHI_THEME.accentYellow,
          borderRadius: 3,
          marginBottom: compact ? 6 : 10,
        }}
      />
      {headline ? (
        <div
          style={{
            fontSize: compact ? 30 : 40,
            fontWeight: 900,
            color: TOCHI_THEME.textWhite,
            textShadow: "0 4px 14px rgba(0, 0, 0, 0.85)",
            lineHeight: 1.25,
            marginBottom: compact ? 8 : 16,
          }}
        >
          {headline}
        </div>
      ) : null}

      {/* Paired yellow value pill + navy context pill */}
      {!compact && (displayValue || calloutLabel) ? (
        <div style={{ display: "flex", alignItems: "center", gap: 12, flexWrap: "wrap" }}>
          {displayValue ? (
            <div
              style={{
                backgroundColor: TOCHI_THEME.accentYellow,
                color: "#0F172A",
                fontSize: 30,
                fontWeight: 900,
                padding: "8px 22px",
                borderRadius: 999,
                boxShadow: "0 6px 18px rgba(0, 0, 0, 0.45)",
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
                border: "1px solid rgba(248, 250, 252, 0.25)",
                fontSize: 24,
                fontWeight: 700,
                padding: "8px 20px",
                borderRadius: 999,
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
