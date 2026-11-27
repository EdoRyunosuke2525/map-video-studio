import React from "react";
import { AbsoluteFill, Img, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { DiagramCallout, ImageCredit } from "../types";
import { FONT_SIZES, SAFE_AREA, TOCHI_THEME } from "../theme";

interface IllustrationDiagramViewProps {
  credit?: ImageCredit;
  caption: string;
  callouts?: DiagramCallout[];
  assetBase: string;
  durationFrames: number;
}

export const IllustrationDiagramView: React.FC<IllustrationDiagramViewProps> = ({
  credit,
  caption,
  callouts = [],
  assetBase,
  durationFrames,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const safeDur = Math.max(1, durationFrames);
  const entrance = spring({ frame, fps, config: { damping: 18, stiffness: 100 } });
  const opacity = interpolate(frame, [0, 10], [0, 1], { extrapolateRight: "clamp" });
  const subtleScale = interpolate(frame, [0, safeDur], [1.0, 1.02], { extrapolateRight: "clamp" });

  const visibleCallouts = (callouts ?? []).slice(0, 3);
  const hasCallouts = visibleCallouts.length > 0;
  const isAiOrIllustration = Boolean(
    credit?.is_ai_generated ||
      credit?.media_kind === "illustration" ||
      credit?.status === "ai_generated" ||
      credit?.status === "fallback_generated"
  );

  return (
    <AbsoluteFill
      style={{
        backgroundColor: TOCHI_THEME.paperBg,
        opacity,
        zIndex: 16,
      }}
    >
      <div
        style={{
          position: "absolute",
          left: SAFE_AREA.marginX,
          right: SAFE_AREA.marginX,
          top: SAFE_AREA.topHeaderCompact,
          bottom: SAFE_AREA.bottomReserved,
          display: "flex",
          flexDirection: "column",
          gap: 16,
          fontFamily: TOCHI_THEME.fontFamily,
        }}
      >
        {/* Main book-plate illustration stage */}
        <div
          style={{
            flex: hasCallouts ? 4.2 : 1,
            minHeight: 0,
            backgroundColor: TOCHI_THEME.paperSurface,
            border: `2px solid ${TOCHI_THEME.paperBorder}`,
            borderRadius: 14,
            overflow: "hidden",
            position: "relative",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            boxShadow: "0 12px 32px rgba(22, 32, 44, 0.10)",
            transform: `scale(${0.98 + 0.02 * entrance})`,
          }}
        >
          {credit?.local_path ? (
            <Img
              src={staticFile(`${assetBase}/${credit.local_path}`)}
              style={{
                width: "100%",
                height: "100%",
                objectFit: "contain",
                transform: `scale(${subtleScale})`,
              }}
            />
          ) : (
            <div
              style={{
                fontSize: FONT_SIZES.body,
                fontWeight: TOCHI_THEME.weightBold,
                color: TOCHI_THEME.inkSecondary,
              }}
            >
              {caption || "図解プレート"}
            </div>
          )}

          {/* Top-right honest "イメージ" badge */}
          {isAiOrIllustration ? (
            <div
              style={{
                position: "absolute",
                top: 18,
                right: 18,
                backgroundColor: TOCHI_THEME.inkPrimary,
                color: TOCHI_THEME.textWhite,
                border: `1.5px solid ${TOCHI_THEME.paperSurface}`,
                borderRadius: 8,
                padding: "6px 18px",
                fontFamily: TOCHI_THEME.displayFontFamily,
                fontSize: 22,
                fontWeight: TOCHI_THEME.weightBlack,
                letterSpacing: "0.06em",
                boxShadow: "0 4px 14px rgba(16, 24, 36, 0.28)",
              }}
            >
              イメージ
            </div>
          ) : null}

          {/* Subtle bottom-left figure caption */}
          {caption ? (
            <div
              style={{
                position: "absolute",
                left: 18,
                bottom: 16,
                backgroundColor: "rgba(252, 251, 248, 0.94)",
                border: `1.5px solid ${TOCHI_THEME.paperBorder}`,
                borderRadius: 8,
                padding: "8px 18px",
                fontFamily: TOCHI_THEME.displayFontFamily,
                fontSize: 23,
                fontWeight: TOCHI_THEME.weightBold,
                color: TOCHI_THEME.inkPrimary,
                maxWidth: "75%",
              }}
            >
              {caption}
            </div>
          ) : null}
        </div>

        {/* Optional concise 1-to-3 key callouts strip below the diagram */}
        {hasCallouts ? (
          <div
            style={{
              display: "grid",
              gridTemplateColumns: `repeat(${visibleCallouts.length}, 1fr)`,
              gap: 16,
              flexShrink: 0,
            }}
          >
            {visibleCallouts.map((item, idx) => (
              <div
                key={`${item.label}-${idx}`}
                style={{
                  backgroundColor: TOCHI_THEME.paperSurface,
                  border: item.highlight
                    ? `2px solid ${TOCHI_THEME.highlightRed}`
                    : `1.5px solid ${TOCHI_THEME.paperBorder}`,
                  borderTop: item.highlight
                    ? `5px solid ${TOCHI_THEME.highlightRed}`
                    : `5px solid ${TOCHI_THEME.accentBlue}`,
                  borderRadius: 10,
                  padding: "12px 18px",
                  boxShadow: "0 4px 14px rgba(22, 32, 44, 0.06)",
                }}
              >
                <div
                  style={{
                    fontFamily: TOCHI_THEME.displayFontFamily,
                    fontSize: FONT_SIZES.label,
                    fontWeight: TOCHI_THEME.weightBlack,
                    color: item.highlight ? TOCHI_THEME.highlightRed : TOCHI_THEME.inkPrimary,
                    lineHeight: 1.25,
                  }}
                >
                  {item.label}
                </div>
                {item.detail ? (
                  <div
                    style={{
                      marginTop: 4,
                      fontFamily: TOCHI_THEME.fontFamily,
                      fontSize: FONT_SIZES.minCaption,
                      fontWeight: TOCHI_THEME.weightMedium,
                      color: TOCHI_THEME.inkSecondary,
                      lineHeight: 1.35,
                    }}
                  >
                    {item.detail}
                  </div>
                ) : null}
              </div>
            ))}
          </div>
        ) : null}
      </div>
    </AbsoluteFill>
  );
};
