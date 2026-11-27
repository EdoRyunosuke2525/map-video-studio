import React from "react";
import { TOCHI_THEME } from "../theme";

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
        right: 52,
        top: 190,
        backgroundColor: TOCHI_THEME.pillDark,
        border: "1px solid rgba(148, 163, 184, 0.35)",
        borderRadius: 12,
        padding: "14px 18px",
        fontFamily: TOCHI_THEME.fontFamily,
        color: TOCHI_THEME.textWhite,
        width: 310,
      }}
    >
      <div
        style={{
          fontSize: 17,
          fontWeight: 800,
          color: TOCHI_THEME.accentYellow,
          marginBottom: 10,
        }}
      >
        標高・地形区分（模式）
      </div>
      <div style={{ display: "flex", flexDirection: "column", gap: 8 }}>
        {BANDS.map((band) => (
          <div key={band.label} style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <span
              style={{
                width: 22,
                height: 16,
                borderRadius: 4,
                backgroundColor: band.color,
                border: "1px solid rgba(255,255,255,0.45)",
                display: "inline-block",
                flexShrink: 0,
              }}
            />
            <span style={{ fontSize: 16, color: TOCHI_THEME.textMuted }}>{band.label}</span>
          </div>
        ))}
      </div>
    </div>
  );
};
