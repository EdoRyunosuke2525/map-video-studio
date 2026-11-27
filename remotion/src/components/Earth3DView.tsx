import React from "react";
import { AbsoluteFill, Img, OffthreadVideo, interpolate, staticFile, useCurrentFrame } from "remotion";
import { MapData, ProjectedSceneGeo } from "../types";
import { MAP_THEME, TOCHI_THEME } from "../theme";
import { RouteAnimation } from "./RouteAnimation";
import { projectEarth3DPointToScreen } from "../utils/earthProjection";
import { solveMapLabels } from "../utils/layout";

interface Earth3DViewProps {
  mapData: MapData;
  sceneGeo?: ProjectedSceneGeo;
  highlightRegionName: string;
  assetBase: string;
  durationFrames: number;
}

function viewMatchesGlobalCenter(mapData: MapData, sceneGeo?: ProjectedSceneGeo): boolean {
  const mv = sceneGeo?.map_view;
  if (!mv) return true;
  const effZoom = sceneGeo?.effective_zoom ?? mv.zoom;
  return (
    Math.abs(mv.lat - mapData.map_center.lat) < 1e-3 &&
    Math.abs(mv.lon - mapData.map_center.lon) < 1e-3 &&
    effZoom === mapData.map_center.zoom
  );
}

