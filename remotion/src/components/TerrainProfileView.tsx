import React from "react";
import { interpolate, useCurrentFrame } from "remotion";
import { ElevationProfile } from "../types";
import { FONT_SIZES, SAFE_AREA, TOCHI_THEME } from "../theme";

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

  const reveal = interpolate(frame, [4, Math.min(54, Math.max(20, durationFrames * 0.45))], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  // Gentle continuous trace along the terrain curve after initial reveal so the panel never freezes.
  const traceFrac = interpolate(
    frame,
    [Math.min(54, Math.max(20, durationFrames * 0.45)), Math.max(60, durationFrames - 12)],
    [0, 1],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" }
  );

  const pts = profile.points;
  const maxElev = Math.max(50, profile.max_elevation_m * 1.15);
  const minElev = Math.min(0, profile.min_elevation_m);
  const spanElev = Math.max(10, maxElev - minElev);

  const svgW = 1680;
  const svgH = 275;
  const padL = 96;
  const padR = 48;
  const padT = 48;
  const padB = 46;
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
  const peakTextX = Math.max(padL + 72, Math.min(svgW - padR - 72, peakCoord.x)) - peakCoord.x;

  return (
    <div
      style={{
        position: "absolute",
        left: SAFE_AREA.marginX,
        right: SAFE_AREA.marginX,
        bottom: SAFE_AREA.bottomReserved,
        height: 365,
        backgroundColor: TOCHI_THEME.surfaceCard,
        border: `2px solid ${TOCHI_THEME.accentYellow}`,
        borderRadius: 12,
        padding: "18px 28px",
        fontFamily: TOCHI_THEME.displayFontFamily,
        boxShadow: "0 14px 36px rgba(0, 0, 0, 0.52)",
        zIndex: 18,
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
        <div style={{ fontSize: 26, fontWeight: TOCHI_THEME.weightBlack, color: TOCHI_THEME.textWhite }}>
          地形断面図：{profile.start_label || "A"} ━━ {profile.end_label || "B"}（距離 {profile.total_dist_km} km）
        </div>
        <div style={{ fontSize: FONT_SIZES.minCaption, color: TOCHI_THEME.accentYellow, fontWeight: TOCHI_THEME.weightBold }}>
          最高標高 {Math.round(profile.max_elevation_m)} m / 最低 {Math.round(profile.min_elevation_m)} m ・ {profile.source}
        </div>
      </div>

      <svg width="100%" height={275} viewBox={`0 0 ${svgW} ${svgH}`}>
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

        {[0.25, 0.5, 0.75, 1.0].map((frac) => {
          const y = padT + plotH * (1 - frac);
          const elevLabel = Math.round(minElev + spanElev * frac);
          return (
            <g key={frac}>
              <line x1={padL} y1={y} x2={svgW - padR} y2={y} stroke="rgba(148, 163, 184, 0.22)" strokeWidth={1.2} />
              <text
                x={padL - 12}
                y={y + 6}
                textAnchor="end"
                fill={TOCHI_THEME.textMuted}
                fontSize={20}
                fontWeight={TOCHI_THEME.weightBold}
                fontFamily={TOCHI_THEME.displayFontFamily}
              >
                {elevLabel}m
              </text>
            </g>
          );
        })}

        <line
          x1={padL}
          y1={zeroY}
          x2={svgW - padR}
          y2={zeroY}
          stroke={TOCHI_THEME.accentCyan}
          strokeWidth={2.5}
          strokeDasharray="6 4"
        />

        <g clipPath="url(#revealClip)">
          <path d={areaPath} fill="url(#terrainGrad)" />
          <path d={linePath} fill="none" stroke={TOCHI_THEME.accentYellow} strokeWidth={4.5} strokeLinejoin="round" />
        </g>

        {reveal >= 0.98 && coords.length >= 2 ? (() => {
          const exactIdx = traceFrac * (coords.length - 1);
          const i0 = Math.min(coords.length - 1, Math.floor(exactIdx));
          const i1 = Math.min(coords.length - 1, i0 + 1);
          const t = exactIdx - i0;
          const cx = coords[i0].x + (coords[i1].x - coords[i0].x) * t;
          const cy = coords[i0].y + (coords[i1].y - coords[i0].y) * t;
          return (
            <g>
              <line
                x1={cx}
                y1={padT}
                x2={cx}
                y2={baselineY}
                stroke="rgba(229, 179, 36, 0.35)"
                strokeWidth={2}
                strokeDasharray="4 4"
              />
              <circle cx={cx} cy={cy} r={6} fill={TOCHI_THEME.accentCyan} stroke="#FFFFFF" strokeWidth={2.5} />
            </g>
          );
        })() : null}

        {reveal > 0.75 ? (
          <g transform={`translate(${peakCoord.x}, ${peakCoord.y})`}>
            <circle r={8} fill={TOCHI_THEME.highlightRed} stroke={TOCHI_THEME.textWhite} strokeWidth={3} />
            <text
              x={peakTextX}
              y={-15}
              textAnchor="middle"
              fill={TOCHI_THEME.accentYellow}
              fontSize={23}
              fontWeight={TOCHI_THEME.weightBlack}
              fontFamily={TOCHI_THEME.displayFontFamily}
            >
              {Math.round(peakCoord.elevation_m)}m
            </text>
          </g>
        ) : null}

        <text
          x={padL}
          y={svgH - 10}
          fill={TOCHI_THEME.textWhite}
          fontSize={21}
          fontWeight={TOCHI_THEME.weightBold}
          fontFamily={TOCHI_THEME.displayFontFamily}
        >
          0 km ({profile.start_label || "A"})
        </text>
        <text
          x={svgW - padR}
          y={svgH - 10}
          textAnchor="end"
          fill={TOCHI_THEME.textWhite}
          fontSize={21}
          fontWeight={TOCHI_THEME.weightBold}
          fontFamily={TOCHI_THEME.displayFontFamily}
        >
          {profile.total_dist_km} km ({profile.end_label || "B"})
        </text>
      </svg>
    </div>
  );
};
