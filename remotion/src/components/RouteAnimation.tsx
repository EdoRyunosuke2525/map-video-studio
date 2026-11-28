import React from "react";
import { interpolate, useCurrentFrame } from "remotion";
import { RouteItem } from "../types";
import { MAP_THEME, TOCHI_THEME } from "../theme";
import { curvedArrowPath, pointsToSmoothSvgPath } from "../utils/geoPath";
import { estimateTextWidth, Rect } from "../utils/layout";

interface RouteAnimationProps {
  routes: RouteItem[];
  durationFrames: number;
  showLabels?: boolean;
  obstacles?: Rect[];
  showCoastlineHighlight?: boolean;
}

const ROUTE_COLORS: Record<RouteItem["kind"], string> = {
  rail: TOCHI_THEME.accentYellow,
  river: MAP_THEME.riverCoreBlue,
  diversion: MAP_THEME.diversionFill,
  coastline: MAP_THEME.coastGlowMid,
  vector_arrow: MAP_THEME.vectorArrowRed,
  tributary: MAP_THEME.tributaryWhite,
  sea: TOCHI_THEME.accentBlue,
  road: TOCHI_THEME.highlightTerracotta,
  border: TOCHI_THEME.highlightRed,
};

export const RouteAnimation: React.FC<RouteAnimationProps> = ({
  routes,
  durationFrames,
  showLabels = true,
  obstacles = [],
  showCoastlineHighlight = false,
}) => {
  const frame = useCurrentFrame();
  const drawWindow = Math.max(24, Math.min(durationFrames * 0.65, 90));
  const progress = interpolate(frame, [6, drawWindow], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  if (!routes || routes.length === 0) return null;

  return (
    <g>
      {routes.map((route, idx) => {
        if (route.kind === "coastline" && !showCoastlineHighlight) return null;
        const pts = route.points ?? [];
        if (pts.length < 2) return null;

        const scale = route.stroke_scale ?? 1.0;
        const d = pointsToSmoothSvgPath(pts);
        const color = ROUTE_COLORS[route.kind] ?? TOCHI_THEME.accentYellow;

        const segFloat = progress * (pts.length - 1);
        const segIdx = Math.min(pts.length - 2, Math.floor(segFloat));
        const localT = segFloat - segIdx;
        const p0 = pts[segIdx];
        const p1 = pts[segIdx + 1];
        const tipX = p0.x + (p1.x - p0.x) * localT;
        const tipY = p0.y + (p1.y - p0.y) * localT;
        const midPt = pts[Math.floor(pts.length / 2)];
        const fullLabel = route.mode_label ? `${route.label} (${route.mode_label})` : route.label;
        const badgeW = Math.max(180, estimateTextWidth(fullLabel, 23) + 32);

        // Specialized broadcast rendering for vector arrows (curved cleanly around text boxes)
        if (route.kind === "vector_arrow") {
          const arrow = curvedArrowPath(pts[0], pts[pts.length - 1], Boolean(route.curved), {
            obstacles,
          });
          const headScale = interpolate(progress, [0.76, 1.0], [0.2, 1.0], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
          });
          return (
            <g key={`${route.label}-${idx}`}>
              <path
                d={arrow.d}
                fill="none"
                stroke={MAP_THEME.vectorArrowHalo}
                strokeWidth={10.5 * scale}
                strokeLinecap="round"
                pathLength={1}
                strokeDasharray="1"
                strokeDashoffset={1 - progress}
              />
              <path
                d={arrow.d}
                fill="none"
                stroke={MAP_THEME.vectorArrowRed}
                strokeWidth={6 * scale}
                strokeLinecap="round"
                pathLength={1}
                strokeDasharray="1"
                strokeDashoffset={1 - progress}
              />
              {progress > 0.76 ? (
                <g transform={`translate(${arrow.tip.x}, ${arrow.tip.y}) rotate(${arrow.tipAngleDeg}) scale(${headScale})`}>
                  <polygon
                    points="4,0 -20,-12 -15,0 -20,12"
                    fill={MAP_THEME.vectorArrowRed}
                    stroke={MAP_THEME.vectorArrowHalo}
                    strokeWidth={2.4}
                    strokeLinejoin="round"
                  />
                </g>
              ) : null}
            </g>
          );
        }

        // Specialized dual-stroke hydrological river / diversion rendering
        if (route.kind === "river" || route.kind === "diversion") {
          return (
            <g key={`${route.label}-${idx}`}>
              {route.kind === "diversion" || route.highlight_band ? (
                <>
                  <path
                    d={d}
                    fill="none"
                    stroke={MAP_THEME.diversionStroke}
                    strokeWidth={26 * scale}
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    opacity={0.8}
                    pathLength={1}
                    strokeDasharray="1"
                    strokeDashoffset={1 - progress}
                  />
                  <path
                    d={d}
                    fill="none"
                    stroke={MAP_THEME.diversionFill}
                    strokeWidth={20 * scale}
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    opacity={0.9}
                    pathLength={1}
                    strokeDasharray="1"
                    strokeDashoffset={1 - progress}
                  />
                </>
              ) : null}
              <path
                d={d}
                fill="none"
                stroke={MAP_THEME.riverOuterBlue}
                strokeWidth={13 * scale}
                strokeLinecap="round"
                strokeLinejoin="round"
                pathLength={1}
                strokeDasharray="1"
                strokeDashoffset={1 - progress}
              />
              <path
                d={d}
                fill="none"
                stroke={MAP_THEME.riverCoreBlue}
                strokeWidth={7.8 * scale}
                strokeLinecap="round"
                strokeLinejoin="round"
                pathLength={1}
                strokeDasharray="1"
                strokeDashoffset={1 - progress}
              />
              {progress > 0.7 ? (
                <path
                  d={d}
                  fill="none"
                  stroke={MAP_THEME.riverFlowShimmer}
                  strokeWidth={2.8 * scale}
                  strokeLinecap="round"
                  strokeDasharray="12 26"
                  strokeDashoffset={-frame * 1.2}
                  opacity={0.55}
                />
              ) : null}
            </g>
          );
        }

        return (
          <g key={`${route.label}-${idx}`}>
            {/* Outer casing */}
            <path
              d={d}
              fill="none"
              stroke={route.kind === "coastline" ? MAP_THEME.coastGlowOuter : "rgba(9, 16, 28, 0.88)"}
              strokeWidth={(route.kind === "coastline" ? 16 : 11.5) * scale}
              strokeLinecap="round"
              strokeLinejoin="round"
              opacity={route.kind === "coastline" ? 0.6 : 1}
              pathLength={1}
              strokeDasharray="1"
              strokeDashoffset={1 - progress}
            />
            {/* Colored smooth route line */}
            <path
              d={d}
              fill="none"
              stroke={route.kind === "coastline" ? MAP_THEME.coastGlowCore : color}
              strokeWidth={(route.kind === "coastline" ? 5 : 6.2) * scale}
              strokeLinecap="round"
              strokeLinejoin="round"
              pathLength={1}
              strokeDasharray={route.kind === "border" ? "0.04 0.02" : "1"}
              strokeDashoffset={route.kind === "border" ? 0 : 1 - progress}
            />
            {progress > 0.02 && progress < 0.99 ? (
              <circle
                cx={tipX}
                cy={tipY}
                r={8.5}
                fill="#FFFFFF"
                stroke={color}
                strokeWidth={3.5}
              />
            ) : null}

            {showLabels && progress > 0.35 ? (
              <g transform={`translate(${midPt.x}, ${midPt.y - 34})`}>
                <rect
                  x={-badgeW / 2}
                  y={-22}
                  width={badgeW}
                  height={42}
                  rx={MAP_THEME.cardRadius}
                  fill={MAP_THEME.cardDarkBg}
                  stroke={color}
                  strokeWidth={2}
                />
                <text
                  x={0}
                  y={6}
                  textAnchor="middle"
                  fill={color}
                  fontSize={23}
                  fontWeight={TOCHI_THEME.weightBlack}
                  fontFamily={TOCHI_THEME.displayFontFamily}
                >
                  {fullLabel}
                </text>
              </g>
            ) : null}
          </g>
        );
      })}
    </g>
  );
};
