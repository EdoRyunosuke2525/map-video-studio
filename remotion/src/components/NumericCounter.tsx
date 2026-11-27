import React from "react";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { CounterConfig } from "../types";
import { FONT_SIZES, TOCHI_THEME } from "../theme";

interface NumericCounterProps {
  headline: string;
  calloutValue: string;
  calloutLabel: string;
  counter: CounterConfig;
  compact?: boolean;
  onLightBg?: boolean;
}

export const NumericCounter: React.FC<NumericCounterProps> = ({
  headline,
  calloutValue,
  calloutLabel,
  counter,
  compact = false,
  onLightBg = false,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const slide = spring({ frame, fps, config: { damping: 18, stiffness: 120 } });
  const translateY = interpolate(slide, [0, 1], [-12, 0]);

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
        top: compact ? 24 : 32,
        left: 56,
        maxWidth: compact ? 1320 : 1140,
        transform: `translateY(${translateY}px)`,
        fontFamily: TOCHI_THEME.displayFontFamily,
        zIndex: 20,
      }}
    >
      {/* Clean editorial accent bar */}
      <div
        style={{
          width: compact ? 52 : 68,
          height: compact ? 5 : 6,
          backgroundColor: onLightBg ? TOCHI_THEME.highlightRed : TOCHI_THEME.accentYellow,
          borderRadius: 3,
          marginBottom: compact ? 6 : 10,
        }}
      />
      {headline ? (
        <div
          style={{
            fontSize: compact ? 38 : FONT_SIZES.headline,
            fontWeight: TOCHI_THEME.weightBlack,
            color: onLightBg ? TOCHI_THEME.inkPrimary : TOCHI_THEME.textWhite,
            textShadow: onLightBg ? "none" : TOCHI_THEME.textOutlineStrong,
            lineHeight: 1.24,
            marginBottom: compact ? 6 : 14,
            letterSpacing: "0.01em",
          }}
        >
          {headline}
        </div>
      ) : null}

      {/* Paired key statistic pill + concise context pill (strictly on full-map / 3D Earth scenes) */}
      {!compact && (displayValue || calloutLabel) ? (
        <div style={{ display: "flex", alignItems: "center", gap: 14, flexWrap: "wrap" }}>
          {displayValue ? (
            <div
              style={{
                backgroundColor: TOCHI_THEME.accentYellow,
                color: TOCHI_THEME.inkPrimary,
                fontSize: 34,
                fontWeight: TOCHI_THEME.weightBlack,
                padding: "7px 24px",
                borderRadius: 8,
                boxShadow: "0 4px 14px rgba(0, 0, 0, 0.35)",
                border: "1.5px solid rgba(22, 32, 44, 0.25)",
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
                border: `1.5px solid ${TOCHI_THEME.surfaceBorder}`,
                fontSize: FONT_SIZES.callout,
                fontWeight: TOCHI_THEME.weightBold,
                padding: "7px 20px",
                borderRadius: 8,
                boxShadow: "0 4px 12px rgba(0, 0, 0, 0.32)",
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
