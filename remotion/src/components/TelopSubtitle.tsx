import React from "react";
import { useCurrentFrame } from "remotion";
import { SubtitleChunk } from "../types";
import { TOCHI_THEME } from "../theme";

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
          top: 34,
          right: 44,
          width: 64,
          height: 64,
          borderRadius: "50%",
          backgroundColor: "rgba(11, 22, 34, 0.65)",
          border: "1px solid rgba(248, 250, 252, 0.28)",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          zIndex: 30,
        }}
      >
        <svg width={44} height={44} viewBox="0 0 44 44">
          <circle cx={22} cy={22} r={18} fill="none" stroke="rgba(248,250,252,0.55)" strokeWidth={1.8} />
          <circle cx={22} cy={22} r={12} fill="none" stroke="rgba(248,250,252,0.75)" strokeWidth={1.8} />
          <circle cx={22} cy={22} r={5} fill={TOCHI_THEME.accentYellow} />
        </svg>
      </div>

      {/* Bottom-center dark pill subtitle */}
      {activeChunk ? (
        <div
          style={{
            position: "absolute",
            left: "50%",
            bottom: 62,
            transform: "translateX(-50%)",
            maxWidth: 1360,
            backgroundColor: TOCHI_THEME.subtitleBg,
            borderRadius: 14,
            padding: "12px 30px",
            fontFamily: TOCHI_THEME.fontFamily,
            fontSize: 34,
            fontWeight: 800,
            lineHeight: 1.42,
            textAlign: "center",
            boxShadow: "0 8px 26px rgba(0, 0, 0, 0.55)",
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
            bottom: 20,
            maxWidth: "46%",
            whiteSpace: "nowrap",
            overflow: "hidden",
            textOverflow: "ellipsis",
            backgroundColor: TOCHI_THEME.pillDark,
            border: "1px solid rgba(148, 163, 184, 0.25)",
            borderRadius: 8,
            padding: "5px 14px",
            fontFamily: TOCHI_THEME.fontFamily,
            fontSize: 16,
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
            bottom: 20,
            maxWidth: "46%",
            whiteSpace: "nowrap",
            overflow: "hidden",
            textOverflow: "ellipsis",
            backgroundColor: TOCHI_THEME.pillDark,
            border: "1px solid rgba(148, 163, 184, 0.25)",
            borderRadius: 8,
            padding: "5px 14px",
            fontFamily: TOCHI_THEME.fontFamily,
            fontSize: 16,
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
