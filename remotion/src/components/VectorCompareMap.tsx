import React from "react";
import { AbsoluteFill, Img, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { MapData, ProjectedSceneGeo } from "../types";
import { MAP_THEME, SAFE_AREA, TOCHI_THEME } from "../theme";
import { curvedArrowPath, pointsToSmoothSvgPath, polygonToSvgPath } from "../utils/geoPath";
import { Rect, solveMapLabels } from "../utils/layout";

interface VectorCompareMapProps {
  mapData: MapData;
  sceneGeo?: ProjectedSceneGeo;
  headline?: string;
  assetBase: string;
  durationFrames: number;
}

export const VectorCompareMap: React.FC<VectorCompareMapProps> = ({
  mapData,
  sceneGeo,
  headline = "",
  assetBase,
  durationFrames,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const safeDur = Math.max(1, durationFrames);

  const mv = sceneGeo?.map_view;
  const effZoom = sceneGeo?.effective_zoom ?? mv?.zoom ?? mapData.map_center.zoom;
  const viewMatchesGlobal =
    !mv ||
    (Math.abs(mv.lat - mapData.map_center.lat) < 1e-3 &&
      Math.abs(mv.lon - mapData.map_center.lon) < 1e-3 &&
      effZoom === mapData.map_center.zoom);
  const backdropFile = sceneGeo?.backdrop_path || (viewMatchesGlobal ? mapData.gsi_backdrop : "");
  const regions = sceneGeo?.regions ?? [];
  const routes = sceneGeo?.routes ?? [];
  const markers = sceneGeo?.markers ?? [];
  const bannerText = sceneGeo?.banner_text || headline;

  const zoom = interpolate(frame, [0, safeDur], [1.0, 1.035], { extrapolateRight: "clamp" });
  const arrowProgress = interpolate(frame, [10, Math.max(28, Math.min(safeDur * 0.55, 68))], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const bannerEntrance = spring({ frame, fps, config: { damping: 18, stiffness: 120 } });

  const obstacles: Rect[] = [];
  if (bannerText) {
    obstacles.push({ x: 360, y: 20, w: 1200, h: 112 });
  }

  const solved = solveMapLabels({
    markers,
    routes,
    obstacles,
    bounds: {
      x: 84,
      y: 120,
      w: SAFE_AREA.width - 168,
      h: SAFE_AREA.height - SAFE_AREA.bottomReserved - 120,
    },
    primaryFontSize: 27,
    secondaryFontSize: 26,
    routeFontSize: 22,
  });

  return (
    <AbsoluteFill
      style={{
        background: `radial-gradient(circle at 50% 45%, #122947 0%, #09172B 65%, #050C17 100%)`,
        overflow: "hidden",
      }}
    >
      <div
        style={{
          width: 1920,
          height: 1080,
          transform: `scale(${zoom})`,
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
              filter: "brightness(0.75) contrast(1.14) saturate(0.95)",
            }}
          />
        ) : null}

        <svg width={1920} height={1080} viewBox="0 0 1920 1080" style={{ position: "absolute", inset: 0 }}>
          {/* Coral double-stroke region contours */}
          {regions.map((reg, rIdx) => (
            <g key={`vc-reg-${reg.name}-${rIdx}`}>
              {reg.polygons.map((ring, pIdx) => {
                const d = polygonToSvgPath(ring);
                if (!d) return null;
                return (
                  <g key={pIdx}>
                    <path
                      d={d}
                      fill="none"
                      stroke={MAP_THEME.coralGlow}
                      strokeWidth={13}
                      strokeLinejoin="round"
                    />
                    <path
                      d={d}
                      fill={reg.fill_color || MAP_THEME.coralFill}
                      stroke={reg.stroke_color || MAP_THEME.coralStroke}
                      strokeWidth={3.2}
                      strokeLinejoin="round"
                    />
                  </g>
                );
              })}
            </g>
          ))}

          {/* Strategic white-haloed red vector arrows */}
          {routes.map((rt, idx) => {
            const pts = rt.points ?? [];
            if (pts.length < 2) return null;

            const isStraightOrCurvedPair = rt.kind === "vector_arrow" || pts.length === 2;
            let pathD = "";
            let tipX = pts[pts.length - 1].x;
            let tipY = pts[pts.length - 1].y;
            let tipAngle = 0;

            if (isStraightOrCurvedPair) {
              const p0 = pts[0];
              const p1 = pts[pts.length - 1];
              const res = curvedArrowPath(p0, p1, Boolean(rt.curved));
              pathD = res.d;
              tipX = res.tip.x;
              tipY = res.tip.y;
              tipAngle = res.tipAngleDeg;
            } else {
              pathD = pointsToSmoothSvgPath(pts);
              const prev = pts[pts.length - 2];
              const last = pts[pts.length - 1];
              tipAngle = (Math.atan2(last.y - prev.y, last.x - prev.x) * 180) / Math.PI;
            }

            const headScale = interpolate(arrowProgress, [0.76, 1.0], [0.2, 1.0], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            });

            return (
              <g key={`vc-arrow-${rt.label}-${idx}`}>
                {/* Crisp white outer halo */}
                <path
                  d={pathD}
                  fill="none"
                  stroke={MAP_THEME.vectorArrowHalo}
                  strokeWidth={10.5}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  pathLength={1}
                  strokeDasharray="1"
                  strokeDashoffset={1 - arrowProgress}
                />
                {/* Vivid red inner vector shaft */}
                <path
                  d={pathD}
                  fill="none"
                  stroke={MAP_THEME.vectorArrowRed}
                  strokeWidth={6}
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  pathLength={1}
                  strokeDasharray="1"
                  strokeDashoffset={1 - arrowProgress}
                />
                {/* Sharp arrowhead */}
                {arrowProgress > 0.76 ? (
                  <g transform={`translate(${tipX}, ${tipY}) rotate(${tipAngle}) scale(${headScale})`}>
                    <polygon
                      points="4,0 -22,-13 -16,0 -22,13"
                      fill={MAP_THEME.vectorArrowRed}
                      stroke={MAP_THEME.vectorArrowHalo}
                      strokeWidth={2.5}
                      strokeLinejoin="round"
                    />
                  </g>
                ) : null}
              </g>
            );
          })}

          {/* Thin white leader lines from marker dots to dark navy rounded label boxes */}
          {solved.markers.map((item) => {
            if (!item.needsLeader && Math.hypot(item.anchor.x - item.target.x, item.anchor.y - item.target.y) < 12) {
              return null;
            }
            return (
              <g key={`vc-leader-${item.index}`}>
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
                  strokeWidth={2.2}
                  strokeLinecap="round"
                />
              </g>
            );
          })}

          {/* Crisp hub markers */}
          {markers.map((mk, idx) => (
            <g key={`vc-pin-${mk.name}-${idx}`}>
              <circle cx={mk.x} cy={mk.y} r={10} fill="#101824" />
              <circle
                cx={mk.x}
                cy={mk.y}
                r={7}
                fill={idx === 0 ? "#FFFFFF" : MAP_THEME.vectorArrowRed}
                stroke="#FFFFFF"
                strokeWidth={2}
              />
            </g>
          ))}

          {/* Unified dark navy rounded-rect label cards */}
          {solved.markers.map((item) => {
            const mk = markers[item.index];
            const lineH = Math.round(item.fontSize * 1.28);
            return (
              <g key={`vc-lbl-${mk.name}-${item.index}`}>
                <rect
                  x={item.box.x + 2}
                  y={item.box.y + 4}
                  width={item.box.w}
                  height={item.box.h}
                  rx={MAP_THEME.cardRadius}
                  fill="rgba(5, 10, 20, 0.45)"
                />
                <rect
                  x={item.box.x}
                  y={item.box.y}
                  width={item.box.w}
                  height={item.box.h}
                  rx={MAP_THEME.cardRadius}
                  fill={MAP_THEME.cardDarkBg}
                  stroke={MAP_THEME.cardBorder}
                  strokeWidth={1.6}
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

      {/* Top-center dark navy strategic banner */}
      {bannerText ? (
        <div
          style={{
            position: "absolute",
            top: 32,
            left: "50%",
            transform: `translate(-50%, ${interpolate(bannerEntrance, [0, 1], [-12, 0])}px)`,
            backgroundColor: MAP_THEME.cardDarkBg,
            border: `1.5px solid ${MAP_THEME.cardBorder}`,
            borderRadius: MAP_THEME.cardRadius,
            padding: "13px 38px",
            fontFamily: TOCHI_THEME.displayFontFamily,
            fontSize: 36,
            fontWeight: TOCHI_THEME.weightBlack,
            color: "#FFFFFF",
            letterSpacing: "0.02em",
            boxShadow: MAP_THEME.cardShadow,
            whiteSpace: "nowrap",
            zIndex: 24,
          }}
        >
          {bannerText}
        </div>
      ) : null}
    </AbsoluteFill>
  );
};
