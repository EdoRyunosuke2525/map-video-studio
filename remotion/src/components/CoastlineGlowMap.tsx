import React from "react";
import { AbsoluteFill, Img, interpolate, staticFile, useCurrentFrame } from "remotion";
import { MapData, ProjectedSceneGeo } from "../types";
import { MAP_THEME, SAFE_AREA, TOCHI_THEME } from "../theme";
import { pointsToSmoothSvgPath, polygonToSvgPath } from "../utils/geoPath";
import { Rect, solveMapLabels } from "../utils/layout";

interface CoastlineGlowMapProps {
  mapData: MapData;
  sceneGeo?: ProjectedSceneGeo;
  headline?: string;
  highlightRegionName?: string;
  assetBase: string;
  durationFrames: number;
}

export const CoastlineGlowMap: React.FC<CoastlineGlowMapProps> = ({
  mapData,
  sceneGeo,
  headline = "",
  highlightRegionName = "",
  assetBase,
  durationFrames,
}) => {
  const frame = useCurrentFrame();
  const safeDur = Math.max(1, durationFrames);
  const mv = sceneGeo?.map_view;
  const effZoom = sceneGeo?.effective_zoom ?? mv?.zoom ?? mapData.map_center.zoom;
  const viewMatchesGlobal =
    !mv ||
    (Math.abs(mv.lat - mapData.map_center.lat) < 1e-3 &&
      Math.abs(mv.lon - mapData.map_center.lon) < 1e-3 &&
      effZoom === mapData.map_center.zoom);
  const backdropFile = sceneGeo?.backdrop_path || (viewMatchesGlobal ? mapData.gsi_backdrop : "");
  const routes = sceneGeo?.routes ?? [];
  const regions = sceneGeo?.regions ?? [];
  const markers = sceneGeo?.markers ?? [];
  const eyebrow = sceneGeo?.eyebrow || (highlightRegionName ? highlightRegionName.toUpperCase() : "");

  const motion = sceneGeo?.map_view?.camera_motion ?? "zoom_in";
  let zoom = 1.02;
  let panX = 0;
  let panY = 0;
  if (motion === "zoom_out") {
    zoom = interpolate(frame, [0, safeDur], [1.055, 1.0], { extrapolateRight: "clamp" });
  } else if (motion === "pan") {
    zoom = 1.035;
    panX = interpolate(frame, [0, safeDur], [14, -14], { extrapolateRight: "clamp" });
    panY = interpolate(frame, [0, safeDur], [6, -6], { extrapolateRight: "clamp" });
  } else if (motion === "static") {
    zoom = 1.0;
  } else {
    zoom = interpolate(frame, [0, safeDur], [1.0, 1.045], { extrapolateRight: "clamp" });
    panX = interpolate(frame, [0, safeDur], [0, -10], { extrapolateRight: "clamp" });
  }

  const drawProgress = interpolate(frame, [6, Math.max(26, Math.min(safeDur * 0.65, 86))], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const regionOpacity = interpolate(frame, [0, 14], [0, 1], { extrapolateRight: "clamp" });

  const obstacles: Rect[] = [];
  if (headline) {
    obstacles.push({ x: 36, y: 24, w: 720, h: 120 });
  }
  const solved = solveMapLabels({
    markers,
    routes: [],
    obstacles,
    bounds: {
      x: 84,
      y: 96,
      w: SAFE_AREA.width - 168,
      h: SAFE_AREA.height - SAFE_AREA.bottomReserved - 96,
    },
    primaryFontSize: 26,
    secondaryFontSize: 23,
  });

  return (
    <AbsoluteFill
      style={{
        background: `radial-gradient(circle at 50% 45%, #112A48 0%, #09182E 60%, #050D1A 100%)`,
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
              opacity: 0.9,
              filter: "brightness(0.78) contrast(1.12) saturate(0.95)",
            }}
          />
        ) : null}

        <svg width={1920} height={1080} viewBox="0 0 1920 1080" style={{ position: "absolute", inset: 0 }}>
          <defs>
            <filter id="coastOuterGlow" x="-30%" y="-30%" width="160%" height="160%">
              <feGaussianBlur stdDeviation="8" result="blur" />
            </filter>
            <filter id="coastMidGlow" x="-20%" y="-20%" width="140%" height="140%">
              <feGaussianBlur stdDeviation="3" result="blur" />
            </filter>
          </defs>

          {/* Optional region highlights (e.g. translucent green/olive municipality overlays) */}
          {regions.map((reg, rIdx) => {
            const isGreen = reg.style === "green_fill";
            const isAmber = reg.style === "amber_glow";
            const fill =
              reg.fill_color ||
              (isGreen
                ? "rgba(48, 122, 74, 0.42)"
                : isAmber
                  ? "rgba(245, 158, 11, 0.14)"
                  : MAP_THEME.coralFill);
            const stroke =
              reg.stroke_color ||
              (isGreen ? "#F8FAFC" : isAmber ? MAP_THEME.coastGlowMid : MAP_THEME.coralStroke);
            return (
              <g key={`reg-${reg.name}-${rIdx}`} style={{ opacity: regionOpacity }}>
                {reg.polygons.map((ring, pIdx) => {
                  const d = polygonToSvgPath(ring);
                  if (!d) return null;
                  return (
                    <g key={pIdx}>
                      {isAmber ? (
                        <path
                          d={d}
                          fill="none"
                          stroke={MAP_THEME.coastGlowOuter}
                          strokeWidth={14}
                          opacity={0.45}
                          filter="url(#coastOuterGlow)"
                          strokeLinejoin="round"
                        />
                      ) : null}
                      <path
                        d={d}
                        fill={fill}
                        stroke={stroke}
                        strokeWidth={isGreen ? 2.2 : 3}
                        strokeLinejoin="round"
                      />
                    </g>
                  );
                })}
              </g>
            );
          })}

          {/* Multi-pass glowing amber/gold coastline or highlight curves */}
          {routes.map((rt, idx) => {
            const allPolys = [rt.points ?? [], ...(rt.sub_paths ?? [])].filter((p) => p.length >= 2);
            const scale = rt.stroke_scale ?? 1.0;
            return (
              <g key={`glow-rt-${rt.label}-${idx}`}>
                {allPolys.map((poly, pIdx) => {
                  const d = pointsToSmoothSvgPath(poly);
                  const tipIdx = Math.min(poly.length - 1, Math.floor(drawProgress * (poly.length - 1)));
                  const tipPt = poly[tipIdx];
                  return (
                    <g key={pIdx}>
                      {/* Outer wide amber glow */}
                      <path
                        d={d}
                        fill="none"
                        stroke={MAP_THEME.coastGlowOuter}
                        strokeWidth={24 * scale}
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        opacity={0.58}
                        filter="url(#coastOuterGlow)"
                        pathLength={1}
                        strokeDasharray="1"
                        strokeDashoffset={1 - drawProgress}
                      />
                      {/* Mid warm gold glow */}
                      <path
                        d={d}
                        fill="none"
                        stroke={MAP_THEME.coastGlowMid}
                        strokeWidth={11.5 * scale}
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        opacity={0.86}
                        filter="url(#coastMidGlow)"
                        pathLength={1}
                        strokeDasharray="1"
                        strokeDashoffset={1 - drawProgress}
                      />
                      {/* Crisp bright core line */}
                      <path
                        d={d}
                        fill="none"
                        stroke={MAP_THEME.coastGlowCore}
                        strokeWidth={4.6 * scale}
                        strokeLinecap="round"
                        strokeLinejoin="round"
                        pathLength={1}
                        strokeDasharray="1"
                        strokeDashoffset={1 - drawProgress}
                      />
                      {drawProgress > 0.03 && drawProgress < 0.99 && tipPt ? (
                        <circle
                          cx={tipPt.x}
                          cy={tipPt.y}
                          r={8}
                          fill="#FFFFFF"
                          stroke={MAP_THEME.coastGlowOuter}
                          strokeWidth={4}
                        />
                      ) : null}
                    </g>
                  );
                })}
              </g>
            );
          })}

          {/* Unified leader lines & pins */}
          {solved.markers.map((item) => {
            if (!item.needsLeader) return null;
            return (
              <g key={`cg-leader-${item.index}`}>
                <line
                  x1={item.target.x}
                  y1={item.target.y}
                  x2={item.anchor.x}
                  y2={item.anchor.y}
                  stroke={MAP_THEME.leaderLineCasing}
                  strokeWidth={4.5}
                  strokeLinecap="round"
                />
                <line
                  x1={item.target.x}
                  y1={item.target.y}
                  x2={item.anchor.x}
                  y2={item.anchor.y}
                  stroke={MAP_THEME.leaderLineStroke}
                  strokeWidth={2}
                  strokeLinecap="round"
                />
              </g>
            );
          })}

          {markers.map((mk, idx) => (
            <g key={`cg-pin-${mk.name}-${idx}`}>
              <circle cx={mk.x} cy={mk.y} r={8.5} fill={MAP_THEME.markerPinOuter} />
              <circle
                cx={mk.x}
                cy={mk.y}
                r={5.5}
                fill={idx === 0 ? MAP_THEME.markerPinAccent : MAP_THEME.markerPinInner}
              />
            </g>
          ))}

          {solved.markers.map((item) => {
            const mk = markers[item.index];
            const lineH = Math.round(item.fontSize * 1.28);
            return (
              <g key={`cg-lbl-${mk.name}-${item.index}`}>
                <rect
                  x={item.box.x}
                  y={item.box.y}
                  width={item.box.w}
                  height={item.box.h}
                  rx={MAP_THEME.cardRadius}
                  fill={MAP_THEME.cardDarkBg}
                  stroke={item.index === 0 ? MAP_THEME.accentOrange : MAP_THEME.cardBorder}
                  strokeWidth={1.8}
                />
                {item.lines.map((line, lIdx) => (
                  <text
                    key={lIdx}
                    x={item.box.x + item.box.w / 2}
                    y={item.box.y + 10 + item.fontSize + lIdx * lineH}
                    textAnchor="middle"
                    fill="#FFFFFF"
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
      </div>

      {/* Optional clean top-left documentary title card */}
      {headline ? (
        <div
          style={{
            position: "absolute",
            left: 48,
            top: 34,
            backgroundColor: MAP_THEME.cardTitleBg,
            border: `1px solid ${MAP_THEME.cardBorder}`,
            borderRadius: MAP_THEME.cardRadius,
            padding: "12px 24px",
            boxShadow: MAP_THEME.cardShadow,
            zIndex: 22,
          }}
        >
          {eyebrow ? (
            <div
              style={{
                fontFamily: TOCHI_THEME.fontFamily,
                fontSize: 20,
                fontWeight: TOCHI_THEME.weightBold,
                color: MAP_THEME.eyebrowGold,
                letterSpacing: "0.10em",
                marginBottom: 2,
              }}
            >
              {eyebrow}
            </div>
          ) : null}
          <div
            style={{
              fontFamily: TOCHI_THEME.displayFontFamily,
              fontSize: 34,
              fontWeight: TOCHI_THEME.weightBlack,
              color: "#FFFFFF",
              lineHeight: 1.24,
            }}
          >
            {headline}
          </div>
        </div>
      ) : null}
    </AbsoluteFill>
  );
};
