import React from "react";
import { AbsoluteFill, Img, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { MapData, ProjectedInfoCard, ProjectedSceneGeo } from "../types";
import { FONT_SIZES, MAP_THEME, SAFE_AREA, TOCHI_THEME } from "../theme";
import { pointsToSmoothSvgPath } from "../utils/geoPath";
import {
  estimateTextWidth,
  extractRouteGeometrySegments,
  Point,
  Rect,
  rectsOverlap,
  segmentIntersectsRect,
  solveMapLabels,
} from "../utils/layout";
import {
  RegionHighlightOverlay,
  RegionLabelsLayer,
  resolveRegionLabelPlacements,
} from "./RegionHighlightOverlay";

interface HydrologicalMapProps {
  mapData: MapData;
  sceneGeo?: ProjectedSceneGeo;
  headline?: string;
  highlightRegionName?: string;
  calloutValue?: string;
  calloutLabel?: string;
  assetBase: string;
  durationFrames: number;
}

interface PlacedInfoCard {
  card: ProjectedInfoCard;
  box: Rect;
  anchorX?: number;
  anchorY?: number;
}

function accentHex(color: ProjectedInfoCard["accent_color"]): string {
  if (color === "cyan") return MAP_THEME.accentCyanBar;
  if (color === "red") return TOCHI_THEME.highlightRed;
  if (color === "yellow") return MAP_THEME.accentGoldText;
  return MAP_THEME.accentOrange;
}

function placeInfoCards(
  cards: ProjectedInfoCard[],
  obstacles: Rect[],
  routeSegments: Array<[Point, Point]>
): PlacedInfoCard[] {
  const placed: Rect[] = [...obstacles];
  const results: PlacedInfoCard[] = [];
  const bounds: Rect = {
    x: 48,
    y: 148,
    w: 1824,
    h: SAFE_AREA.height - SAFE_AREA.bottomReserved - 154,
  };

  cards.forEach((card, idx) => {
    const titleW = estimateTextWidth(card.title, 26);
    const statW = card.stat_value ? estimateTextWidth(card.stat_value, 42) : 0;
    const subW = card.subtext ? estimateTextWidth(card.subtext, 23) : 0;
    const boxW = Math.min(480, Math.max(250, Math.max(titleW, statW, subW) + 58));
    const boxH = 42 + 34 + (card.stat_value ? 56 : 0) + (card.subtext ? 36 : 0);

    const anchorX = card.x ?? (idx % 2 === 0 ? 380 : 1220);
    const anchorY = card.y ?? (280 + idx * 165);

    const candidates: Array<[number, number]> = [
      [anchorX - boxW - 36, anchorY - boxH / 2],
      [anchorX + 36, anchorY - boxH / 2],
      [anchorX - boxW / 2, anchorY - boxH - 36],
      [anchorX - boxW / 2, anchorY + 36],
      [anchorX - boxW - 160, anchorY - boxH / 2],
      [anchorX + 160, anchorY - boxH / 2],
      [bounds.x + 24, 210 + idx * (boxH + 28)],
      [bounds.x + bounds.w - boxW - 24, 210 + idx * (boxH + 28)],
    ];

    let bestBox: Rect = {
      x: Math.max(bounds.x, Math.min(bounds.x + bounds.w - boxW, candidates[0][0])),
      y: Math.max(bounds.y, Math.min(bounds.y + bounds.h - boxH, candidates[0][1])),
      w: boxW,
      h: boxH,
    };
    let bestScore = Number.POSITIVE_INFINITY;

    for (const [cx, cy] of candidates) {
      const clampedX = Math.max(bounds.x, Math.min(bounds.x + bounds.w - boxW, cx));
      const clampedY = Math.max(bounds.y, Math.min(bounds.y + bounds.h - boxH, cy));
      const cand: Rect = { x: clampedX, y: clampedY, w: boxW, h: boxH };
      let score = Math.hypot(clampedX + boxW / 2 - anchorX, clampedY + boxH / 2 - anchorY);
      for (const prev of placed) {
        if (rectsOverlap(cand, prev, 24)) score += 24000;
      }
      for (const [rp1, rp2] of routeSegments) {
        if (segmentIntersectsRect(rp1, rp2, cand, 10)) {
          score += 6000;
          break;
        }
      }
      if (score < bestScore) {
        bestScore = score;
        bestBox = cand;
      }
    }

    placed.push(bestBox);
    results.push({
      card,
      box: bestBox,
      anchorX: card.x,
      anchorY: card.y,
    });
  });

  return results;
}

export const HydrologicalMap: React.FC<HydrologicalMapProps> = ({
  mapData,
  sceneGeo,
  headline = "",
  highlightRegionName = "",
  calloutValue = "",
  calloutLabel = "",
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
  const routes = sceneGeo?.routes ?? [];
  const tributaries = sceneGeo?.tributaries ?? [];
  const regions = sceneGeo?.regions ?? [];
  const markers = sceneGeo?.markers ?? [];
  const eyebrow = sceneGeo?.eyebrow || (highlightRegionName ? highlightRegionName.toUpperCase() : "HYDROLOGICAL MAP");

  let infoCards = sceneGeo?.info_cards ?? [];
  if (infoCards.length === 0 && (calloutValue || calloutLabel)) {
    infoCards = [
      {
        title: highlightRegionName || headline || "主要データ",
        stat_value: calloutValue,
        subtext: calloutLabel,
        accent_color: "orange",
      },
    ];
  }

  const zoom = interpolate(frame, [0, safeDur], [1.0, 1.032], { extrapolateRight: "clamp" });
  const riverProgress = interpolate(frame, [6, Math.max(26, Math.min(safeDur * 0.62, 82))], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const cardEntrance = spring({ frame: Math.max(0, frame - 8), fps, config: { damping: 18, stiffness: 110 } });

  const routeSegments: Array<[Point, Point]> = [];
  for (const rt of routes) {
    const pts = rt.points ?? [];
    for (let i = 0; i < pts.length - 1; i++) {
      routeSegments.push([
        { x: pts[i].x, y: pts[i].y },
        { x: pts[i + 1].x, y: pts[i + 1].y },
      ]);
    }
  }

  const baseObstacles: Rect[] = [{ x: 36, y: 24, w: 680, h: 120 }];
  const placedInfoCards = placeInfoCards(infoCards, baseObstacles, routeSegments);
  const allObstacles: Rect[] = [
    ...baseObstacles,
    ...placedInfoCards.map((c) => c.box),
  ];

  const labelBounds: Rect = {
    x: 56,
    y: 120,
    w: SAFE_AREA.width - 112,
    h: SAFE_AREA.height - SAFE_AREA.bottomReserved - 120,
  };
  const pinRects: Rect[] = markers.map((mk, idx) => {
    const r = idx === 0 ? 18 : 14;
    return { x: mk.x - r, y: mk.y - r, w: r * 2, h: r * 2 };
  });

  const solvedMarkers = solveMapLabels({
    markers,
    routes,
    obstacles: allObstacles,
    bounds: labelBounds,
    primaryFontSize: 25,
    secondaryFontSize: 24,
  });

  const hydroRouteGeom = extractRouteGeometrySegments(routes, allObstacles);
  const regionLabelPlacements = resolveRegionLabelPlacements(
    regions,
    [...allObstacles, ...solvedMarkers.markers.map((m) => m.box)],
    {
      ...hydroRouteGeom,
      pinRects,
      bounds: labelBounds,
    }
  );

  return (
    <AbsoluteFill style={{ backgroundColor: "#6C9EC7", overflow: "hidden" }}>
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
              filter: "contrast(1.06) brightness(0.98)",
            }}
          />
        ) : null}

        <svg width={1920} height={1080} viewBox="0 0 1920 1080" style={{ position: "absolute", inset: 0 }}>
          {regions.length > 0 ? <RegionHighlightOverlay regions={regions} showLabels={false} /> : null}

          {/* Secondary white tributary network */}
          {tributaries.map((pts, tIdx) => {
            if (pts.length < 2) return null;
            const d = pointsToSmoothSvgPath(pts.map(([x, y]) => ({ x, y })));
            return (
              <path
                key={`trib-${tIdx}`}
                d={d}
                fill="none"
                stroke={MAP_THEME.tributaryWhite}
                strokeWidth={2.5}
                strokeLinecap="round"
                strokeLinejoin="round"
                opacity={0.78}
              />
            );
          })}

          {/* Diversion / artificial channel orange-gold highlight bands (rendered underneath water core) */}
          {routes
            .filter((rt) => rt.kind === "diversion" || rt.highlight_band)
            .map((rt, idx) => {
              const allPolys = [rt.points ?? [], ...(rt.sub_paths ?? [])].filter((p) => p.length >= 2);
              const s = rt.stroke_scale ?? 1.0;
              return (
                <g key={`div-band-${rt.label}-${idx}`}>
                  {allPolys.map((poly, pIdx) => {
                    const d = pointsToSmoothSvgPath(poly);
                    return (
                      <g key={pIdx}>
                        <path
                          d={d}
                          fill="none"
                          stroke={MAP_THEME.diversionStroke}
                          strokeWidth={34 * s}
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          opacity={0.85}
                          pathLength={1}
                          strokeDasharray="1"
                          strokeDashoffset={1 - riverProgress}
                        />
                        <path
                          d={d}
                          fill="none"
                          stroke={MAP_THEME.diversionFill}
                          strokeWidth={27 * s}
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          opacity={0.94}
                          pathLength={1}
                          strokeDasharray="1"
                          strokeDashoffset={1 - riverProgress}
                        />
                      </g>
                    );
                  })}
                </g>
              );
            })}

          {/* Main river channels: dark blue outer contour + bright sky-blue core + subtle flow shimmer */}
          {routes
            .filter((rt) => rt.kind !== "tributary")
            .map((rt, idx) => {
              const allPolys = [rt.points ?? [], ...(rt.sub_paths ?? [])].filter((p) => p.length >= 2);
              const s = rt.stroke_scale ?? 1.0;
              return (
                <g key={`hydro-rt-${rt.label}-${idx}`}>
                  {allPolys.map((poly, pIdx) => {
                    const d = pointsToSmoothSvgPath(poly);
                    return (
                      <g key={pIdx}>
                        <path
                          d={d}
                          fill="none"
                          stroke={MAP_THEME.riverOuterBlue}
                          strokeWidth={15.5 * s}
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          pathLength={1}
                          strokeDasharray="1"
                          strokeDashoffset={1 - riverProgress}
                        />
                        <path
                          d={d}
                          fill="none"
                          stroke={MAP_THEME.riverCoreBlue}
                          strokeWidth={9.5 * s}
                          strokeLinecap="round"
                          strokeLinejoin="round"
                          pathLength={1}
                          strokeDasharray="1"
                          strokeDashoffset={1 - riverProgress}
                        />
                        {riverProgress > 0.72 ? (
                          <path
                            d={d}
                            fill="none"
                            stroke={MAP_THEME.riverFlowShimmer}
                            strokeWidth={3.2 * s}
                            strokeLinecap="round"
                            strokeDasharray="14 30"
                            strokeDashoffset={-frame * 1.35}
                            opacity={0.55}
                          />
                        ) : null}
                      </g>
                    );
                  })}
                </g>
              );
            })}

          {/* Marker pins & clean place name labels */}
          {solvedMarkers.markers.map((item) => {
            if (!item.needsLeader) return null;
            return (
              <line
                key={`hy-ld-${item.index}`}
                x1={item.target.x}
                y1={item.target.y}
                x2={item.anchor.x}
                y2={item.anchor.y}
                stroke={MAP_THEME.leaderLineStroke}
                strokeWidth={2}
                strokeLinecap="round"
              />
            );
          })}

          {markers.map((mk, idx) => (
            <circle
              key={`hy-pin-${mk.name}-${idx}`}
              cx={mk.x}
              cy={mk.y}
              r={7}
              fill="#FFFFFF"
              stroke={MAP_THEME.markerPinOuter}
              strokeWidth={3}
            />
          ))}

          {solvedMarkers.markers.map((item) => {
            const mk = markers[item.index];
            const lineH = Math.round(item.fontSize * 1.28);
            return (
              <g key={`hy-lbl-${mk.name}-${item.index}`}>
                <rect
                  x={item.box.x + 2}
                  y={item.box.y + 4}
                  width={item.box.w}
                  height={item.box.h}
                  rx={MAP_THEME.cardRadius}
                  fill="rgba(10, 18, 30, 0.36)"
                />
                <rect
                  x={item.box.x}
                  y={item.box.y}
                  width={item.box.w}
                  height={item.box.h}
                  rx={MAP_THEME.cardRadius}
                  fill={MAP_THEME.cardDarkBg}
                  stroke={MAP_THEME.cardBorder}
                  strokeWidth={1.4}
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

          <RegionLabelsLayer placements={regionLabelPlacements} />
        </svg>
      </div>

      {/* Top-left dark navy title card with gold English eyebrow */}
      <div
        style={{
          position: "absolute",
          left: 48,
          top: 32,
          backgroundColor: MAP_THEME.cardTitleBg,
          border: `1px solid ${MAP_THEME.cardBorder}`,
          borderRadius: MAP_THEME.cardRadius,
          padding: "12px 26px",
          boxShadow: MAP_THEME.cardShadow,
          zIndex: 22,
        }}
      >
        <div
          style={{
            fontFamily: TOCHI_THEME.fontFamily,
            fontSize: FONT_SIZES.minCaption,
            fontWeight: TOCHI_THEME.weightBold,
            color: MAP_THEME.eyebrowGold,
            letterSpacing: "0.12em",
            marginBottom: 2,
          }}
        >
          {eyebrow}
        </div>
        <div
          style={{
            fontFamily: TOCHI_THEME.displayFontFamily,
            fontSize: 34,
            fontWeight: TOCHI_THEME.weightBlack,
            color: "#FFFFFF",
            lineHeight: 1.24,
          }}
        >
          {headline || highlightRegionName || "水系・地形図"}
        </div>
      </div>

      {/* Key hydrological info cards with left vertical accent bar */}
      {placedInfoCards.map(({ card, box }, idx) => {
        const barColor = accentHex(card.accent_color);
        return (
          <div
            key={`info-card-${idx}`}
            style={{
              position: "absolute",
              left: box.x,
              top: box.y,
              minWidth: box.w,
              backgroundColor: MAP_THEME.cardDarkBg,
              border: `1px solid ${MAP_THEME.cardBorder}`,
              borderLeft: `7px solid ${barColor}`,
              borderRadius: MAP_THEME.cardRadius,
              padding: "12px 22px",
              boxShadow: MAP_THEME.cardShadow,
              opacity: cardEntrance,
              transform: `translateY(${interpolate(cardEntrance, [0, 1], [10, 0])}px)`,
              zIndex: 21,
            }}
          >
            <div
              style={{
                fontFamily: TOCHI_THEME.displayFontFamily,
                fontSize: 25,
                fontWeight: TOCHI_THEME.weightBlack,
                color: "#FFFFFF",
                lineHeight: 1.25,
              }}
            >
              {card.title}
            </div>
            {card.stat_value ? (
              <div
                style={{
                  fontFamily: TOCHI_THEME.displayFontFamily,
                  fontSize: 42,
                  fontWeight: TOCHI_THEME.weightBlack,
                  color: "#FFFFFF",
                  lineHeight: 1.15,
                  marginTop: 4,
                }}
              >
                {card.stat_value}
              </div>
            ) : null}
            {card.subtext ? (
              <div
                style={{
                  fontFamily: TOCHI_THEME.displayFontFamily,
                  fontSize: 23,
                  fontWeight: TOCHI_THEME.weightBold,
                  color: card.accent_color === "cyan" ? MAP_THEME.accentCyanBar : MAP_THEME.accentGoldText,
                  lineHeight: 1.28,
                  marginTop: 4,
                }}
              >
                {card.subtext}
              </div>
            ) : null}
          </div>
        );
      })}
    </AbsoluteFill>
  );
};
