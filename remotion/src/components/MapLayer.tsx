import React from "react";
import { AbsoluteFill, Easing, Img, interpolate, staticFile, useCurrentFrame } from "remotion";
import { MapData, MapStyle, ProjectedSceneGeo } from "../types";
import { FONT_SIZES, SAFE_AREA, TOCHI_THEME, MAP_THEME } from "../theme";
import { curvedArrowPath, polygonToSvgPath, segIntersectsRectGeo } from "../utils/geoPath";
import {
  extractRouteGeometrySegments,
  Rect,
  solveMapLabels,
} from "../utils/layout";
import {
  RegionHighlightOverlay,
  RegionLabelsLayer,
  resolveRegionLabelPlacements,
} from "./RegionHighlightOverlay";
import { RouteAnimation } from "./RouteAnimation";

interface MapLayerProps {
  mapData: MapData;
  sceneGeo?: ProjectedSceneGeo;
  highlightRegionName: string;
  assetBase: string;
  durationFrames: number;
  dimForOverlay?: boolean;
  hasElevationLegend?: boolean;
  hasMapBarOverlay?: boolean;
  hasTerrainProfile?: boolean;
  compactHeader?: boolean;
  children?: React.ReactNode;
}

const ROUTE_COLORS: Record<string, string> = {
  rail: TOCHI_THEME.accentYellow,
  river: MAP_THEME.riverCoreBlue,
  diversion: MAP_THEME.diversionFill,
  coastline: MAP_THEME.coastGlowMid,
  vector_arrow: MAP_THEME.vectorArrowRed,
  tributary: MAP_THEME.tributaryWhite,
  sea: TOCHI_THEME.accentBlue,
  road: TOCHI_THEME.highlightTerracotta,
  border: TOCHI_THEME.highlightRed,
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
  satellite_dark: "衛星画像（高コントラスト）",
  shaded_relief_hydro: "陰影起伏・水系図",
  choropleth_grid: "都道府県階級区分図",
  night_lights: "夜間光・都市分布マップ",
};

