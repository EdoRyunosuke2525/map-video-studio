import React from "react";
import { interpolate, useCurrentFrame } from "remotion";
import { RouteItem } from "../types";
import { TOCHI_THEME } from "../theme";

interface RouteAnimationProps {
  routes: RouteItem[];
  durationFrames: number;
}

const ROUTE_COLORS: Record<RouteItem["kind"], string> = {
  rail: TOCHI_THEME.accentYellow,
  river: TOCHI_THEME.accentCyan,
  sea: "#60A5FA",
  road: "#FB923C",
  border: TOCHI_THEME.highlightRed,
};

export const RouteAnimation: React.FC<RouteAnimationProps> = ({ routes, durationFrames }) => {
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
        const pts = route.points ?? [];
        if (pts.length < 2) return null;

        const d = pts
          .map((pt, pIdx) => `${pIdx === 0 ? "M" : "L"} ${pt.x} ${pt.y}`)
          .join(" ");
        const color = ROUTE_COLORS[route.kind] ?? TOCHI_THEME.accentYellow;

        // Moving tip position interpolated linearly across waypoints
        const segFloat = progress * (pts.length - 1);
        const segIdx = Math.min(pts.length - 2, Math.floor(segFloat));
        const localT = segFloat - segIdx;
        const p0 = pts[segIdx];
        const p1 = pts[segIdx + 1];
        const tipX = p0.x + (p1.x - p0.x) * localT;
        const tipY = p0.y + (p1.y - p0.y) * localT;
        const midPt = pts[Math.floor(pts.length / 2)];

        return (
          <g key={`${route.label}-${idx}`}>
            {/* Outer dark outline for contrast */}
            <path
              d={d}
              fill="none"
              stroke="rgba(9, 16, 28, 0.85)"
              strokeWidth={11}
              strokeLinecap="round"
              strokeLinejoin="round"
              pathLength={1}
              strokeDasharray="1"
              strokeDashoffset={1 - progress}
            />
            {/* Colored route line */}
            <path
              d={d}
              fill="none"
              stroke={color}
              strokeWidth={6}
              strokeLinecap="round"
              strokeLinejoin="round"
              pathLength={1}
              strokeDasharray={route.kind === "border" ? "0.04 0.02" : "1"}
              strokeDashoffset={route.kind === "border" ? 0 : 1 - progress}
            />
            {/* Moving lead pulse */}
            {progress > 0.02 && progress < 0.99 ? (
              <circle
                cx={tipX}
                cy={tipY}
                r={9}
                fill={TOCHI_THEME.textWhite}
                stroke={color}
                strokeWidth={4}
              />
            ) : null}

            {/* Label badge near midpoint */}
            {progress > 0.35 ? (
              <g transform={`translate(${midPt.x}, ${midPt.y - 28})`}>
                <rect
                  x={-80}
                  y={-18}
                  width={Math.max(160, route.label.length * 22 + 30)}
                  height={34}
                  rx={8}
                  fill={TOCHI_THEME.pillDark}
                  stroke={color}
                  strokeWidth={2}
                />
                <text
                  x={-66}
                  y={5}
                  fill={color}
                  fontSize={18}
                  fontWeight={800}
                  fontFamily={TOCHI_THEME.fontFamily}
                >
                  {route.mode_label ? `${route.label} (${route.mode_label})` : route.label}
                </text>
              </g>
            ) : null}
          </g>
        );
      })}
    </g>
  );
};
