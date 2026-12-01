import React from "react";
import { Easing, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { CounterConfig } from "../types";
import { FONT_SIZES, TOCHI_THEME } from "../theme";
import { fitTextToBox } from "../utils/textFit";

/** Counter roll-up window (frames). Ends with a short landing "pop" so the number registers. */
export const COUNTER_START_FRAME = 4;
export const COUNTER_END_FRAME = 42;

interface NumericCounterProps {
  headline: string;
  calloutValue: string;
  calloutLabel: string;
  counter: CounterConfig;
  compact?: boolean;
  onLightBg?: boolean;
  /** Retention cue pill (e.g. "Q. 考えてみよう") shown in place of the accent bar. */
  badge?: string;
}

export const NumericCounter: React.FC<NumericCounterProps> = ({
  headline,
  calloutValue,
  calloutLabel,
  counter,
  compact = false,
  onLightBg = false,
  badge = "",
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const slide = spring({ frame, fps, config: { damping: 18, stiffness: 120 } });
  const translateY = interpolate(slide, [0, 1], [-12, 0]);

  let displayValue = calloutValue;
  if (counter?.enabled) {
    // Ease-out roll-up: digits spin fast first and settle on the final value (reads as "counting").
    const progress = interpolate(frame, [COUNTER_START_FRAME, COUNTER_END_FRAME], [0, 1], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
      easing: Easing.out(Easing.cubic),
    });
    const rawVal = counter.start_value + (counter.end_value - counter.start_value) * progress;
    const formatted =
      counter.decimals > 0
        ? rawVal.toFixed(counter.decimals)
        : Math.round(rawVal).toLocaleString();
    displayValue = `${counter.prefix}${formatted}${counter.suffix}`;
  }

  // Landing pop + glow once the counter reaches its final value (or as the pill appears).
  const landAt = counter?.enabled ? COUNTER_END_FRAME : 8;
  const landPop = interpolate(frame, [landAt, landAt + 5, landAt + 12], [1, 1.1, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const landGlow = interpolate(frame, [landAt, landAt + 4, landAt + 22], [0, 1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  // Headline never exceeds two lines (long LLM headlines used to wrap to 3+ lines over the map).
  const headlineFit = fitTextToBox(headline || "", {
    maxWidthPx: compact ? 1320 : 1140,
    maxLines: 2,
    maxFontPx: compact ? 38 : FONT_SIZES.headline,
    minFontPx: compact ? 30 : 34,
  });
  const badgeText = (badge || "").trim();
  const badgeIn = spring({ frame: frame - 2, fps, config: { damping: 13, stiffness: 170 } });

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
      {badgeText ? (
        /* Story-beat cue pill replaces the accent bar (same slot, so map label obstacles still hold) */
        <div
          style={{
            display: "inline-block",
            backgroundColor: onLightBg ? TOCHI_THEME.highlightRed : TOCHI_THEME.accentYellow,
            color: onLightBg ? TOCHI_THEME.textWhite : TOCHI_THEME.inkPrimary,
            fontSize: compact ? 21 : 23,
            fontWeight: TOCHI_THEME.weightBlack,
            lineHeight: 1.2,
            padding: compact ? "3px 14px" : "4px 16px",
            borderRadius: 999,
            marginBottom: compact ? 6 : 10,
            boxShadow: "0 4px 12px rgba(0, 0, 0, 0.35)",
            transform: `scale(${0.6 + 0.4 * badgeIn})`,
            transformOrigin: "0% 50%",
            opacity: Math.min(1, badgeIn * 1.6),
            whiteSpace: "nowrap",
          }}
        >
          {badgeText}
        </div>
      ) : (
        /* Clean editorial accent bar */
        <div
          style={{
            width: compact ? 52 : 68,
            height: compact ? 5 : 6,
            backgroundColor: onLightBg ? TOCHI_THEME.highlightRed : TOCHI_THEME.accentYellow,
            borderRadius: 3,
            marginBottom: compact ? 6 : 10,
          }}
        />
      )}
      {headlineFit.lines.length ? (
        <div
          style={{
            fontSize: headlineFit.fontSize,
            fontWeight: TOCHI_THEME.weightBlack,
            color: onLightBg ? TOCHI_THEME.inkPrimary : TOCHI_THEME.textWhite,
            textShadow: onLightBg ? "none" : TOCHI_THEME.textOutlineStrong,
            lineHeight: 1.24,
            marginBottom: compact ? 6 : 14,
            letterSpacing: "0.01em",
          }}
        >
          {headlineFit.lines.map((ln, i) => (
            <div key={i}>{ln}</div>
          ))}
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
                boxShadow: `0 4px 14px rgba(0, 0, 0, 0.35), 0 0 ${Math.round(28 * landGlow)}px rgba(253, 224, 71, ${0.85 * landGlow})`,
                border: "1.5px solid rgba(22, 32, 44, 0.25)",
                transform: `scale(${landPop})`,
                transformOrigin: "0% 50%",
                fontVariantNumeric: "tabular-nums",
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