function getBackdropFilter(style: MapStyle): string {
  switch (style) {
    case "std":
    case "pale":
      return "saturate(0.8) contrast(1.08) brightness(0.76)";
    case "blank":
      return "invert(0.88) hue-rotate(180deg) saturate(0.5) contrast(1.08) brightness(0.84)";
    case "hillshade":
      return "contrast(1.22) brightness(0.76) saturate(0.4)";
    case "aerial":
      return "saturate(1.05) contrast(1.06) brightness(0.84)";
    case "satellite_dark":
      return "brightness(0.76) contrast(1.12) saturate(0.95)";
    case "shaded_relief_hydro":
      return "contrast(1.06) brightness(0.96)";
    case "night_lights":
      return "contrast(1.05) brightness(0.98)";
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
  hasElevationLegend = false,
  hasMapBarOverlay = false,
  hasTerrainProfile = false,
  compactHeader = false,
  children,
}) => {
  const frame = useCurrentFrame();
  const safeDur = Math.max(durationFrames, 1);
  const motion = sceneGeo?.map_view?.camera_motion ?? "zoom_in";

  // Camera moves use an ease-in-out curve instead of linear interpolation (linear Ken Burns
  // reads as mechanical drift). Magnitudes stay ≤ ~6.5% so pre-solved label/obstacle
  // positions remain valid. `fly_in` and `orbit` now get their own moves instead of
  // silently falling back to `zoom_in`.
  const camEase = Easing.inOut(Easing.cubic);
  const camOpts = { extrapolateLeft: "clamp" as const, extrapolateRight: "clamp" as const, easing: camEase };
  let zoom = 1.02;
  let panX = 0;
  let panY = 0;
  let rotate = 0;
  if (motion === "zoom_out") {
    zoom = interpolate(frame, [0, safeDur], [1.08, 1.0], camOpts);
    panX = interpolate(frame, [0, safeDur], [10, -4], camOpts);
    panY = interpolate(frame, [0, safeDur], [6, -4], camOpts);
  } else if (motion === "pan") {
    zoom = 1.05;
    panX = interpolate(frame, [0, safeDur], [22, -22], camOpts);
    panY = interpolate(frame, [0, safeDur], [10, -10], camOpts);
  } else if (motion === "static") {
    zoom = 1.0;
  } else if (motion === "fly_in") {
    // Fast approach that settles early (ease-out), then holds for reading.
    const settle = Math.max(2, Math.min(safeDur, 75));
    zoom = interpolate(frame, [0, settle], [1.0, 1.065], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
      easing: Easing.out(Easing.cubic),
    });
    panY = interpolate(frame, [0, settle], [12, -6], { extrapolateLeft: "clamp", extrapolateRight: "clamp", easing: Easing.out(Easing.cubic) });
  } else if (motion === "orbit") {
    zoom = 1.045;
    rotate = interpolate(frame, [0, safeDur], [-0.9, 0.9], camOpts);
    panX = interpolate(frame, [0, safeDur], [8, -8], camOpts);
  } else {
    zoom = interpolate(frame, [0, safeDur], [1.0, 1.065], camOpts);
    panX = interpolate(frame, [0, safeDur], [0, -14], camOpts);
    panY = interpolate(frame, [0, safeDur], [0, -8], camOpts);
  }

  const mapStyle: MapStyle = sceneGeo?.map_style ?? "relief";
  const activeZoom = sceneGeo?.effective_zoom ?? sceneGeo?.map_view?.zoom ?? mapData.map_center.zoom;
  const viewMatchesGlobal =
    !sceneGeo?.map_view ||
    (Math.abs(sceneGeo.map_view.lat - mapData.map_center.lat) < 1e-3 &&
      Math.abs(sceneGeo.map_view.lon - mapData.map_center.lon) < 1e-3 &&
      activeZoom === mapData.map_center.zoom);
  const backdropFile = sceneGeo?.backdrop_path || (viewMatchesGlobal ? mapData.gsi_backdrop : "");
  const smoothLandPolygons = sceneGeo?.smooth_land_polygons ?? [];

  const markers = sceneGeo?.markers ?? [];
  const showCoastline = Boolean(sceneGeo?.show_coastline_highlight);
  const routes = (sceneGeo?.routes ?? []).filter((rt) => rt.kind !== "coastline" || showCoastline);
  const regions = sceneGeo?.regions ?? [];
  const primaryMarker = markers[0];
  const pulse = 1 + 0.14 * Math.sin(frame * 0.14);

  // Build UI obstacle rectangles inside the 1920x1080 map canvas
  const obstacles: Rect[] = [
    // Top-left NumericCounter header region
    {
      x: 36,
      y: 20,
      w: compactHeader ? 1240 : 1140,
      h: compactHeader ? 114 : 196,
    },
    // Top-right watermark + region badge + GIS layer pill
    {
      x: 1410,
      y: 24,
      w: 474,
      h: highlightRegionName ? 204 : 154,
    },
  ];
  if (hasElevationLegend) {
    obstacles.push({ x: 1495, y: 226, w: 390, h: 215 });
  }
  if (hasMapBarOverlay) {
    obstacles.push({ x: 1020, y: 360, w: 865, h: 520 });
  }
  if (hasTerrainProfile) {
    obstacles.push({ x: 48, y: 495, w: 1824, h: 375 });
  }

  const labelBounds: Rect = {
    x: 96,
    y: 148,
    w: SAFE_AREA.width - 192,
    h: SAFE_AREA.height - SAFE_AREA.bottomReserved - 168,
  };
  const pinRects: Rect[] = markers.map((mk, idx) => {
    const r = idx === 0 ? 22 : 16;
    return { x: mk.x - r, y: mk.y - r, w: r * 2, h: r * 2 };
  });

  const routesForSolver = routes.map((rt) => {
    const pts = rt.points ?? [];
    if (rt.kind === "vector_arrow" && pts.length >= 2) {
      const res = curvedArrowPath(pts[0], pts[pts.length - 1], Boolean(rt.curved), { obstacles });
      return { ...rt, sampledPoints: res.samplePoints };
    }
    return rt;
  });

  let solved = solveMapLabels({
    markers,
    routes: routesForSolver,
    obstacles,
    bounds: labelBounds,
    primaryFontSize: 28,
    secondaryFontSize: 25,
    routeFontSize: 23,
  });

  const geom1 = extractRouteGeometrySegments(routesForSolver, obstacles);
  let regionLabelPlacements = resolveRegionLabelPlacements(
    regions,
    [...obstacles, ...solved.markers.map((m) => m.box), ...solved.routes.map((r) => r.box)],
    {
      ...geom1,
      pinRects,
      bounds: labelBounds,
    }
  );

  let labelAndUiObstacles: Rect[] = [
    ...obstacles,
    ...solved.markers.map((m) => m.box),
    ...solved.routes.map((r) => r.box),
    ...regionLabelPlacements.map((p) => p.box),
  ];

  // Re-route vector arrows around placed marker/route/region labels, then re-solve labels if any arrow shifts near a label
  const routesFinal = routes.map((rt) => {
    const pts = rt.points ?? [];
    if (rt.kind === "vector_arrow" && pts.length >= 2) {
      const res = curvedArrowPath(pts[0], pts[pts.length - 1], Boolean(rt.curved), {
        obstacles: labelAndUiObstacles,
      });
      return { ...rt, sampledPoints: res.samplePoints };
    }
    return rt;
  });

  const allLabelBoxes = [
    ...solved.markers.map((m) => m.box),
    ...solved.routes.map((r) => r.box),
    ...regionLabelPlacements.map((p) => p.box),
  ];
  const arrowShiftedHit = routesFinal.some((rt) => {
    if (rt.kind !== "vector_arrow") return false;
    const pts = ("sampledPoints" in rt && rt.sampledPoints ? rt.sampledPoints : rt.points) ?? [];
    for (let i = 0; i < pts.length - 1; i++) {
      for (const box of allLabelBoxes) {
        if (segIntersectsRectGeo(pts[i], pts[i + 1], box, 8)) return true;
      }
    }
    return false;
  });
  if (arrowShiftedHit) {
    solved = solveMapLabels({
      markers,
      routes: routesFinal,
      obstacles,
      bounds: labelBounds,
      primaryFontSize: 28,
      secondaryFontSize: 25,
      routeFontSize: 23,
    });
    const geom2 = extractRouteGeometrySegments(routesFinal, labelAndUiObstacles);
    regionLabelPlacements = resolveRegionLabelPlacements(
      regions,
      [...obstacles, ...solved.markers.map((m) => m.box), ...solved.routes.map((r) => r.box)],
      {
        ...geom2,
        pinRects,
        bounds: labelBounds,
      }
    );
    labelAndUiObstacles = [
      ...obstacles,
      ...solved.markers.map((m) => m.box),
      ...solved.routes.map((r) => r.box),
      ...regionLabelPlacements.map((p) => p.box),
    ];
  }

  const routeRevealProgress = interpolate(
    frame,
    [6, Math.max(24, Math.min(safeDur * 0.65, 90))],
    [0, 1],
    { extrapolateLeft: "clamp", extrapolateRight: "clamp" }
  );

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
          transform: `translate(${panX}px, ${panY}px) scale(${zoom}) rotate(${rotate}deg)`,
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

          {!backdropFile && smoothLandPolygons.length > 0
            ? smoothLandPolygons.map((ring, idx) => {
                const d = polygonToSvgPath(ring);
                if (!d) return null;
                return (
                  <path
                    key={`smooth-land-${idx}`}
                    d={d}
                    fill="#334459"
                    stroke="#647A94"
                    strokeWidth={1.2}
                    strokeLinejoin="round"
                  />
                );
              })
            : null}

          {!dimForOverlay && regions.length > 0 ? (
            <RegionHighlightOverlay regions={regions} showLabels={false} />
          ) : null}

          {!dimForOverlay && primaryMarker ? (
            <g>
              <circle
                cx={primaryMarker.x}
                cy={primaryMarker.y}
                r={54 * pulse}
                fill="rgba(234, 88, 12, 0.20)"
                stroke={TOCHI_THEME.highlightTerracotta}
                strokeWidth={3}
              />
              <circle
                cx={primaryMarker.x}
                cy={primaryMarker.y}
                r={88}
                fill="none"
                stroke="rgba(250, 204, 21, 0.45)"
                strokeWidth={2}
                strokeDasharray="8 8"
              />
            </g>
          ) : null}

          {/* Route polylines & obstacle-aware vector arrows */}
          {routes.length > 0 ? (
            <RouteAnimation
              routes={routes}
              durationFrames={safeDur}
              showLabels={false}
              obstacles={labelAndUiObstacles}
              showCoastlineHighlight={showCoastline}
            />
          ) : (
            children
          )}

          {/* Leader lines for displaced marker labels */}
          {!dimForOverlay &&
            solved.markers.map((item) => {
              if (!item.needsLeader) return null;
              return (
                <g key={`mk-leader-${item.index}`}>
                  <line
                    x1={item.target.x}
                    y1={item.target.y}
                    x2={item.anchor.x}
                    y2={item.anchor.y}
                    stroke={MAP_THEME.leaderLineCasing}
                    strokeWidth={5}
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

          {/* Unified geometric double-ring marker pins */}
          {!dimForOverlay &&
            markers.map((mk, idx) => {
              const isPrimary = idx === 0;
              return (
                <g key={`pin-${mk.name}-${idx}`}>
                  <circle
                    cx={mk.x}
                    cy={mk.y}
                    r={isPrimary ? 12 : 9.5}
                    fill={MAP_THEME.markerPinOuter}
                  />
                  <circle
                    cx={mk.x}
                    cy={mk.y}
                    r={isPrimary ? 8 : 6}
                    fill={isPrimary ? MAP_THEME.markerPinAccent : MAP_THEME.markerPinInner}
                    stroke={MAP_THEME.markerPinOuter}
                    strokeWidth={1.5}
                  />
                </g>
              );
            })}

          {/* Collision-free unified dark navy marker label cards (no clip-art emojis) */}
          {!dimForOverlay &&
            solved.markers.map((item) => {
              const mk = markers[item.index];
              const isPrimary = item.index === 0;
              const lineH = Math.round(item.fontSize * 1.28);
              return (
                <g key={`mk-label-${mk.name}-${item.index}`}>
                  <rect
                    x={item.box.x + 2}
                    y={item.box.y + 4}
                    width={item.box.w}
                    height={item.box.h}
                    rx={MAP_THEME.cardRadius}
                    fill="rgba(8, 15, 26, 0.42)"
                  />
                  <rect
                    x={item.box.x}
                    y={item.box.y}
                    width={item.box.w}
                    height={item.box.h}
                    rx={MAP_THEME.cardRadius}
                    fill={MAP_THEME.cardDarkBg}
                    stroke={isPrimary ? MAP_THEME.accentOrange : MAP_THEME.cardBorder}
                    strokeWidth={isPrimary ? 2.2 : 1.6}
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

          {/* Collision-free route label pills */}
          {!dimForOverlay &&
            routeRevealProgress > 0.35 &&
            solved.routes.map((item) => {
              const rt = routes[item.index];
              const color = ROUTE_COLORS[rt?.kind ?? "rail"] ?? TOCHI_THEME.accentYellow;
              const lineH = Math.round(item.fontSize * 1.24);
              return (
                <g key={`rt-label-${item.index}`}>
                  {item.needsLeader ? (
                    <>
                      <line
                        x1={item.target.x}
                        y1={item.target.y}
                        x2={item.anchor.x}
                        y2={item.anchor.y}
                        stroke="rgba(9, 16, 28, 0.9)"
                        strokeWidth={5.5}
                        strokeLinecap="round"
                      />
                      <line
                        x1={item.target.x}
                        y1={item.target.y}
                        x2={item.anchor.x}
                        y2={item.anchor.y}
                        stroke={color}
                        strokeWidth={2.5}
                        strokeDasharray="6 4"
                        strokeLinecap="round"
                      />
                    </>
                  ) : null}
                  <rect
                    x={item.box.x}
                    y={item.box.y}
                    width={item.box.w}
                    height={item.box.h}
                    rx={9}
                    fill="rgba(9, 16, 28, 0.92)"
                    stroke={color}
                    strokeWidth={2.5}
                  />
                  {item.lines.map((line, lIdx) => (
                    <text
                      key={lIdx}
                      x={item.box.x + 15}
                      y={item.box.y + 9 + item.fontSize + lIdx * lineH}
                      fill={color}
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

          {!dimForOverlay && regionLabelPlacements.length > 0 ? (
            <RegionLabelsLayer placements={regionLabelPlacements} />
          ) : null}
        </svg>
      </div>

      {/* Highlight region + active GIS layer badge (pinned outside camera zoom/pan so never clipped) */}
      {!dimForOverlay ? (
        <div
          style={{
            position: "absolute",
            right: 44,
            top: 112,
            display: "flex",
            flexDirection: "column",
            alignItems: "flex-end",
            gap: 8,
            fontFamily: TOCHI_THEME.displayFontFamily,
            zIndex: 22,
          }}
        >
          {highlightRegionName ? (
            <div
              style={{
                backgroundColor: TOCHI_THEME.pillDark,
                border: `2px solid ${TOCHI_THEME.highlightTerracotta}`,
                borderRadius: 10,
                padding: "9px 18px",
                color: TOCHI_THEME.textWhite,
                fontSize: 24,
                fontWeight: TOCHI_THEME.weightBlack,
                boxShadow: "0 6px 18px rgba(0, 0, 0, 0.42)",
              }}
            >
              対象区域: <span style={{ color: TOCHI_THEME.accentYellow }}>{highlightRegionName}</span>
            </div>
          ) : null}
          <div
            style={{
              backgroundColor: TOCHI_THEME.pillDark,
              border: `1.5px solid ${TOCHI_THEME.surfaceBorder}`,
              borderRadius: 999,
              padding: "6px 16px",
              fontSize: FONT_SIZES.minCaption,
              color: TOCHI_THEME.textMuted,
              fontWeight: TOCHI_THEME.weightBold,
            }}
          >
            {STYLE_LABELS[mapStyle] ?? mapStyle} / Z{activeZoom}
          </div>
        </div>
      ) : null}

      {dimForOverlay ? (
        <AbsoluteFill style={{ backgroundColor: "rgba(9, 16, 28, 0.56)" }} />
      ) : null}
    </AbsoluteFill>
  );
};
