import React from "react";
import { useCurrentFrame } from "remotion";
import { SubtitleChunk } from "../types";
import { FONT_SIZES, SAFE_AREA, TOCHI_THEME } from "../theme";

interface TelopSubtitleProps {
  chunks: SubtitleChunk[];
  sourceCitation: string;
  mapCredit: string;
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
          color: isHit ? TOCHI_THEME.accentYellow : TOCHI_THEME.textWhite,
          fontWeight: isHit ? TOCHI_THEME.weightBlack : TOCHI_THEME.weightBold,
          textShadow: isHit ? TOCHI_THEME.textOutlineDark : "none",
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
}) => {
  const frame = useCurrentFrame();
  const activeChunk = chunks.find((c) => frame >= c.start_frame && frame <= c.end_frame);

  return (
    <>
      {/* Top-right contour watermark matching @tochinoriyuu */}
      <div
        style={{
          position: "absolute",
          top: 26,
          right: 44,
          width: 64,
          height: 64,
          borderRadius: "50%",
          backgroundColor: "rgba(16, 24, 36, 0.78)",
          border: `1.5px solid ${TOCHI_THEME.surfaceBorder}`,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          zIndex: 30,
        }}
      >
        <svg width={44} height={44} viewBox="0 0 44 44">
          <circle cx={22} cy={22} r={18} fill="none" stroke="rgba(246,247,249,0.55)" strokeWidth={1.8} />
          <circle cx={22} cy={22} r={12} fill="none" stroke="rgba(246,247,249,0.78)" strokeWidth={1.8} />
          <circle cx={22} cy={22} r={5} fill={TOCHI_THEME.accentYellow} />
        </svg>
      </div>

      {/* Bottom-center dark pill subtitle */}
      {activeChunk ? (
        <div
          style={{
            position: "absolute",
            left: "50%",
            bottom: SAFE_AREA.subtitleBottom,
            transform: "translateX(-50%)",
            maxWidth: 1480,
            backgroundColor: TOCHI_THEME.subtitleBg,
            border: `1.5px solid ${TOCHI_THEME.surfaceBorder}`,
            borderRadius: 12,
            padding: "13px 34px",
            fontFamily: TOCHI_THEME.displayFontFamily,
            fontSize: FONT_SIZES.subtitle,
            fontWeight: TOCHI_THEME.weightBold,
            lineHeight: 1.38,
            textAlign: "center",
            boxShadow: "0 8px 24px rgba(0, 0, 0, 0.45)",
            zIndex: 35,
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
            backgroundColor: TOCHI_THEME.pillDark,
            border: `1px solid ${TOCHI_THEME.surfaceBorder}`,
            borderRadius: 7,
            padding: "6px 16px",
            fontFamily: TOCHI_THEME.fontFamily,
            fontSize: FONT_SIZES.minCaption,
            fontWeight: TOCHI_THEME.weightMedium,
            color: TOCHI_THEME.textMuted,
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
            backgroundColor: TOCHI_THEME.pillDark,
            border: `1px solid ${TOCHI_THEME.surfaceBorder}`,
            borderRadius: 7,
            padding: "6px 16px",
            fontFamily: TOCHI_THEME.fontFamily,
            fontSize: FONT_SIZES.minCaption,
            fontWeight: TOCHI_THEME.weightMedium,
            color: TOCHI_THEME.textMuted,
            zIndex: 30,
          }}
        >
          {mapCredit}
        </div>
      ) : null}
    </>
  );
};
