import React from "react";
import { AbsoluteFill, Img, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { MapData, ProjectedSceneGeo } from "../types";
import { MAP_THEME, SAFE_AREA, TOCHI_THEME } from "../theme";
import { curvedArrowPath, pointsToSmoothSvgPath, segIntersectsRectGeo } from "../utils/geoPath";
import {
  estimateTextWidth,
  extractRouteGeometrySegments,
  Rect,
  solveMapLabels,
} from "../utils/layout";
import {
  RegionHighlightOverlay,
  RegionLabelsLayer,
  resolveRegionLabelPlacements,
} from "./RegionHighlightOverlay";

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

  const uiObstacles: Rect[] = [];
  if (bannerText) {
    const bannerW = Math.min(1480, Math.max(420, estimateTextWidth(bannerText, 36) + 96));
    uiObstacles.push({ x: (1920 - bannerW) / 2, y: 20, w: bannerW, h: 98 });
  }

  const labelBounds: Rect = {
    x: 84,
    y: 120,
    w: SAFE_AREA.width - 168,
    h: SAFE_AREA.height - SAFE_AREA.bottomReserved - 120,
  };
  const pinRects: Rect[] = markers.map((mk, idx) => {
    const r = idx === 0 ? 22 : 16;
    return { x: mk.x - r, y: mk.y - r, w: r * 2, h: r * 2 };
  });

  // Pass 1: initial arrow geometry avoiding UI banners
  const pass1Routes = routes.map((rt) => {
    const pts = rt.points ?? [];
    if (pts.length < 2) return rt;
    if (rt.kind === "vector_arrow" || pts.length === 2) {
      const res = curvedArrowPath(pts[0], pts[pts.length - 1], Boolean(rt.curved), {
        obstacles: uiObstacles,
      });
      return { ...rt, sampledPoints: res.samplePoints };
    }
    return rt;
  });

  // Pass 2: solve marker label boxes clear of banners and Pass 1 arrows
  let solved = solveMapLabels({
    markers,
    routes: pass1Routes,
    obstacles: uiObstacles,
    bounds: labelBounds,
    primaryFontSize: 27,
    secondaryFontSize: 26,
    routeFontSize: 22,
  });

  const geom1 = extractRouteGeometrySegments(pass1Routes, uiObstacles);
  let regionLabelPlacements = resolveRegionLabelPlacements(
    regions,
    [...uiObstacles, ...solved.markers.map((m) => m.box)],
    {
      ...geom1,
      pinRects,
      bounds: labelBounds,
    }
  );
  const arrowObstacles: Rect[] = [
    ...uiObstacles,
    ...solved.markers.map((m) => m.box),
    ...regionLabelPlacements.map((p) => p.box),
  ];

  // Pass 3: finalize arrows routing cleanly around placed label boxes & banners
  const finalArrowGeoms = routes.map((rt) => {
    const pts = rt.points ?? [];
    if (pts.length < 2) return null;
    if (rt.kind === "vector_arrow" || pts.length === 2) {
      return {
        isArrow: true as const,
        ...curvedArrowPath(pts[0], pts[pts.length - 1], Boolean(rt.curved), {
          obstacles: arrowObstacles,
        }),
      };
    }
    const prev = pts[pts.length - 2];
    const last = pts[pts.length - 1];
    return {
      isArrow: false as const,
      d: pointsToSmoothSvgPath(pts),
      tip: last,
      tipAngleDeg: (Math.atan2(last.y - prev.y, last.x - prev.x) * 180) / Math.PI,
      samplePoints: pts,
    };
  });

  // Pass 4: if any finalized arrow had to pass near a label box, re-solve labels strictly around final arrow paths
  const finalBoxes = [...solved.markers.map((m) => m.box), ...regionLabelPlacements.map((p) => p.box)];
  const hasFinalOverlap = finalArrowGeoms.some((geom) => {
    const pts = geom?.samplePoints ?? [];
    for (let i = 0; i < pts.length - 1; i++) {
      for (const box of finalBoxes) {
        if (segIntersectsRectGeo(pts[i], pts[i + 1], box, 8)) return true;
      }
    }
    return false;
  });
  if (hasFinalOverlap) {
    const finalRoutesInput = routes.map((rt, idx) => {
      const g = finalArrowGeoms[idx];
      return g && g.samplePoints ? { ...rt, sampledPoints: g.samplePoints } : rt;
    });
    solved = solveMapLabels({
      markers,
      routes: finalRoutesInput,
      obstacles: uiObstacles,
      bounds: labelBounds,
      primaryFontSize: 27,
      secondaryFontSize: 26,
      routeFontSize: 22,
    });
    const geomFinal = extractRouteGeometrySegments(finalRoutesInput, arrowObstacles);
    regionLabelPlacements = resolveRegionLabelPlacements(
      regions,
      [...uiObstacles, ...solved.markers.map((m) => m.box)],
      {
        ...geomFinal,
        pinRects,
        bounds: labelBounds,
      }
    );
  }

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
          {/* Double-stroke region/municipality contours (polygons below arrows; badges rendered above) */}
          <RegionHighlightOverlay regions={regions} showLabels={false} />

          {/* Strategic white-haloed red vector arrows */}
          {routes.map((rt, idx) => {
            const geom = finalArrowGeoms[idx];
            if (!geom) return null;
            const pathD = geom.d;
            const tipX = geom.tip.x;
            const tipY = geom.tip.y;
            const tipAngle = geom.tipAngleDeg;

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

          {/* Region label cards rendered strictly above arrows & pins */}
          <RegionLabelsLayer placements={regionLabelPlacements} />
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
