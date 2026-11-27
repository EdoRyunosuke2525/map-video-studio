import React from "react";
import { AbsoluteFill, Img, OffthreadVideo, interpolate, staticFile, useCurrentFrame } from "remotion";
import { MapData, ProjectedSceneGeo } from "../types";
import { TOCHI_THEME } from "../theme";
import { RouteAnimation } from "./RouteAnimation";

interface Earth3DViewProps {
  mapData: MapData;
  sceneGeo?: ProjectedSceneGeo;
  highlightRegionName: string;
  assetBase: string;
  durationFrames: number;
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
  const textureFile =
    sceneGeo?.earth_texture_path || sceneGeo?.backdrop_path || mapData.gsi_backdrop;
  const markers = sceneGeo?.markers ?? [];
  const lat = view?.lat ?? mapData.map_center.lat;
  const lon = view?.lon ?? mapData.map_center.lon;
  const zoom = view?.zoom ?? mapData.map_center.zoom;
  const approxAltKm = Math.max(1.2, (40075 / Math.pow(2, zoom)) * 0.55 / scale).toFixed(1);

  return (
    <AbsoluteFill
      style={{
        background: "linear-gradient(180deg, #061224 0%, #0E2342 32%, #0B1622 100%)",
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
          {/* Tilted 3D perspective stage */}
          <div
            style={{
              position: "absolute",
              inset: 0,
              perspective: "1150px",
              perspectiveOrigin: "50% 42%",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
            }}
          >
            <div
              style={{
                width: 2400,
                height: 2400,
                position: "relative",
                transformStyle: "preserve-3d",
                transform: `translateY(${panY}px) rotateX(${tilt}deg) rotateZ(${bearing}deg) scale(${scale})`,
                boxShadow: "0 40px 120px rgba(0, 0, 0, 0.85)",
              }}
            >
              {textureFile ? (
                <Img
                  src={staticFile(`${assetBase}/${textureFile}`)}
                  style={{
                    width: "100%",
                    height: "100%",
                    objectFit: "cover",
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

              {/* Map overlay SVG mapped cleanly onto center 1920x1080 region */}
              <svg
                width={1920}
                height={1080}
                viewBox="0 0 1920 1080"
                style={{
                  position: "absolute",
                  left: 240,
                  top: 660,
                  transform: "scale(0.9375)",
                  transformOrigin: "center center",
                  pointerEvents: "none",
                }}
              >
                {sceneGeo?.routes ? (
                  <RouteAnimation routes={sceneGeo.routes} durationFrames={safeDur} />
                ) : null}
                {markers.map((mk, idx) => {
                  const isPrimary = idx === 0;
                  return (
                    <g key={`${mk.name}-${idx}`} transform={`translate(${mk.x}, ${mk.y})`}>
                      {/* Target ring on ground */}
                      <circle
                        r={isPrimary ? 46 : 22}
                        fill={isPrimary ? "rgba(239, 68, 68, 0.25)" : "rgba(250, 204, 21, 0.16)"}
                        stroke={isPrimary ? TOCHI_THEME.highlightRed : TOCHI_THEME.accentYellow}
                        strokeWidth={3}
                      />
                      {/* Vertical stem & counter-rotated badge */}
                      <line
                        x1={0}
                        y1={0}
                        x2={0}
                        y2={-75}
                        stroke={TOCHI_THEME.accentYellow}
                        strokeWidth={4}
                      />
                      <g transform={`translate(0, -82) rotate(${-bearing})`}>
                        <rect
                          x={-95}
                          y={-22}
                          width={Math.max(190, mk.name.length * 24 + 44)}
                          height={40}
                          rx={9}
                          fill={isPrimary ? "rgba(185, 28, 28, 0.94)" : TOCHI_THEME.pillDark}
                          stroke={TOCHI_THEME.accentYellow}
                          strokeWidth={2}
                        />
                        <text
                          x={-78}
                          y={6}
                          fill={TOCHI_THEME.textWhite}
                          fontSize={22}
                          fontWeight={900}
                          fontFamily={TOCHI_THEME.fontFamily}
                        >
                          {mk.name}
                        </text>
                      </g>
                    </g>
                  );
                })}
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
        </>
      )}

      {/* Google Earth-style 3D Telemetry HUD (top-right below watermark) */}
      <div
        style={{
          position: "absolute",
          right: 48,
          top: 118,
          display: "flex",
          flexDirection: "column",
          alignItems: "flex-end",
          gap: 10,
          fontFamily: TOCHI_THEME.fontFamily,
          zIndex: 25,
        }}
      >
        <div
          style={{
            backgroundColor: "rgba(9, 16, 28, 0.88)",
            border: `2px solid ${TOCHI_THEME.accentCyan}`,
            borderRadius: 12,
            padding: "10px 18px",
            display: "flex",
            alignItems: "center",
            gap: 14,
          }}
        >
          {/* Compass Rose */}
          <svg
            width={40}
            height={40}
            viewBox="0 0 40 40"
            style={{ transform: `rotate(${-bearing}deg)` }}
          >
            <circle cx={20} cy={20} r={17} fill="none" stroke="rgba(148,163,184,0.5)" strokeWidth={1.5} />
            <polygon points="20,4 25,20 20,17 15,20" fill={TOCHI_THEME.highlightRed} />
            <polygon points="20,36 25,20 20,23 15,20" fill={TOCHI_THEME.textMuted} />
          </svg>
          <div>
            <div style={{ fontSize: 14, fontWeight: 800, color: TOCHI_THEME.accentCyan }}>
              3D AERIAL VIEW {highlightRegionName ? `| ${highlightRegionName}` : ""}
            </div>
            <div style={{ fontSize: 15, color: TOCHI_THEME.textWhite, fontWeight: 700, marginTop: 2 }}>
              {lat.toFixed(3)}°N, {lon.toFixed(3)}°E ・ ALT ~{approxAltKm}km ・ TILT {Math.round(tilt)}°
            </div>
          </div>
        </div>
      </div>
    </AbsoluteFill>
  );
};
