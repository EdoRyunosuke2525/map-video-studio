import React from "react";
import { useCurrentFrame } from "remotion";
import { SubtitleChunk } from "../types";
import { SAFE_AREA, TOCHI_THEME } from "../theme";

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
          top: 30,
          right: 44,
          width: 68,
          height: 68,
          borderRadius: "50%",
          backgroundColor: "rgba(11, 22, 34, 0.72)",
          border: "1.5px solid rgba(248, 250, 252, 0.34)",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          zIndex: 30,
        }}
      >
        <svg width={46} height={46} viewBox="0 0 44 44">
          <circle cx={22} cy={22} r={18} fill="none" stroke="rgba(248,250,252,0.58)" strokeWidth={1.8} />
          <circle cx={22} cy={22} r={12} fill="none" stroke="rgba(248,250,252,0.78)" strokeWidth={1.8} />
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
            border: "1.5px solid rgba(148, 163, 184, 0.35)",
            borderRadius: 16,
            padding: "14px 36px",
            fontFamily: TOCHI_THEME.displayFontFamily,
            fontSize: 40,
            fontWeight: TOCHI_THEME.weightBold,
            lineHeight: 1.38,
            textAlign: "center",
            boxShadow: "0 10px 30px rgba(0, 0, 0, 0.65)",
            zIndex: 35,
          }}
        >
          {renderHighlightedText(activeChunk.text, activeChunk.highlight_tokens)}
        </div>
      ) : null}

      {/* Bottom-left primary source pill (Medium 500 for clear weight hierarchy vs bold display) */}
      {sourceCitation ? (
        <div
          style={{
            position: "absolute",
            left: 36,
            bottom: SAFE_AREA.creditBottom,
            maxWidth: "46%",
            whiteSpace: "nowrap",
            overflow: "hidden",
            textOverflow: "ellipsis",
            backgroundColor: TOCHI_THEME.pillDark,
            border: "1px solid rgba(148, 163, 184, 0.32)",
            borderRadius: 8,
            padding: "6px 16px",
            fontFamily: TOCHI_THEME.fontFamily,
            fontSize: 19,
            fontWeight: TOCHI_THEME.weightMedium,
            color: TOCHI_THEME.textMuted,
            zIndex: 30,
          }}
        >
          {sourceCitation}
        </div>
      ) : null}

      {/* Bottom-right map / photo / literature credit pill */}
      {mapCredit ? (
        <div
          style={{
            position: "absolute",
            right: 36,
            bottom: SAFE_AREA.creditBottom,
            maxWidth: "46%",
            whiteSpace: "nowrap",
            overflow: "hidden",
            textOverflow: "ellipsis",
            backgroundColor: TOCHI_THEME.pillDark,
            border: "1px solid rgba(148, 163, 184, 0.32)",
            borderRadius: 8,
            padding: "6px 16px",
            fontFamily: TOCHI_THEME.fontFamily,
            fontSize: 19,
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
