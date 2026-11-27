import React from "react";
import { interpolate, useCurrentFrame } from "remotion";
import { ElevationProfile } from "../types";
import { TOCHI_THEME } from "../theme";

interface TerrainProfileViewProps {
  profile?: ElevationProfile | null;
  durationFrames: number;
}

export const TerrainProfileView: React.FC<TerrainProfileViewProps> = ({
  profile,
  durationFrames,
}) => {
  const frame = useCurrentFrame();
  if (!profile || !profile.points || profile.points.length < 2) return null;

  const reveal = interpolate(frame, [4, Math.min(48, Math.max(18, durationFrames * 0.5))], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const pts = profile.points;
  const maxElev = Math.max(50, profile.max_elevation_m * 1.15);
  const minElev = Math.min(0, profile.min_elevation_m);
  const spanElev = Math.max(10, maxElev - minElev);

  const svgW = 1660;
  const svgH = 260;
  const padL = 78;
  const padR = 44;
  const padT = 26;
  const padB = 42;
  const plotW = svgW - padL - padR;
  const plotH = svgH - padT - padB;

  const coords = pts.map((p, idx) => {
    const x = padL + (idx / (pts.length - 1)) * plotW;
    const y = padT + plotH - ((p.elevation_m - minElev) / spanElev) * plotH;
    return { x, y, ...p };
  });

  const linePath = coords.map((c, i) => `${i === 0 ? "M" : "L"} ${c.x.toFixed(1)} ${c.y.toFixed(1)}`).join(" ");
  const baselineY = padT + plotH;
  const areaPath = `${linePath} L ${coords[coords.length - 1].x.toFixed(1)} ${baselineY} L ${coords[0].x.toFixed(1)} ${baselineY} Z`;
  const zeroY = padT + plotH - ((0 - minElev) / spanElev) * plotH;

  let peakCoord = coords[0];
  for (const c of coords) {
    if (c.elevation_m > peakCoord.elevation_m) peakCoord = c;
  }

  return (
    <div
      style={{
        position: "absolute",
        left: 64,
        right: 64,
        bottom: 175,
        height: 340,
        backgroundColor: "rgba(11, 22, 34, 0.93)",
        border: `2px solid ${TOCHI_THEME.accentYellow}`,
        borderRadius: 16,
        padding: "18px 28px",
        fontFamily: TOCHI_THEME.fontFamily,
        boxShadow: "0 18px 48px rgba(0, 0, 0, 0.65)",
        zIndex: 18,
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 6 }}>
        <div style={{ fontSize: 22, fontWeight: 900, color: TOCHI_THEME.textWhite }}>
          地形断面図：{profile.start_label || "A"} ━━ {profile.end_label || "B"}（距離 {profile.total_dist_km} km）
        </div>
        <div style={{ fontSize: 16, color: TOCHI_THEME.accentYellow, fontWeight: 800 }}>
          最高標高 {Math.round(profile.max_elevation_m)} m / 最低 {Math.round(profile.min_elevation_m)} m ・ {profile.source}
        </div>
      </div>

      <svg width="100%" height={260} viewBox={`0 0 ${svgW} ${svgH}`}>
        <defs>
          <linearGradient id="terrainGrad" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={TOCHI_THEME.highlandBrown} stopOpacity={0.9} />
            <stop offset="55%" stopColor={TOCHI_THEME.midlandOlive} stopOpacity={0.78} />
            <stop offset="100%" stopColor={TOCHI_THEME.lowlandGreen} stopOpacity={0.65} />
          </linearGradient>
          <clipPath id="revealClip">
            <rect x={0} y={0} width={svgW * reveal} height={svgH} />
          </clipPath>
        </defs>

        {/* Gridlines */}
        {[0.25, 0.5, 0.75, 1.0].map((frac) => {
          const y = padT + plotH * (1 - frac);
          const elevLabel = Math.round(minElev + spanElev * frac);
          return (
            <g key={frac}>
              <line x1={padL} y1={y} x2={svgW - padR} y2={y} stroke="rgba(148, 163, 184, 0.2)" strokeWidth={1} />
              <text x={padL - 10} y={y + 5} textAnchor="end" fill={TOCHI_THEME.textMuted} fontSize={14}>
                {elevLabel}m
              </text>
            </g>
          );
        })}

        {/* Sea level 0m line */}
        <line
          x1={padL}
          y1={zeroY}
          x2={svgW - padR}
          y2={zeroY}
          stroke={TOCHI_THEME.accentCyan}
          strokeWidth={2}
          strokeDasharray="6 4"
        />

        <g clipPath="url(#revealClip)">
          <path d={areaPath} fill="url(#terrainGrad)" />
          <path d={linePath} fill="none" stroke={TOCHI_THEME.accentYellow} strokeWidth={4} strokeLinejoin="round" />
        </g>

        {/* Peak callout */}
        {reveal > 0.75 ? (
          <g transform={`translate(${peakCoord.x}, ${peakCoord.y})`}>
            <circle r={7} fill={TOCHI_THEME.highlightRed} stroke={TOCHI_THEME.textWhite} strokeWidth={2.5} />
            <text
              x={0}
              y={-12}
              textAnchor="middle"
              fill={TOCHI_THEME.accentYellow}
              fontSize={16}
              fontWeight={900}
            >
              {Math.round(peakCoord.elevation_m)}m
            </text>
          </g>
        ) : null}

        {/* Axis endpoints */}
        <text x={padL} y={svgH - 10} fill={TOCHI_THEME.textWhite} fontSize={16} fontWeight={800}>
          0 km ({profile.start_label || "A"})
        </text>
        <text x={svgW - padR} y={svgH - 10} textAnchor="end" fill={TOCHI_THEME.textWhite} fontSize={16} fontWeight={800}>
          {profile.total_dist_km} km ({profile.end_label || "B"})
        </text>
      </svg>
    </div>
  );
};
