import React from "react";
import { ProjectedRegionPolygon } from "../types";
import { MAP_THEME, TOCHI_THEME } from "../theme";
import { polygonToSvgPath } from "../utils/geoPath";
import {
  Rect,
  RegionLabelPlacement,
  resolveRegionColors,
  resolveRegionLabelPlacements,
} from "../utils/layout";

export type { RegionLabelPlacement };
export { resolveRegionLabelPlacements };

interface RegionHighlightOverlayProps {
  regions?: ProjectedRegionPolygon[];
  opacity?: number;
  showLabels?: boolean;
  glowFilterId?: string;
  obstacles?: Rect[];
}

export const RegionLabelsLayer: React.FC<{
  placements: RegionLabelPlacement[];
  opacity?: number;
}> = ({ placements, opacity = 1 }) => {
  if (!placements || placements.length === 0) return null;
  const fontSize = 22;

  return (
    <g style={{ opacity }}>
      {placements.map(({ index: rIdx, reg, text, box, stroke, target, anchor, needsLeader }) => (
        <g key={`reg-lbl-${reg.name}-${rIdx}`}>
          {needsLeader ? (
            <>
              <line
                x1={target.x}
                y1={target.y}
                x2={anchor.x}
                y2={anchor.y}
                stroke={MAP_THEME.leaderLineCasing}
                strokeWidth={4.5}
                strokeLinecap="round"
              />
              <line
                x1={target.x}
                y1={target.y}
                x2={anchor.x}
                y2={anchor.y}
                stroke={stroke}
                strokeWidth={2.2}
                strokeDasharray="5 4"
                strokeLinecap="round"
              />
            </>
          ) : null}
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
            y={box.y + 27}
            textAnchor="middle"
            fill="#FFFFFF"
            fontSize={fontSize}
            fontWeight={TOCHI_THEME.weightBlack}
            fontFamily={TOCHI_THEME.displayFontFamily}
          >
            {text}
          </text>
        </g>
      ))}
    </g>
  );
};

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

      <RegionLabelsLayer placements={labelPlacements} />
    </g>
  );
};
