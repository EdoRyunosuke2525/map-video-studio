import React from "react";
import { useCurrentFrame } from "remotion";
import { SubtitleChunk } from "../types";
import { FONT_SIZES, SAFE_AREA, TOCHI_THEME } from "../theme";

export const SUBTITLE_SCRIM_HEIGHT = 230;

interface TelopSubtitleProps {
  chunks: SubtitleChunk[];
  sourceCitation: string;
  mapCredit: string;
  hideWatermark?: boolean;
}

function renderHighlightedText(text: string, tokens: string[]): React.ReactNode {
  const validTokens = tokens.filter((t) => t && t.trim().length > 0);
  if (validTokens.length === 0) return text;

  const escaped = validTokens.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const regex = new RegExp(`(${escaped.join("|")})`, "g");
  const parts = text.split(regex);

  return parts.map((part, idx) => {
    const isHit = validTokens.includes(part);
    return (
      <span
        key={`${part}-${idx}`}
        style={{
          color: isHit ? "#FDE047" : "#FFFFFF",
          fontWeight: TOCHI_THEME.weightBlack,
        }}
      >
        {part}
      </span>
    );
  });
}

export const TelopSubtitle: React.FC<TelopSubtitleProps> = ({
  chunks,
  sourceCitation,
  mapCredit,
  hideWatermark = false,
}) => {
  const frame = useCurrentFrame();
  const activeChunk = chunks.find((c, idx) =>
    idx === chunks.length - 1
      ? frame >= c.start_frame && frame <= c.end_frame
      : frame >= c.start_frame && frame < c.end_frame
  );

  return (
    <>
      {/* Top-right contour watermark matching @tochinoriyuu */}
      {!hideWatermark ? (
        <div
          style={{
            position: "absolute",
            top: 26,
            right: 44,
            width: 60,
            height: 60,
            borderRadius: "50%",
            backgroundColor: "rgba(16, 24, 36, 0.72)",
            border: `1.5px solid ${TOCHI_THEME.surfaceBorder}`,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            zIndex: 30,
          }}
        >
          <svg width={42} height={42} viewBox="0 0 44 44">
            <circle cx={22} cy={22} r={18} fill="none" stroke="rgba(246,247,249,0.52)" strokeWidth={1.8} />
            <circle cx={22} cy={22} r={12} fill="none" stroke="rgba(246,247,249,0.75)" strokeWidth={1.8} />
            <circle cx={22} cy={22} r={5} fill={TOCHI_THEME.accentYellow} />
          </svg>
        </div>
      ) : null}

      {/* Soft bottom scrim: keeps the burned-in subtitle and the credit pills readable on bright
          relief maps / paper charts (TV + phone viewing, 71 % captions off) without a hard box. */}
      {activeChunk || sourceCitation || mapCredit ? (
        <div
          style={{
            position: "absolute",
            left: 0,
            right: 0,
            bottom: 0,
            height: SUBTITLE_SCRIM_HEIGHT,
            background:
              "linear-gradient(to top, rgba(8, 12, 20, 0.42) 0%, rgba(8, 12, 20, 0.22) 45%, rgba(8, 12, 20, 0) 100%)",
            zIndex: 29,
            pointerEvents: "none",
          }}
        />
      ) : null}

      {/* Bottom-center pop outlined subtitle (TV documentary style without heavy dark box) */}
      {activeChunk ? (
        <div
          style={{
            position: "absolute",
            left: "50%",
            bottom: SAFE_AREA.subtitleBottom,
            transform: "translateX(-50%)",
            maxWidth: 1580,
            width: "88%",
            padding: "4px 18px",
            fontFamily: TOCHI_THEME.subtitleFontFamily,
            fontSize: FONT_SIZES.subtitle,
            fontWeight: TOCHI_THEME.weightBlack,
            color: "#FFFFFF",
            lineHeight: 1.36,
            letterSpacing: "0.02em",
            textAlign: "center",
            WebkitTextStroke: "10px rgba(10, 16, 26, 0.94)",
            paintOrder: "stroke fill",
            textShadow: TOCHI_THEME.subtitleStrokeShadow,
            zIndex: 35,
            pointerEvents: "none",
          }}
        >
          {renderHighlightedText(activeChunk.text, activeChunk.highlight_tokens)}
        </div>
      ) : null}

      {/* Bottom-left primary source pill */}
      {sourceCitation ? (
        <div
          style={{
            position: "absolute",
            left: 36,
            bottom: SAFE_AREA.creditBottom,
            maxWidth: "45%",
            whiteSpace: "nowrap",
            overflow: "hidden",
            textOverflow: "ellipsis",
            backgroundColor: "rgba(14, 22, 34, 0.72)",
            border: "1px solid rgba(226, 232, 240, 0.16)",
            borderRadius: 6,
            padding: "4px 14px",
            fontFamily: TOCHI_THEME.fontFamily,
            fontSize: FONT_SIZES.minCaption,
            fontWeight: TOCHI_THEME.weightMedium,
            color: "rgba(226, 232, 240, 0.88)",
            zIndex: 30,
          }}
        >
          {sourceCitation}
        </div>
      ) : null}

      {/* Bottom-right map / photo / literature / illustration credit pill */}
      {mapCredit ? (
        <div
          style={{
            position: "absolute",
            right: 36,
            bottom: SAFE_AREA.creditBottom,
            maxWidth: "45%",
            whiteSpace: "nowrap",
            overflow: "hidden",
            textOverflow: "ellipsis",
            backgroundColor: "rgba(14, 22, 34, 0.72)",
            border: "1px solid rgba(226, 232, 240, 0.16)",
            borderRadius: 6,
            padding: "4px 14px",
            fontFamily: TOCHI_THEME.fontFamily,
            fontSize: FONT_SIZES.minCaption,
            fontWeight: TOCHI_THEME.weightMedium,
            color: "rgba(226, 232, 240, 0.88)",
            zIndex: 30,
          }}
        >
          {mapCredit}
        </div>
      ) : null}
    </>
  );
};
