import React from "react";
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { TOCHI_THEME } from "../theme";
import { fitTextToBox } from "../utils/textFit";

interface ChapterCardProps {
  chapterNo: number;
  title: string;
  subtitle: string;
  itemIndex?: number;
  itemTotal?: number;
  itemLabel?: string;
}

export const ChapterCard: React.FC<ChapterCardProps> = ({
  chapterNo,
  title,
  subtitle,
  itemIndex,
  itemTotal,
  itemLabel,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const slideIn = spring({
    frame,
    fps,
    config: { damping: 18, stiffness: 110 },
  });

  const opacity = interpolate(frame, [0, 8], [0, 1], { extrapolateRight: "clamp" });
  const barScaleY = interpolate(slideIn, [0, 1], [0.2, 1]);
  const textX = interpolate(slideIn, [0, 1], [-40, 0]);
  // Long chapter titles used to wrap into 3+ lines at a fixed 72px; fit to ≤2 lines instead.
  const titleFit = fitTextToBox(title || "", { maxWidthPx: 1220, maxLines: 2, maxFontPx: 72, minFontPx: 50 });
  const subtitleFit = fitTextToBox(subtitle || "", { maxWidthPx: 1220, maxLines: 2, maxFontPx: 36, minFontPx: 28 });
  const showChapterEyebrow = !(itemIndex && itemTotal) && chapterNo > 0 && chapterNo < 90;
  const eyebrowIn = interpolate(frame, [4, 14], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" });

  return (
    <AbsoluteFill
      style={{
        background: `radial-gradient(circle at 70% 45%, ${TOCHI_THEME.oceanBlue} 0%, ${TOCHI_THEME.bgDeep} 72%)`,
        fontFamily: TOCHI_THEME.displayFontFamily,
        justifyContent: "center",
        padding: "0 130px",
        opacity,
        overflow: "hidden",
      }}
    >
      {/* Faint contour circles backdrop */}
      <svg
        width={1920}
        height={1080}
        viewBox="0 0 1920 1080"
        style={{ position: "absolute", inset: 0, opacity: 0.16 }}
      >
        {[240, 380, 520, 680, 860].map((r) => (
          <circle
            key={r}
            cx={1420}
            cy={540}
            r={r}
            fill="none"
            stroke={TOCHI_THEME.landBorder}
            strokeWidth={2}
            strokeDasharray={r % 160 === 0 ? "12 10" : undefined}
          />
        ))}
      </svg>

      {/* Large faint circular chapter watermark on the right */}
      <div
        style={{
          position: "absolute",
          right: 140,
          top: "50%",
          transform: "translateY(-50%)",
          width: 420,
          height: 420,
          borderRadius: "50%",
          border: "8px solid rgba(248, 250, 252, 0.08)",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          fontSize: 220,
          fontWeight: 900,
          color: "rgba(248, 250, 252, 0.07)",
        }}
      >
        {itemIndex && itemTotal ? `${itemIndex}` : chapterNo > 0 && chapterNo < 90 ? chapterNo : "★"}
      </div>

      {/* Left vertical yellow bar + bold title */}
      <div style={{ display: "flex", alignItems: "stretch", gap: 36, zIndex: 2 }}>
        <div
          style={{
            width: 14,
            borderRadius: 6,
            backgroundColor: TOCHI_THEME.accentYellow,
            transform: `scaleY(${barScaleY})`,
            transformOrigin: "top",
          }}
        />
        <div style={{ transform: `translateX(${textX}px)`, maxWidth: 1220 }}>
          {itemIndex && itemTotal ? (
            <div
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: 12,
                backgroundColor: TOCHI_THEME.accentYellow,
                color: TOCHI_THEME.inkPrimary,
                borderRadius: 999,
                padding: "6px 22px",
                fontSize: 26,
                fontWeight: TOCHI_THEME.weightBlack,
                marginBottom: 18,
                boxShadow: "0 6px 16px rgba(0, 0, 0, 0.35)",
              }}
            >
              <span>{itemLabel || `第${itemIndex}選 / 全${itemTotal}選`}</span>
            </div>
          ) : null}
          {showChapterEyebrow ? (
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: 14,
                marginBottom: 14,
                opacity: eyebrowIn,
                fontSize: 28,
                fontWeight: TOCHI_THEME.weightBlack,
                letterSpacing: "0.12em",
                color: TOCHI_THEME.accentYellow,
              }}
            >
              <span>{`CHAPTER ${String(chapterNo).padStart(2, "0")}`}</span>
              <span style={{ width: 48, height: 3, backgroundColor: TOCHI_THEME.accentYellow, opacity: 0.7 }} />
              <span style={{ letterSpacing: "0.04em" }}>{`第${chapterNo}章`}</span>
            </div>
          ) : null}
          <div
            style={{
              fontSize: titleFit.fontSize,
              fontWeight: TOCHI_THEME.weightBlack,
              color: TOCHI_THEME.textWhite,
              lineHeight: 1.26,
              textShadow: TOCHI_THEME.textOutlineStrong,
            }}
          >
            {titleFit.lines.map((ln, i) => (
              <div key={i}>{ln}</div>
            ))}
          </div>
          {subtitleFit.lines.length ? (
            <div
              style={{
                marginTop: 24,
                fontSize: subtitleFit.fontSize,
                fontWeight: TOCHI_THEME.weightMedium,
                fontFamily: TOCHI_THEME.fontFamily,
                color: TOCHI_THEME.textMuted,
              }}
            >
              {subtitleFit.lines.map((ln, i) => (
                <div key={i}>{ln}</div>
              ))}
            </div>
          ) : null}
          {itemIndex && itemTotal ? (
            <div style={{ display: "flex", alignItems: "center", gap: 10, marginTop: 26 }}>
              {Array.from({ length: Math.min(12, itemTotal) }, (_, i) => {
                const active = i + 1 === itemIndex;
                const passed = i + 1 < itemIndex;
                return (
                  <div
                    key={i}
                    style={{
                      width: active ? 40 : 18,
                      height: 10,
                      borderRadius: 999,
                      backgroundColor: active
                        ? TOCHI_THEME.accentYellow
                        : passed
                          ? "rgba(253, 224, 71, 0.52)"
                          : "rgba(255, 255, 255, 0.22)",
                    }}
                  />
                );
              })}
            </div>
          ) : null}
        </div>
      </div>
    </AbsoluteFill>
  );
};
