import React from "react";
import { FONT_SIZES, TOCHI_THEME } from "../theme";

interface ElevationLayerProps {
  visible: boolean;
}

const BANDS = [
  { label: "0〜50m（低地・沖積平野）", color: TOCHI_THEME.lowlandGreen },
  { label: "50〜200m（盆地・段丘）", color: TOCHI_THEME.midlandOlive },
  { label: "200m以上（丘陵・山地）", color: TOCHI_THEME.highlandBrown },
];

export const ElevationLayer: React.FC<ElevationLayerProps> = ({ visible }) => {
  if (!visible) return null;

  return (
    <div
      style={{
        position: "absolute",
        right: 44,
        top: 232,
        backgroundColor: TOCHI_THEME.pillDark,
        border: "1.5px solid rgba(148, 163, 184, 0.42)",
        borderRadius: 14,
        padding: "16px 22px",
        fontFamily: TOCHI_THEME.displayFontFamily,
        color: TOCHI_THEME.textWhite,
        width: 365,
        boxShadow: "0 12px 32px rgba(0, 0, 0, 0.55)",
        zIndex: 22,
      }}
    >
      <div
        style={{
          fontSize: 23,
          fontWeight: TOCHI_THEME.weightBlack,
          color: TOCHI_THEME.accentYellow,
          marginBottom: 12,
        }}
      >
        標高・地形区分（模式）
      </div>
      <div style={{ display: "flex", flexDirection: "column", gap: 10 }}>
        {BANDS.map((band) => (
          <div key={band.label} style={{ display: "flex", alignItems: "center", gap: 12 }}>
            <span
              style={{
                width: 24,
                height: 18,
                borderRadius: 4,
                backgroundColor: band.color,
                border: "1.5px solid rgba(255,255,255,0.55)",
                display: "inline-block",
                flexShrink: 0,
              }}
            />
            <span
              style={{
                fontSize: FONT_SIZES.minCaption,
                fontWeight: TOCHI_THEME.weightBold,
                color: TOCHI_THEME.textWhite,
              }}
            >
              {band.label}
            </span>
          </div>
        ))}
      </div>
    </div>
  );
};
