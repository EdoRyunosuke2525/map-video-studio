import React from "react";
import { AbsoluteFill, Img, interpolate, staticFile, useCurrentFrame } from "remotion";
import { MapData, MapStyle, ProjectedSceneGeo } from "../types";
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

const STYLE_LABELS: Record<MapStyle, string> = {
  relief: "色別標高図",
  std: "標準地図",
  pale: "淡色地図",
  blank: "白地図",
  hillshade: "陰影起伏図",
  aerial: "空中写真（シームレス）",
  historical_aerial: "旧版空中写真比較",
  earth_3d: "3D 空撮地形",
};

function getBackdropFilter(style: MapStyle): string {
  switch (style) {
    case "std":
    case "pale":
      return "saturate(0.8) contrast(1.08) brightness(0.76)";
    case "blank":
      return "invert(0.86) hue-rotate(180deg) contrast(1.12) brightness(0.78)";
    case "hillshade":
      return "contrast(1.22) brightness(0.76) saturate(0.4)";
    case "aerial":
      return "saturate(1.05) contrast(1.06) brightness(0.84)";
    default:
      return "saturate(0.92) contrast(1.08) brightness(0.78)";
  }
}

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
  const safeDur = Math.max(durationFrames, 1);
  const motion = sceneGeo?.map_view?.camera_motion ?? "zoom_in";

  let zoom = 1.02;
  let panX = 0;
  let panY = 0;
  if (motion === "zoom_out") {
    zoom = interpolate(frame, [0, safeDur], [1.08, 1.0], { extrapolateRight: "clamp" });
    panX = interpolate(frame, [0, safeDur], [10, -4], { extrapolateRight: "clamp" });
    panY = interpolate(frame, [0, safeDur], [6, -4], { extrapolateRight: "clamp" });
  } else if (motion === "pan") {
    zoom = 1.05;
    panX = interpolate(frame, [0, safeDur], [22, -22], { extrapolateRight: "clamp" });
    panY = interpolate(frame, [0, safeDur], [10, -10], { extrapolateRight: "clamp" });
  } else if (motion === "static") {
    zoom = 1.0;
  } else {
    zoom = interpolate(frame, [0, safeDur], [1.0, 1.065], { extrapolateRight: "clamp" });
    panX = interpolate(frame, [0, safeDur], [0, -14], { extrapolateRight: "clamp" });
    panY = interpolate(frame, [0, safeDur], [0, -8], { extrapolateRight: "clamp" });
  }

  const mapStyle: MapStyle = sceneGeo?.map_style ?? "relief";
  const backdropFile = sceneGeo?.backdrop_path || mapData.gsi_backdrop;
  const activeZoom = sceneGeo?.map_view?.zoom ?? mapData.map_center.zoom;
  const islands =
    (sceneGeo?.view_key && mapData.view_islands?.[sceneGeo.view_key]) || mapData.islands;

  const markers = sceneGeo?.markers ?? [];
  const primaryMarker = markers[0];
  const pulse = 1 + 0.14 * Math.sin(frame * 0.14);
  const showCoarseCoastline = !backdropFile || activeZoom <= 7;

  const placedLabels: Array<{ x: number; y: number }> = [];
  const markerOffsets = markers.map((mk) => {
    let dy = -20;
    for (let step = 0; step < 6; step++) {
      const candidateY = mk.y + dy;
      const collides = placedLabels.some(
        (p) => Math.abs(p.x - mk.x) < 270 && Math.abs(p.y - candidateY) < 46
      );
      if (!collides) break;
      dy =
        step % 2 === 0
          ? -20 - (Math.floor(step / 2) + 1) * 48
          : -20 + (Math.floor(step / 2) + 1) * 48;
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
        {backdropFile ? (
          <Img
            src={staticFile(`${assetBase}/${backdropFile}`)}
            style={{
              position: "absolute",
              inset: 0,
              width: "100%",
              height: "100%",
              objectFit: "cover",
              opacity: mapStyle === "aerial" ? 0.88 : 0.78,
              filter: getBackdropFilter(mapStyle),
            }}
          />
        ) : null}

        <svg width={1920} height={1080} viewBox="0 0 1920 1080" style={{ position: "absolute", inset: 0 }}>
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

          {showCoarseCoastline &&
            islands.map((island) => {
              const pointsAttr = island.points.map(([x, y]) => `${x},${y}`).join(" ");
              return (
                <polygon
                  key={island.name}
                  points={pointsAttr}
                  fill={backdropFile ? "rgba(30, 41, 59, 0.22)" : TOCHI_THEME.landMuted}
                  stroke={TOCHI_THEME.landBorder}
                  strokeWidth={2.5}
                  strokeLinejoin="round"
                />
              );
            })}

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

          {children}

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

        {/* Highlight region + active GIS layer badge (hidden behind full overlay cards) */}
        {!dimForOverlay ? (
          <div
            style={{
              position: "absolute",
              right: 52,
              top: 118,
              display: "flex",
              flexDirection: "column",
              alignItems: "flex-end",
              gap: 8,
              fontFamily: TOCHI_THEME.fontFamily,
            }}
          >
            {highlightRegionName ? (
              <div
                style={{
                  backgroundColor: "rgba(11, 22, 34, 0.88)",
                  border: `2px solid ${TOCHI_THEME.highlightTerracotta}`,
                  borderRadius: 12,
                  padding: "9px 18px",
                  color: TOCHI_THEME.textWhite,
                  fontSize: 21,
                  fontWeight: 700,
                }}
              >
                対象区域: <span style={{ color: TOCHI_THEME.accentYellow }}>{highlightRegionName}</span>
              </div>
            ) : null}
            <div
              style={{
                backgroundColor: "rgba(15, 23, 42, 0.84)",
                border: "1px solid rgba(148, 163, 184, 0.35)",
                borderRadius: 999,
                padding: "5px 14px",
                fontSize: 15,
                color: TOCHI_THEME.textMuted,
                fontWeight: 700,
              }}
            >
              {STYLE_LABELS[mapStyle] ?? mapStyle} / Z{activeZoom}
            </div>
          </div>
        ) : null}
      </div>

      {dimForOverlay ? (
        <AbsoluteFill style={{ backgroundColor: "rgba(9, 16, 28, 0.56)" }} />
      ) : null}
    </AbsoluteFill>
  );
};