export const Earth3DView: React.FC<Earth3DViewProps> = ({
  mapData,
  sceneGeo,
  highlightRegionName,
  assetBase,
  durationFrames,
}) => {
  const frame = useCurrentFrame();
  const safeDur = Math.max(durationFrames, 1);
  const view = sceneGeo?.map_view;
  const motion = view?.camera_motion ?? "fly_in";
  const targetPitch = Math.min(64, Math.max(22, view?.pitch ?? 50));
  const bStart = view?.bearing_start ?? -18;
  const bEnd = view?.bearing_end ?? 18;

  let tilt = targetPitch;
  let scale = 1.24;
  let panY = 60;
  if (motion === "fly_in") {
    tilt = interpolate(frame, [0, safeDur], [18, targetPitch], { extrapolateRight: "clamp" });
    scale = interpolate(frame, [0, safeDur], [1.02, 1.38], { extrapolateRight: "clamp" });
    panY = interpolate(frame, [0, safeDur], [10, 90], { extrapolateRight: "clamp" });
  } else if (motion === "zoom_out") {
    tilt = interpolate(frame, [0, safeDur], [targetPitch, 18], { extrapolateRight: "clamp" });
    scale = interpolate(frame, [0, safeDur], [1.36, 1.02], { extrapolateRight: "clamp" });
    panY = interpolate(frame, [0, safeDur], [90, 12], { extrapolateRight: "clamp" });
  } else if (motion === "orbit") {
    tilt = targetPitch;
    scale = interpolate(frame, [0, safeDur], [1.22, 1.28], { extrapolateRight: "clamp" });
    panY = 72;
  } else {
    tilt = interpolate(frame, [0, safeDur], [targetPitch - 6, targetPitch], { extrapolateRight: "clamp" });
    scale = interpolate(frame, [0, safeDur], [1.14, 1.3], { extrapolateRight: "clamp" });
  }

  const bearing = interpolate(frame, [0, safeDur], [bStart, bEnd], { extrapolateRight: "clamp" });
  const hasEarthTex = Boolean(sceneGeo?.earth_texture_path);
  const fallbackBackdrop =
    sceneGeo?.backdrop_path || (viewMatchesGlobalCenter(mapData, sceneGeo) ? mapData.gsi_backdrop : "");
  const textureFile = sceneGeo?.earth_texture_path || fallbackBackdrop;

  const stageW = hasEarthTex ? (sceneGeo?.earth_texture_size ?? 2560) : 1920;
  const stageH = hasEarthTex ? stageW : 1080;
  const effectiveScale = hasEarthTex ? scale * (2400 / stageW) : scale;
  const stageLeft = (1920 - stageW) / 2;
  const stageTop = (1080 - stageH) / 2;
  const canvasOffsetX = (stageW - 1920) / 2;
  const canvasOffsetY = (stageH - 1080) / 2;

  const markers = sceneGeo?.markers ?? [];
  const routes = sceneGeo?.routes ?? [];
  const lat = view?.lat ?? mapData.map_center.lat;
  const lon = view?.lon ?? mapData.map_center.lon;
  const effectiveZoom = sceneGeo?.effective_zoom ?? view?.zoom ?? mapData.map_center.zoom;
  const approxAltKm = Math.max(1.2, ((40075 / Math.pow(2, effectiveZoom)) * 0.55) / scale).toFixed(1);

  // Project each marker from 1920x1080 ground-plane coordinates to exact 2D screen coordinates
  const projectedMarkers = markers.map((mk, idx) => {
    const screen = projectEarth3DPointToScreen(mk.x, mk.y, {
      tiltDeg: tilt,
      bearingDeg: bearing,
      scale: effectiveScale,
      panY,
    });
    const inViewport =
      screen.visible &&
      screen.x >= -40 &&
      screen.x <= 1960 &&
      screen.y >= -40 &&
      screen.y <= 1120;
    return {
      origIndex: idx,
      mk,
      screen,
      inViewport,
    };
  });

  const visibleMarkers = projectedMarkers.filter((item) => item.inViewport);
  const screenMarkerInputs = visibleMarkers.map((item) => ({
    name: item.mk.name,
    kind: item.mk.kind,
    x: item.screen.x,
    y: item.screen.y,
  }));

  const solved2d = solveMapLabels({
    markers: screenMarkerInputs,
    routes: [],
    obstacles: [
      { x: 36, y: 20, w: 1120, h: 196 },
      { x: 1320, y: 24, w: 560, h: 210 },
    ],
    bounds: { x: 84, y: 148, w: 1752, h: 700 },
    primaryFontSize: 28,
    secondaryFontSize: 25,
    routeFontSize: 23,
  });

  return (
    <AbsoluteFill
      style={{
        background: `linear-gradient(180deg, #0D1724 0%, ${TOCHI_THEME.oceanBlue} 34%, ${TOCHI_THEME.bgDeep} 100%)`,
        overflow: "hidden",
      }}
    >
      {sceneGeo?.earth_video_path ? (
        <OffthreadVideo
          src={staticFile(`${assetBase}/${sceneGeo.earth_video_path}`)}
          style={{ width: "100%", height: "100%", objectFit: "cover" }}
        />
      ) : (
        <>
          {/* Tilted 3D perspective stage (absolute positioning avoids flexbox width shrinking) */}
          <div
            style={{
              position: "absolute",
              inset: 0,
              perspective: "1150px",
              perspectiveOrigin: "50% 42%",
            }}
          >
            <div
              style={{
                position: "absolute",
                left: stageLeft,
                top: stageTop,
                width: stageW,
                height: stageH,
                transformStyle: "preserve-3d",
                transformOrigin: "50% 50%",
                transform: `translateY(${panY}px) rotateX(${tilt}deg) rotateZ(${bearing}deg) scale(${effectiveScale})`,
                boxShadow: "0 40px 120px rgba(0, 0, 0, 0.85)",
              }}
            >
              {textureFile ? (
                <Img
                  src={staticFile(`${assetBase}/${textureFile}`)}
                  style={{
                    width: "100%",
                    height: "100%",
                    objectFit: "fill",
                    filter: "saturate(1.08) contrast(1.08) brightness(0.9)",
                  }}
                />
              ) : (
                <div
                  style={{
                    width: "100%",
                    height: "100%",
                    background:
                      "radial-gradient(circle, #1E3A5F 0%, #0F233D 65%, #07101C 100%)",
                  }}
                />
              )}

              {/* Ground-plane SVG mapped 1:1 onto the texture's center 1920x1080 coordinates */}
              <svg
                width={stageW}
                height={stageH}
                viewBox={`0 0 ${stageW} ${stageH}`}
                style={{
                  position: "absolute",
                  left: 0,
                  top: 0,
                  pointerEvents: "none",
                }}
              >
                <g transform={`translate(${canvasOffsetX}, ${canvasOffsetY})`}>
                  {routes.length > 0 ? (
                    <RouteAnimation routes={routes} durationFrames={safeDur} showLabels={false} />
                  ) : null}

                  {markers.map((mk, idx) => {
                    const isPrimary = idx === 0;
                    return (
                      <g key={`3d-ring-${mk.name}-${idx}`}>
                        <circle
                          cx={mk.x}
                          cy={mk.y}
                          r={isPrimary ? 34 : 22}
                          fill={isPrimary ? "rgba(239, 68, 68, 0.22)" : "rgba(250, 204, 21, 0.16)"}
                          stroke={isPrimary ? TOCHI_THEME.highlightRed : TOCHI_THEME.accentYellow}
                          strokeWidth={3.2}
                        />
                        <circle
                          cx={mk.x}
                          cy={mk.y}
                          r={4}
                          fill={isPrimary ? TOCHI_THEME.highlightRed : TOCHI_THEME.accentYellow}
                        />
                      </g>
                    );
                  })}
                </g>
              </svg>
            </div>
          </div>

          {/* Horizon atmosphere & edge vignette */}
          <div
            style={{
              position: "absolute",
              inset: 0,
              background:
                "linear-gradient(180deg, rgba(14, 38, 72, 0.92) 0%, rgba(56, 189, 248, 0.16) 17%, rgba(11, 22, 34, 0) 34%, rgba(11, 22, 34, 0) 76%, rgba(11, 22, 34, 0.72) 100%)",
              pointerEvents: "none",
            }}
          />

          {/* Screen-space 2D overlay for crisp upright labels, leader lines, and pins */}
          <svg
            width={1920}
            height={1080}
            viewBox="0 0 1920 1080"
            style={{
              position: "absolute",
              inset: 0,
              pointerEvents: "none",
              zIndex: 20,
            }}
          >
            {solved2d.markers.map((item) => {
              const entry = visibleMarkers[item.index];
              if (!entry) return null;
              return (
                <g key={`3d-leader-${entry.mk.name}-${entry.origIndex}`}>
                  <line
                    x1={entry.screen.x}
                    y1={entry.screen.y}
                    x2={item.anchor.x}
                    y2={item.anchor.y}
                    stroke={MAP_THEME.leaderLineCasing}
                    strokeWidth={5.2}
                    strokeLinecap="round"
                  />
                  <line
                    x1={entry.screen.x}
                    y1={entry.screen.y}
                    x2={item.anchor.x}
                    y2={item.anchor.y}
                    stroke={TOCHI_THEME.accentYellow}
                    strokeWidth={2.6}
                    strokeLinecap="round"
                  />
                </g>
              );
            })}

            {visibleMarkers.map((entry) => {
              const isPrimary = entry.origIndex === 0;
              return (
                <g key={`3d-pin-${entry.mk.name}-${entry.origIndex}`}>
                  <circle
                    cx={entry.screen.x}
                    cy={entry.screen.y}
                    r={isPrimary ? 10.5 : 8.5}
                    fill={MAP_THEME.markerPinOuter}
                  />
                  <circle
                    cx={entry.screen.x}
                    cy={entry.screen.y}
                    r={isPrimary ? 6.5 : 5.2}
                    fill={isPrimary ? MAP_THEME.markerPinAccent : MAP_THEME.markerPinInner}
                    stroke={MAP_THEME.markerPinOuter}
                    strokeWidth={1.5}
                  />
                </g>
              );
            })}

            {solved2d.markers.map((item) => {
              const entry = visibleMarkers[item.index];
              if (!entry) return null;
              const isPrimary = entry.origIndex === 0;
              const lineH = Math.round(item.fontSize * 1.28);
              return (
                <g key={`3d-mk-${entry.mk.name}-${entry.origIndex}`}>
                  <rect
                    x={item.box.x + 2}
                    y={item.box.y + 4}
                    width={item.box.w}
                    height={item.box.h}
                    rx={10}
                    fill="rgba(8, 15, 26, 0.48)"
                  />
                  <rect
                    x={item.box.x}
                    y={item.box.y}
                    width={item.box.w}
                    height={item.box.h}
                    rx={10}
                    fill={isPrimary ? "rgba(185, 28, 28, 0.94)" : "rgba(9, 16, 28, 0.92)"}
                    stroke={TOCHI_THEME.accentYellow}
                    strokeWidth={2.5}
                  />
                  {item.lines.map((line, lIdx) => (
                    <text
                      key={lIdx}
                      x={item.box.x + item.box.w / 2}
                      y={item.box.y + 10 + item.fontSize + lIdx * lineH}
                      textAnchor="middle"
                      fill={TOCHI_THEME.textWhite}
                      fontSize={item.fontSize}
                      fontWeight={TOCHI_THEME.weightBlack}
                      fontFamily={TOCHI_THEME.displayFontFamily}
                    >
                      {line}
                    </text>
                  ))}
                </g>
              );
            })}
          </svg>
        </>
      )}

      {/* Google Earth-style 3D Telemetry HUD (top-right below watermark) */}
      <div
        style={{
          position: "absolute",
          right: 44,
          top: 112,
          display: "flex",
          flexDirection: "column",
          alignItems: "flex-end",
          gap: 10,
          fontFamily: TOCHI_THEME.displayFontFamily,
          zIndex: 25,
        }}
      >
        <div
          style={{
            backgroundColor: "rgba(9, 16, 28, 0.9)",
            border: `2.5px solid ${TOCHI_THEME.accentCyan}`,
            borderRadius: 12,
            padding: "12px 20px",
            display: "flex",
            alignItems: "center",
            gap: 14,
            boxShadow: "0 10px 28px rgba(0, 0, 0, 0.5)",
          }}
        >
          {/* Compass Rose */}
          <svg
            width={44}
            height={44}
            viewBox="0 0 40 40"
            style={{ transform: `rotate(${-bearing}deg)` }}
          >
            <circle cx={20} cy={20} r={17} fill="none" stroke="rgba(148,163,184,0.55)" strokeWidth={1.8} />
            <polygon points="20,4 25,20 20,17 15,20" fill={TOCHI_THEME.highlightRed} />
            <polygon points="20,36 25,20 20,23 15,20" fill={TOCHI_THEME.textMuted} />
          </svg>
          <div>
            <div style={{ fontSize: 20, fontWeight: TOCHI_THEME.weightBlack, color: TOCHI_THEME.accentCyan }}>
              3D AERIAL VIEW {highlightRegionName ? `| ${highlightRegionName}` : ""}
            </div>
            <div style={{ fontSize: 21, color: TOCHI_THEME.textWhite, fontWeight: TOCHI_THEME.weightBold, marginTop: 2 }}>
              {lat.toFixed(3)}°N, {lon.toFixed(3)}°E ・ ALT ~{approxAltKm}km ・ TILT {Math.round(tilt)}°
            </div>
          </div>
        </div>
      </div>
    </AbsoluteFill>
  );
};
