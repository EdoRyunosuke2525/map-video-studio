import React from "react";
import { AbsoluteFill, Img, interpolate, staticFile, useCurrentFrame } from "remotion";
import { MapData, ProjectedSceneGeo } from "../types";
import { TOCHI_THEME } from "../theme";

interface MapLayerProps {
  mapData: MapData;
  sceneGeo?: ProjectedSceneGeo;
  highlightRegionName: string;
  assetBase: string;
  durationFrames: number;
  dimForOverlay?: boolean;
  children?: React.ReactNode;
}

const MARKER_GLYPH: Record<string, string> = {
  city: "◎",
  port: "⚓",
  station: "🚉",
  castle: "🏯",
  factory: "🏭",
  mountain: "▲",
  peak: "★",
};

export const MapLayer: React.FC<MapLayerProps> = ({
  mapData,
  sceneGeo,
  highlightRegionName,
  assetBase,
  durationFrames,
  dimForOverlay = false,
  children,
}) => {
  const frame = useCurrentFrame();
  const zoom = interpolate(frame, [0, Math.max(durationFrames, 1)], [1.0, 1.045], {
    extrapolateRight: "clamp",
  });
  const panX = interpolate(frame, [0, Math.max(durationFrames, 1)], [0, -14], {
    extrapolateRight: "clamp",
  });
  const panY = interpolate(frame, [0, Math.max(durationFrames, 1)], [0, -8], {
    extrapolateRight: "clamp",
  });

  const markers = sceneGeo?.markers ?? [];
  const primaryMarker = markers[0];
  const pulse = 1 + 0.14 * Math.sin(frame * 0.14);
  const showCoarseCoastline = !mapData.gsi_backdrop || mapData.map_center.zoom <= 7;

  // Stagger vertical offsets so nearby marker labels do not overlap
  const placedLabels: Array<{ x: number; y: number }> = [];
  const markerOffsets = markers.map((mk) => {
    let dy = -20;
    for (let step = 0; step < 6; step++) {
      const candidateY = mk.y + dy;
      const collides = placedLabels.some(
        (p) => Math.abs(p.x - mk.x) < 270 && Math.abs(p.y - candidateY) < 46
      );
      if (!collides) break;
      dy = step % 2 === 0 ? -20 - (Math.floor(step / 2) + 1) * 48 : -20 + (Math.floor(step / 2) + 1) * 48;
    }
    placedLabels.push({ x: mk.x, y: mk.y + dy });
    return dy;
  });

  return (
    <AbsoluteFill
      style={{
        background: `radial-gradient(circle at 50% 45%, ${TOCHI_THEME.oceanGlow} 0%, ${TOCHI_THEME.oceanBlue} 48%, ${TOCHI_THEME.bgDeep} 100%)`,
        overflow: "hidden",
      }}
    >
      <div
        style={{
          width: 1920,
          height: 1080,
          transform: `translate(${panX}px, ${panY}px) scale(${zoom})`,
          transformOrigin: "center center",
          position: "relative",
        }}
      >
        {/* Optional real GSI relief tile backdrop */}
        {mapData.gsi_backdrop ? (
          <Img
            src={staticFile(`${assetBase}/${mapData.gsi_backdrop}`)}
            style={{
              position: "absolute",
              inset: 0,
              width: "100%",
              height: "100%",
              objectFit: "cover",
              opacity: 0.72,
              filter: "saturate(0.85) contrast(1.08) brightness(0.75)",
            }}
          />
        ) : null}

        {/* Vector Japan coastlines + graticule */}
        <svg width={1920} height={1080} viewBox="0 0 1920 1080" style={{ position: "absolute", inset: 0 }}>
          {/* Latitude / Longitude grid */}
          {[180, 360, 540, 720, 900].map((y) => (
            <line
              key={`h-${y}`}
              x1={0}
              y1={y}
              x2={1920}
              y2={y}
              stroke="rgba(148, 163, 184, 0.12)"
              strokeWidth={1}
            />
          ))}
          {[320, 640, 960, 1280, 1600].map((x) => (
            <line
              key={`v-${x}`}
              x1={x}
              y1={0}
              x2={x}
              y2={1080}
              stroke="rgba(148, 163, 184, 0.12)"
              strokeWidth={1}
            />
          ))}

          {/* Projected Japan archipelago islands (shown at regional/national scale or when offline) */}
          {showCoarseCoastline &&
            mapData.islands.map((island) => {
              const pointsAttr = island.points.map(([x, y]) => `${x},${y}`).join(" ");
              return (
                <polygon
                  key={island.name}
                  points={pointsAttr}
                  fill={mapData.gsi_backdrop ? "rgba(30, 41, 59, 0.22)" : TOCHI_THEME.landMuted}
                  stroke={TOCHI_THEME.landBorder}
                  strokeWidth={2.5}
                  strokeLinejoin="round"
                />
              );
            })}

          {/* Pulsing target area highlight */}
          {primaryMarker ? (
            <g>
              <circle
                cx={primaryMarker.x}
                cy={primaryMarker.y}
                r={52 * pulse}
                fill="rgba(234, 88, 12, 0.20)"
                stroke={TOCHI_THEME.highlightTerracotta}
                strokeWidth={3}
              />
              <circle
                cx={primaryMarker.x}
                cy={primaryMarker.y}
                r={86}
                fill="none"
                stroke="rgba(250, 204, 21, 0.45)"
                strokeWidth={2}
                strokeDasharray="8 8"
              />
            </g>
          ) : null}

          {/* Routes or extra SVG layers passed as children */}
          {children}

          {/* Location markers */}
          {markers.map((mk, idx) => {
            const isPrimary = idx === 0;
            const glyph = MARKER_GLYPH[mk.kind] ?? "●";
            const labelDy = markerOffsets[idx] ?? -20;
            const pillWidth = Math.max(110, mk.name.length * 22 + 58);
            return (
              <g key={`${mk.name}-${idx}`} transform={`translate(${mk.x}, ${mk.y})`}>
                <circle
                  r={isPrimary ? 13 : 9}
                  fill={isPrimary ? TOCHI_THEME.highlightRed : TOCHI_THEME.accentYellow}
                  stroke={TOCHI_THEME.textWhite}
                  strokeWidth={3}
                />
                <g transform={`translate(16, ${labelDy})`}>
                  <rect
                    x={0}
                    y={-12}
                    width={pillWidth}
                    height={38}
                    rx={8}
                    fill={isPrimary ? "rgba(185, 28, 28, 0.92)" : TOCHI_THEME.pillDark}
                    stroke={isPrimary ? TOCHI_THEME.textWhite : TOCHI_THEME.accentYellow}
                    strokeWidth={2}
                  />
                  <text
                    x={14}
                    y={14}
                    fill={TOCHI_THEME.textWhite}
                    fontSize={21}
                    fontWeight={800}
                    fontFamily={TOCHI_THEME.fontFamily}
                  >
                    {`${glyph} ${mk.name}`}
                  </text>
                </g>
              </g>
            );
          })}
        </svg>

        {/* Highlight region banner */}
        {highlightRegionName ? (
          <div
            style={{
              position: "absolute",
              right: 52,
              top: 120,
              backgroundColor: "rgba(11, 22, 34, 0.86)",
              border: `2px solid ${TOCHI_THEME.highlightTerracotta}`,
              borderRadius: 12,
              padding: "10px 20px",
              color: TOCHI_THEME.textWhite,
              fontFamily: TOCHI_THEME.fontFamily,
              fontSize: 22,
              fontWeight: 700,
            }}
          >
            対象区域: <span style={{ color: TOCHI_THEME.accentYellow }}>{highlightRegionName}</span>
          </div>
        ) : null}
      </div>

      {dimForOverlay ? (
        <AbsoluteFill style={{ backgroundColor: "rgba(9, 16, 28, 0.56)" }} />
      ) : null}
    </AbsoluteFill>
  );
};
