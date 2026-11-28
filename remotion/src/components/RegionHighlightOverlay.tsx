import React from "react";
import { ProjectedRegionPolygon } from "../types";
import { MAP_THEME, TOCHI_THEME } from "../theme";
import { polygonToSvgPath } from "../utils/geoPath";
import { estimateTextWidth } from "../utils/layout";

interface RegionHighlightOverlayProps {
  regions?: ProjectedRegionPolygon[];
  opacity?: number;
  showLabels?: boolean;
  glowFilterId?: string;
}

const MULTI_REGION_PALETTE = [
  { fill: MAP_THEME.coralFill, glow: MAP_THEME.coralGlow, stroke: MAP_THEME.coralStroke },
  { fill: "rgba(56, 189, 248, 0.16)", glow: "rgba(56, 189, 248, 0.36)", stroke: "#38BDF8" },
  { fill: "rgba(245, 158, 11, 0.16)", glow: "rgba(245, 158, 11, 0.38)", stroke: "#FBBF24" },
  { fill: "rgba(74, 222, 128, 0.16)", glow: "rgba(74, 222, 128, 0.34)", stroke: "#4ADE80" },
  { fill: "rgba(192, 132, 252, 0.18)", glow: "rgba(192, 132, 252, 0.36)", stroke: "#C084FC" },
] as const;

function resolveRegionColors(
  reg: ProjectedRegionPolygon,
  index: number,
  total: number
): { fill: string; glow: string; stroke: string; strokeWidth: number; dashed: boolean } {
  const style = reg.style ?? "coral_contour";
  let fill: string = MAP_THEME.coralFill;
  let glow: string = MAP_THEME.coralGlow;
  let stroke: string = MAP_THEME.coralStroke;
  let strokeWidth = 3.2;
  let dashed = Boolean(reg.is_approximate);

  if (style === "green_fill") {
    fill = "rgba(48, 122, 74, 0.40)";
    glow = "rgba(248, 250, 252, 0.35)";
    stroke = "#F8FAFC";
    strokeWidth = 2.6;
  } else if (style === "amber_glow") {
    fill = "rgba(245, 158, 11, 0.16)";
    glow = MAP_THEME.coastGlowOuter;
    stroke = MAP_THEME.coastGlowMid;
    strokeWidth = 3.2;
  } else if (style === "blue_contour") {
    fill = "rgba(56, 189, 248, 0.16)";
    glow = "rgba(56, 189, 248, 0.38)";
    stroke = "#38BDF8";
  } else if (style === "purple_contour") {
    fill = "rgba(192, 132, 252, 0.18)";
    glow = "rgba(192, 132, 252, 0.38)";
    stroke = "#C084FC";
  } else if (style === "dashed_outline") {
    fill = "rgba(245, 158, 11, 0.12)";
    glow = "rgba(253, 224, 71, 0.32)";
    stroke = "#FACC15";
    dashed = true;
  } else if (total > 1 && !reg.fill_color && !reg.stroke_color) {
    const pal = MULTI_REGION_PALETTE[index % MULTI_REGION_PALETTE.length];
    fill = pal.fill;
    glow = pal.glow;
    stroke = pal.stroke;
  }

  return {
    fill: reg.fill_color || fill,
    glow,
    stroke: reg.stroke_color || stroke,
    strokeWidth,
    dashed,
  };
}

export const RegionHighlightOverlay: React.FC<RegionHighlightOverlayProps> = ({
  regions = [],
  opacity = 1,
  showLabels = true,
  glowFilterId,
}) => {
  if (!regions || regions.length === 0) {
    return null;
  }

  return (
    <g style={{ opacity }}>
      {regions.map((reg, rIdx) => {
        const colors = resolveRegionColors(reg, rIdx, regions.length);
        const isAmberGlow = reg.style === "amber_glow";
        return (
          <g key={`reg-hl-${reg.name}-${rIdx}`}>
            {reg.polygons.map((ring, pIdx) => {
              const d = polygonToSvgPath(ring);
              if (!d) return null;
              return (
                <g key={pIdx}>
                  <path
                    d={d}
                    fill="none"
                    stroke={colors.glow}
                    strokeWidth={isAmberGlow ? 14 : 11}
                    opacity={isAmberGlow ? 0.5 : 0.72}
                    filter={isAmberGlow && glowFilterId ? `url(#${glowFilterId})` : undefined}
                    strokeLinejoin="round"
                  />
                  <path
                    d={d}
                    fill={colors.fill}
                    stroke={colors.stroke}
                    strokeWidth={colors.strokeWidth}
                    strokeDasharray={colors.dashed ? "10 6" : undefined}
                    strokeLinejoin="round"
                  />
                </g>
              );
            })}
          </g>
        );
      })}

      {showLabels &&
        regions.map((reg, rIdx) => {
          if (!reg.show_label || reg.centroid_x === undefined || reg.centroid_y === undefined) {
            return null;
          }
          const text = (reg.label || reg.name || "").trim();
          if (!text) return null;
          const colors = resolveRegionColors(reg, rIdx, regions.length);
          const fontSize = 22;
          const boxW = Math.max(108, estimateTextWidth(text, fontSize) + 28);
          const boxH = 38;
          const x = Math.max(40, Math.min(1880 - boxW, reg.centroid_x - boxW / 2));
          const y = Math.max(96, Math.min(820 - boxH, reg.centroid_y - boxH / 2));
          return (
            <g key={`reg-lbl-${reg.name}-${rIdx}`}>
              <rect
                x={x + 2}
                y={y + 3}
                width={boxW}
                height={boxH}
                rx={8}
                fill="rgba(8, 15, 26, 0.45)"
              />
              <rect
                x={x}
                y={y}
                width={boxW}
                height={boxH}
                rx={8}
                fill={MAP_THEME.cardDarkBg}
                stroke={colors.stroke}
                strokeWidth={2}
              />
              <text
                x={x + boxW / 2}
                y={y + 26}
                textAnchor="middle"
                fill="#FFFFFF"
                fontSize={fontSize}
                fontWeight={TOCHI_THEME.weightBlack}
                fontFamily={TOCHI_THEME.displayFontFamily}
              >
                {text}
              </text>
            </g>
          );
        })}
    </g>
  );
};
