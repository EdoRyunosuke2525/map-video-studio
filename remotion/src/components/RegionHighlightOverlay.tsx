import React from "react";
import { ProjectedRegionPolygon } from "../types";
import { MAP_THEME, TOCHI_THEME } from "../theme";
import { polygonToSvgPath } from "../utils/geoPath";
import { estimateTextWidth, Rect, rectsOverlap } from "../utils/layout";

interface RegionHighlightOverlayProps {
  regions?: ProjectedRegionPolygon[];
  opacity?: number;
  showLabels?: boolean;
  glowFilterId?: string;
  obstacles?: Rect[];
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

export function resolveRegionLabelPlacements(
  regions: ProjectedRegionPolygon[],
  obstacles: Rect[] = []
): Array<{ index: number; reg: ProjectedRegionPolygon; text: string; box: Rect; stroke: string }> {
  const placed: Rect[] = [...obstacles];
  const out: Array<{ index: number; reg: ProjectedRegionPolygon; text: string; box: Rect; stroke: string }> = [];

  regions.forEach((reg, rIdx) => {
    if (!reg.show_label || reg.centroid_x === undefined || reg.centroid_y === undefined) {
      return;
    }
    const text = (reg.label || reg.name || "").trim();
    if (!text) return;
    const colors = resolveRegionColors(reg, rIdx, regions.length);
    const fontSize = 22;
    const boxW = Math.max(108, estimateTextWidth(text, fontSize) + 28);
    const boxH = 38;
    const cx = reg.centroid_x;
    const cy = reg.centroid_y;

    const candidateOffsets: Array<[number, number]> = [
      [0, 0],
      [0, -56],
      [0, 56],
      [-(boxW / 2 + 44), 0],
      [boxW / 2 + 44, 0],
      [0, -108],
      [0, 108],
      [-(boxW / 2 + 64), -52],
      [boxW / 2 + 64, -52],
      [-(boxW / 2 + 64), 52],
      [boxW / 2 + 64, 52],
    ];

    let bestBox: Rect = {
      x: Math.max(40, Math.min(1880 - boxW, cx - boxW / 2)),
      y: Math.max(96, Math.min(820 - boxH, cy - boxH / 2)),
      w: boxW,
      h: boxH,
    };
    let bestScore = Number.POSITIVE_INFINITY;

    for (const [dx, dy] of candidateOffsets) {
      const candX = Math.max(40, Math.min(1880 - boxW, cx + dx - boxW / 2));
      const candY = Math.max(96, Math.min(820 - boxH, cy + dy - boxH / 2));
      const cand: Rect = { x: candX, y: candY, w: boxW, h: boxH };
      let score = Math.hypot(dx, dy) * 0.5;
      for (const obs of placed) {
        if (rectsOverlap(cand, obs, 10)) {
          score += 10000;
        }
      }
      if (score < bestScore) {
        bestScore = score;
        bestBox = cand;
      }
      if (score < 1000) break;
    }

    placed.push(bestBox);
    out.push({ index: rIdx, reg, text, box: bestBox, stroke: colors.stroke });
  });

  return out;
}

export const RegionHighlightOverlay: React.FC<RegionHighlightOverlayProps> = ({
  regions = [],
  opacity = 1,
  showLabels = true,
  glowFilterId,
  obstacles = [],
}) => {
  if (!regions || regions.length === 0) {
    return null;
  }

  const labelPlacements = showLabels ? resolveRegionLabelPlacements(regions, obstacles) : [];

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

      {labelPlacements.map(({ index: rIdx, reg, text, box, stroke }) => {
        const fontSize = 22;
        return (
          <g key={`reg-lbl-${reg.name}-${rIdx}`}>
            <rect
              x={box.x + 2}
              y={box.y + 3}
              width={box.w}
              height={box.h}
              rx={8}
              fill="rgba(8, 15, 26, 0.45)"
            />
            <rect
              x={box.x}
              y={box.y}
              width={box.w}
              height={box.h}
              rx={8}
              fill={MAP_THEME.cardDarkBg}
              stroke={stroke}
              strokeWidth={2}
            />
            <text
              x={box.x + box.w / 2}
              y={box.y + 26}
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
