import React from "react";
import { AbsoluteFill, Img, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import {
  MapData,
  NightLightComparisonStat,
  ProjectedNightLightFeaturedCity,
  ProjectedSceneGeo,
} from "../types";
import { FONT_SIZES, MAP_THEME, SAFE_AREA, TOCHI_THEME } from "../theme";
import { polygonToSvgPath } from "../utils/geoPath";
import {
  Point,
  Rect,
  estimateTextWidth,
  rectsOverlap,
  segmentIntersectsRect,
  segmentsIntersect,
  solveMapLabels,
} from "../utils/layout";

interface NightLightMapProps {
  mapData: MapData;
  sceneGeo?: ProjectedSceneGeo;
  headline?: string;
  highlightRegionName?: string;
  assetBase: string;
  durationFrames: number;
}

const DEFAULT_DISCLAIMER = "※ 夜景の光は国勢調査等の人口・統計データに基づくイメージ表現です";

const STAT_ACCENT_COLORS: Record<string, { bar: string; value: string; border: string }> = {
  amber: {
    bar: "#F59E0B",
    value: "#FDE68A",
    border: "rgba(251, 191, 36, 0.42)",
  },
  gold: {
    bar: "#FBBF24",
    value: "#FEF08A",
    border: "rgba(253, 224, 71, 0.45)",
  },
  cyan: {
    bar: "#38BDF8",
    value: "#BAE6FD",
    border: "rgba(56, 189, 248, 0.42)",
  },
  coral: {
    bar: "#F87171",
    value: "#FECACA",
    border: "rgba(248, 113, 113, 0.42)",
  },
};

interface PlacedNightCityCallout {
  city: ProjectedNightLightFeaturedCity;
  box: Rect;
  anchor: Point;
}

function solveNightCityCallouts(
  cities: ProjectedNightLightFeaturedCity[],
  obstacles: Rect[],
  bounds: Rect
): PlacedNightCityCallout[] {
  const placed: Rect[] = [];
  const leaderSegments: Array<[Point, Point]> = [];
  const pinRects: Rect[] = cities.map((c) => ({ x: c.x - 16, y: c.y - 16, w: 32, h: 32 }));
  const results: PlacedNightCityCallout[] = [];

  for (let idx = 0; idx < cities.length; idx++) {
    const city = cities[idx];
    const titleW = estimateTextWidth(city.name, 25);
    const popW = city.population_label ? estimateTextWidth(city.population_label, 27) : 0;
    const noteW = city.note ? estimateTextWidth(city.note, 20) : 0;
    const boxW = Math.min(350, Math.max(176, Math.max(titleW, popW, noteW) + 48));
    const boxH = 18 + 32 + (city.population_label ? 34 : 0) + (city.note ? 26 : 0);

    const sidePref = city.side ?? "auto";
    const candidates: Array<{ x: number; y: number; sideBias: number }> = [];
    const distRings = [58, 86, 118, 156, 200, 250];

    for (const dist of distRings) {
      for (let step = 0; step < 16; step++) {
        const angle = (step / 16) * Math.PI * 2;
        const dx = Math.cos(angle);
        const dy = Math.sin(angle);
        let sideBias = 0;
        if (sidePref === "left" && dx > 0.15) sideBias += 650;
        if (sidePref === "right" && dx < -0.15) sideBias += 650;

        const bx = city.x + dx * dist - (dx < -0.25 ? boxW : dx > 0.25 ? 0 : boxW / 2);
        const by = city.y + dy * dist - (dy < -0.25 ? boxH : dy > 0.25 ? 0 : boxH / 2);
        candidates.push({ x: bx, y: by, sideBias });
      }
    }

    let bestScore = Number.POSITIVE_INFINITY;
    let bestBox: Rect = {
      x: Math.max(bounds.x, Math.min(bounds.x + bounds.w - boxW, city.x + 84)),
      y: Math.max(bounds.y, Math.min(bounds.y + bounds.h - boxH, city.y - boxH / 2)),
      w: boxW,
      h: boxH,
    };

    for (const cand of candidates) {
      const cx = Math.max(bounds.x, Math.min(bounds.x + bounds.w - boxW, cand.x));
      const cy = Math.max(bounds.y, Math.min(bounds.y + bounds.h - boxH, cand.y));
      const box: Rect = { x: cx, y: cy, w: boxW, h: boxH };
      const anchor: Point = {
        x: Math.max(box.x, Math.min(box.x + box.w, city.x)),
        y: Math.max(box.y, Math.min(box.y + box.h, city.y)),
      };
      const dist = Math.hypot(anchor.x - city.x, anchor.y - city.y);
      let score = dist * 1.6 + Math.max(0, dist - 140) * 5.0 + cand.sideBias;
      if (dist < 36) score += 2200;

      for (const prev of placed) {
        if (rectsOverlap(box, prev, 14)) score += 12000;
      }
      for (const obs of obstacles) {
        if (rectsOverlap(box, obs, 12)) score += 10000;
      }
      for (let pIdx = 0; pIdx < pinRects.length; pIdx++) {
        if (rectsOverlap(box, pinRects[pIdx], 10)) {
          score += pIdx === idx ? 8500 : 7500;
        }
        if (pIdx !== idx && segmentIntersectsRect({ x: city.x, y: city.y }, anchor, pinRects[pIdx], 10)) {
          score += 9000;
        }
      }
      for (const prev of placed) {
        if (segmentIntersectsRect({ x: city.x, y: city.y }, anchor, prev, 6)) score += 4500;
      }
      for (const obs of obstacles) {
        if (segmentIntersectsRect({ x: city.x, y: city.y }, anchor, obs, 6)) score += 3500;
      }
      for (const [lp1, lp2] of leaderSegments) {
        if (segmentsIntersect({ x: city.x, y: city.y }, anchor, lp1, lp2)) score += 3000;
      }

      if (score < bestScore) {
        bestScore = score;
        bestBox = box;
      }
    }

    const finalAnchor: Point = {
      x: Math.max(bestBox.x, Math.min(bestBox.x + bestBox.w, city.x)),
      y: Math.max(bestBox.y, Math.min(bestBox.y + bestBox.h, city.y)),
    };
    placed.push(bestBox);
    leaderSegments.push([{ x: city.x, y: city.y }, finalAnchor]);
    results.push({ city, box: bestBox, anchor: finalAnchor });
  }

  return results;
}

const ComparisonStatCard: React.FC<{
  stat: NightLightComparisonStat;
  reveal: number;
}> = ({ stat, reveal }) => {
  const palette = STAT_ACCENT_COLORS[stat.accent_color ?? "amber"] ?? STAT_ACCENT_COLORS.amber;
  return (
    <div
      style={{
        display: "flex",
        alignItems: "stretch",
        backgroundColor: MAP_THEME.nightCardBg,
        border: `1.8px solid ${stat.highlight ? palette.bar : palette.border}`,
        borderRadius: MAP_THEME.cardRadius,
        overflow: "hidden",
        boxShadow: "0 12px 28px rgba(0, 0, 0, 0.56)",
        minWidth: 276,
        maxWidth: 420,
        opacity: reveal,
        transform: `translateY(${(1 - reveal) * 14}px) scale(${0.96 + 0.04 * reveal})`,
      }}
    >
      <div style={{ width: MAP_THEME.accentBarWidth + 1, backgroundColor: palette.bar, flexShrink: 0 }} />
      <div style={{ padding: "12px 20px 13px 18px" }}>
        <div
          style={{
            fontFamily: TOCHI_THEME.displayFontFamily,
            fontSize: 22,
            fontWeight: TOCHI_THEME.weightBlack,
            color: TOCHI_THEME.textWhite,
            lineHeight: 1.25,
          }}
        >
          {stat.label}
        </div>
        <div
          style={{
            fontFamily: TOCHI_THEME.displayFontFamily,
            fontSize: 44,
            fontWeight: TOCHI_THEME.weightBlack,
            color: palette.value,
            lineHeight: 1.12,
            marginTop: 2,
          }}
        >
          {stat.value}
        </div>
        {stat.subtext ? (
          <div
            style={{
              fontFamily: TOCHI_THEME.fontFamily,
              fontSize: FONT_SIZES.minCaption,
              fontWeight: TOCHI_THEME.weightBold,
              color: TOCHI_THEME.textMuted,
              marginTop: 4,
              lineHeight: 1.28,
            }}
          >
            {stat.subtext}
          </div>
        ) : null}
      </div>
    </div>
  );
};

export const NightLightMap: React.FC<NightLightMapProps> = ({
  mapData,
  sceneGeo,
  headline = "",
  highlightRegionName = "",
  assetBase,
  durationFrames,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const safeDur = Math.max(1, durationFrames);
  const nightData = sceneGeo?.night_lights;

  const mv = sceneGeo?.map_view;
  const effZoom = sceneGeo?.effective_zoom ?? mv?.zoom ?? mapData.map_center.zoom;
  const viewMatchesGlobal =
    !mv ||
    (Math.abs(mv.lat - mapData.map_center.lat) < 1e-3 &&
      Math.abs(mv.lon - mapData.map_center.lon) < 1e-3 &&
      effZoom === mapData.map_center.zoom);
  const textureFile =
    nightData?.texture_path || sceneGeo?.backdrop_path || (viewMatchesGlobal ? mapData.gsi_backdrop : "");
  const prefectureOutlines = nightData?.prefecture_outlines ?? [];
  const cityLights = nightData?.city_lights ?? [];
  const featuredCities = nightData?.featured_cities ?? [];
  const stats = nightData?.comparison_stats ?? [];

  const eyebrow = nightData?.eyebrow || sceneGeo?.eyebrow || "NIGHT LIGHTS & URBAN DISTRIBUTION";
  const regionLabel = nightData?.highlight_region_label || highlightRegionName || "";
  const definitionNote = nightData?.definition_note || "";
  const disclaimerText = nightData?.imagery_disclaimer || DEFAULT_DISCLAIMER;

  const motion = sceneGeo?.map_view?.camera_motion ?? "zoom_in";
  let zoom = 1.015;
  let panX = 0;
  let panY = 0;
  if (motion === "zoom_out") {
    zoom = interpolate(frame, [0, safeDur], [1.045, 1.0], { extrapolateRight: "clamp" });
  } else if (motion === "pan") {
    zoom = 1.03;
    panX = interpolate(frame, [0, safeDur], [12, -12], { extrapolateRight: "clamp" });
    panY = interpolate(frame, [0, safeDur], [5, -5], { extrapolateRight: "clamp" });
  } else if (motion === "static") {
    zoom = 1.0;
  } else {
    zoom = interpolate(frame, [0, safeDur], [1.0, 1.032], { extrapolateRight: "clamp" });
    panY = interpolate(frame, [0, safeDur], [4, -6], { extrapolateRight: "clamp" });
  }

  const baseOpacity = interpolate(frame, [0, 14], [0, 1], { extrapolateRight: "clamp" });
  const regionReveal = interpolate(frame, [10, 32], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const leftStats = stats.filter((s) => s.side === "left");
  const rightStats = stats.filter((s) => s.side !== "left");

  // Obstacles in 1920x1080 space so featured city cards never overlap title, stats, definition, or disclaimer
  const obstacles: Rect[] = [];
  if (headline || regionLabel) {
    obstacles.push({
      x: 36,
      y: 24,
      w: 720,
      h: definitionNote ? 214 : 138,
    });
  } else if (definitionNote) {
    obstacles.push({ x: 36, y: 24, w: 690, h: 92 });
  }
  if (leftStats.length > 0) {
    obstacles.push({
      x: 36,
      y: definitionNote ? 248 : 172,
      w: 440,
      h: Math.min(480, leftStats.length * 142 + 24),
    });
  }
  if (rightStats.length > 0) {
    obstacles.push({
      x: 1410,
      y: 96,
      w: 474,
      h: Math.min(540, rightStats.length * 144 + 44),
    });
  } else {
    obstacles.push({ x: 1800, y: 20, w: 96, h: 80 });
  }

  const labelBounds: Rect = {
    x: 68,
    y: 44,
    w: SAFE_AREA.width - 136,
    h: 782, // y: 44..826 keeps clear of bottom disclaimer (y ~ 836) and 2-line subtitle
  };

  const placedFeatured = solveNightCityCallouts(featuredCities, obstacles, labelBounds);
  const fallbackMarkers = featuredCities.length === 0 ? sceneGeo?.markers ?? [] : [];
  const solvedFallback =
    fallbackMarkers.length > 0
      ? solveMapLabels({
          markers: fallbackMarkers,
          routes: [],
          obstacles,
          bounds: labelBounds,
          primaryFontSize: 26,
          secondaryFontSize: 23,
        })
      : { markers: [], routes: [] };

  return (
    <AbsoluteFill style={{ backgroundColor: MAP_THEME.nightBgDeep, overflow: "hidden" }}>
      {/* Scaled map texture + strictly zoom-aligned geographic vector & city beacon layer */}
      <div
        style={{
          width: 1920,
          height: 1080,
          transform: `translate(${panX}px, ${panY}px) scale(${zoom})`,
          transformOrigin: "center center",
          position: "relative",
          opacity: baseOpacity,
        }}
      >
        {textureFile ? (
          <Img
            src={staticFile(`${assetBase}/${textureFile}`)}
            style={{
              position: "absolute",
              inset: 0,
              width: "100%",
              height: "100%",
              objectFit: "cover",
            }}
          />
        ) : null}

        <svg width={1920} height={1080} viewBox="0 0 1920 1080" style={{ position: "absolute", inset: 0 }}>
          <defs>
            <filter id="nightRegionGlow" x="-30%" y="-30%" width="160%" height="160%">
              <feGaussianBlur stdDeviation="5" result="blur" />
            </filter>
            <filter id="nightBeaconGlow" x="-40%" y="-40%" width="180%" height="180%">
              <feGaussianBlur stdDeviation="3.5" result="blur" />
            </filter>
          </defs>

          {/* Subtle warm-gold boundaries across all prefectures */}
          {prefectureOutlines
            .filter((p) => !p.is_highlighted)
            .map((pref) => (
              <g key={`nl-pref-${pref.name}`}>
                {pref.polygons.map((ring, rIdx) => {
                  const d = polygonToSvgPath(ring);
                  if (!d) return null;
                  return (
                    <path
                      key={rIdx}
                      d={d}
                      fill="none"
                      stroke={MAP_THEME.nightBorderSubtle}
                      strokeWidth={1.3}
                      strokeLinejoin="round"
                    />
                  );
                })}
              </g>
            ))}

          {/* Highlighted target prefectures/region boundary with staged amber-gold glow */}
          <g style={{ opacity: regionReveal }}>
            {prefectureOutlines
              .filter((p) => p.is_highlighted)
              .map((pref) => (
                <g key={`nl-hl-pref-${pref.name}`}>
                  {pref.polygons.map((ring, rIdx) => {
                    const d = polygonToSvgPath(ring);
                    if (!d) return null;
                    return (
                      <g key={rIdx}>
                        <path
                          d={d}
                          fill={MAP_THEME.nightHighlightFill}
                          stroke={MAP_THEME.nightHighlightOuter}
                          strokeWidth={8}
                          strokeLinejoin="round"
                          opacity={0.46}
                          filter="url(#nightRegionGlow)"
                        />
                        <path
                          d={d}
                          fill="none"
                          stroke={MAP_THEME.nightHighlightCore}
                          strokeWidth={2.2}
                          strokeLinejoin="round"
                          opacity={0.92}
                        />
                      </g>
                    );
                  })}
                </g>
              ))}
          </g>

          {/* Subtle animated breathing urban core sparks synced to census cities */}
          {cityLights.map((c, idx) => {
            const twinkle = 0.62 + 0.38 * Math.sin(frame * 0.085 + idx * 0.9);
            const rCore = Math.max(1.2, 1.3 + c.intensity * 2.4);
            return (
              <circle
                key={`nl-dot-${c.name}-${idx}`}
                cx={c.x}
                cy={c.y}
                r={rCore}
                fill={c.is_highlighted ? "#FEF08A" : "#FFFBEB"}
                opacity={(0.32 + 0.56 * c.intensity) * twinkle}
              />
            );
          })}

          {/* Staged featured city beacons + leader lines + collision-free callout cards */}
          {placedFeatured.map((item, idx) => {
            const { city, box, anchor } = item;
            const startF = 18 + (city.reveal_order ?? idx) * 12;
            const rev = spring({
              frame: Math.max(0, frame - startF),
              fps,
              config: { damping: 16, stiffness: 130 },
            });
            if (rev <= 0.01) return null;
            const pulse = 1 + 0.16 * Math.sin(frame * 0.14 + idx);
            const accent = city.highlight ? "#F59E0B" : "#38BDF8";
            const accentText = city.highlight ? "#FDE68A" : "#BAE6FD";
            const textX = box.x + 18;
            let cursorY = box.y + 30;

            return (
              <g key={`nl-fc-${city.name}-${idx}`} style={{ opacity: rev }}>
                {/* Pulsing light beacon on map */}
                <circle
                  cx={city.x}
                  cy={city.y}
                  r={19 * pulse}
                  fill={city.highlight ? "rgba(245, 158, 11, 0.24)" : "rgba(56, 189, 248, 0.22)"}
                  filter="url(#nightBeaconGlow)"
                />
                <circle
                  cx={city.x}
                  cy={city.y}
                  r={10.5}
                  fill="none"
                  stroke={accentText}
                  strokeWidth={2}
                />
                <circle cx={city.x} cy={city.y} r={5.2} fill="#FFFBEB" stroke="#0B1220" strokeWidth={1.5} />

                {/* Crisp dark-cased leader line */}
                <line
                  x1={city.x}
                  y1={city.y}
                  x2={anchor.x}
                  y2={anchor.y}
                  stroke="rgba(4, 7, 14, 0.86)"
                  strokeWidth={4.8}
                  strokeLinecap="round"
                />
                <line
                  x1={city.x}
                  y1={city.y}
                  x2={anchor.x}
                  y2={anchor.y}
                  stroke={accentText}
                  strokeWidth={2}
                  strokeLinecap="round"
                />

                {/* Shadow & dark translucent card */}
                <rect
                  x={box.x + 2}
                  y={box.y + 5}
                  width={box.w}
                  height={box.h}
                  rx={MAP_THEME.cardRadius}
                  fill="rgba(0, 0, 0, 0.56)"
                />
                <rect
                  x={box.x}
                  y={box.y}
                  width={box.w}
                  height={box.h}
                  rx={MAP_THEME.cardRadius}
                  fill={MAP_THEME.nightCardBg}
                  stroke={city.highlight ? MAP_THEME.nightCardBorder : MAP_THEME.cardBorder}
                  strokeWidth={1.8}
                />
                <rect
                  x={box.x}
                  y={box.y}
                  width={6}
                  height={box.h}
                  rx={2}
                  fill={accent}
                />

                <text
                  x={textX}
                  y={cursorY}
                  fill="#FFFFFF"
                  fontSize={24}
                  fontWeight={TOCHI_THEME.weightBlack}
                  fontFamily={TOCHI_THEME.displayFontFamily}
                >
                  {city.name}
                </text>
                {city.population_label ? (
                  <text
                    x={textX}
                    y={(cursorY += 32)}
                    fill={accentText}
                    fontSize={27}
                    fontWeight={TOCHI_THEME.weightBlack}
                    fontFamily={TOCHI_THEME.displayFontFamily}
                  >
                    {city.population_label}
                  </text>
                ) : null}
                {city.note ? (
                  <text
                    x={textX}
                    y={cursorY + 26}
                    fill={TOCHI_THEME.textMuted}
                    fontSize={FONT_SIZES.minCaption}
                    fontWeight={TOCHI_THEME.weightBold}
                    fontFamily={TOCHI_THEME.fontFamily}
                  >
                    {city.note}
                  </text>
                ) : null}
              </g>
            );
          })}

          {/* Fallback basic markers when no featured_cities are supplied */}
          {solvedFallback.markers.map((item) => {
            const mk = fallbackMarkers[item.index];
            const lineH = Math.round(item.fontSize * 1.28);
            return (
              <g key={`nl-mk-${mk.name}-${item.index}`}>
                {item.needsLeader ? (
                  <line
                    x1={item.target.x}
                    y1={item.target.y}
                    x2={item.anchor.x}
                    y2={item.anchor.y}
                    stroke="#FDE68A"
                    strokeWidth={2}
                    strokeLinecap="round"
                  />
                ) : null}
                <circle cx={mk.x} cy={mk.y} r={7} fill="#FFFBEB" stroke="#0B1220" strokeWidth={2} />
                <rect
                  x={item.box.x}
                  y={item.box.y}
                  width={item.box.w}
                  height={item.box.h}
                  rx={MAP_THEME.cardRadius}
                  fill={MAP_THEME.nightCardBg}
                  stroke={MAP_THEME.nightCardBorder}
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

      {/* Top-left Documentary Title + Target Region + Definition Note */}
      {(headline || regionLabel || definitionNote) ? (
        <div
          style={{
            position: "absolute",
            left: 48,
            top: 34,
            display: "flex",
            flexDirection: "column",
            alignItems: "flex-start",
            gap: 10,
            maxWidth: 700,
            zIndex: 22,
          }}
        >
          {(headline || regionLabel) ? (
            <div
              style={{
                backgroundColor: MAP_THEME.nightCardBg,
                border: `1.5px solid ${MAP_THEME.nightCardBorder}`,
                borderRadius: MAP_THEME.cardRadius,
                padding: "12px 24px",
                boxShadow: "0 12px 28px rgba(0, 0, 0, 0.56)",
              }}
            >
              <div style={{ display: "flex", alignItems: "center", gap: 12, marginBottom: 3 }}>
                <div
                  style={{
                    fontFamily: TOCHI_THEME.fontFamily,
                    fontSize: FONT_SIZES.minCaption,
                    fontWeight: TOCHI_THEME.weightBold,
                    color: MAP_THEME.eyebrowGold,
                    letterSpacing: "0.09em",
                  }}
                >
                  {eyebrow}
                </div>
                {regionLabel ? (
                  <div
                    style={{
                      backgroundColor: "rgba(245, 158, 11, 0.20)",
                      border: `1.5px solid ${MAP_THEME.accentOrange}`,
                      borderRadius: 999,
                      padding: "2px 12px",
                      fontFamily: TOCHI_THEME.displayFontFamily,
                      fontSize: FONT_SIZES.minCaption,
                      fontWeight: TOCHI_THEME.weightBlack,
                      color: "#FDE68A",
                    }}
                  >
                    {regionLabel}
                  </div>
                ) : null}
              </div>
              {headline ? (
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
              ) : null}
            </div>
          ) : null}

          {definitionNote ? (
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: 12,
                backgroundColor: MAP_THEME.nightCardBg,
                border: `1.5px solid ${MAP_THEME.cardBorder}`,
                borderLeft: `6px solid ${MAP_THEME.accentGoldText}`,
                borderRadius: MAP_THEME.cardRadius,
                padding: "9px 18px",
                boxShadow: "0 10px 24px rgba(0, 0, 0, 0.48)",
              }}
            >
              <span
                style={{
                  backgroundColor: MAP_THEME.accentGoldText,
                  color: TOCHI_THEME.inkPrimary,
                  borderRadius: 5,
                  padding: "2px 10px",
                  fontFamily: TOCHI_THEME.displayFontFamily,
                  fontSize: FONT_SIZES.minCaption,
                  fontWeight: TOCHI_THEME.weightBlack,
                  flexShrink: 0,
                }}
              >
                定義
              </span>
              <span
                style={{
                  fontFamily: TOCHI_THEME.fontFamily,
                  fontSize: 22,
                  fontWeight: TOCHI_THEME.weightBold,
                  color: TOCHI_THEME.textWhite,
                  lineHeight: 1.32,
                }}
              >
                {definitionNote}
              </span>
            </div>
          ) : null}

          {leftStats.length > 0 ? (
            <div style={{ display: "flex", flexDirection: "column", gap: 12, marginTop: 4 }}>
              {leftStats.map((st, idx) => {
                const rev = spring({
                  frame: Math.max(0, frame - (22 + idx * 10)),
                  fps,
                  config: { damping: 16, stiffness: 125 },
                });
                return <ComparisonStatCard key={`nl-lstat-${idx}`} stat={st} reveal={rev} />;
              })}
            </div>
          ) : null}
        </div>
      ) : null}

      {/* Top-right Comparison Stat Cards (below contour watermark at top: 26..86) */}
      {rightStats.length > 0 ? (
        <div
          style={{
            position: "absolute",
            right: 48,
            top: 102,
            display: "flex",
            flexDirection: "column",
            alignItems: "flex-end",
            gap: 12,
            zIndex: 22,
          }}
        >
          {rightStats.map((st, idx) => {
            const rev = spring({
              frame: Math.max(0, frame - (22 + idx * 10)),
              fps,
              config: { damping: 16, stiffness: 125 },
            });
            return <ComparisonStatCard key={`nl-rstat-${idx}`} stat={st} reveal={rev} />;
          })}
        </div>
      ) : null}

      {/* Automatic Epistemic Imagery Disclaimer (always clears subtitle & credit pills) */}
      <div
        style={{
          position: "absolute",
          right: 48,
          bottom: 208,
          backgroundColor: "rgba(11, 18, 32, 0.88)",
          border: `1px solid ${MAP_THEME.nightCardBorder}`,
          borderRadius: 999,
          padding: "5px 16px",
          fontFamily: TOCHI_THEME.fontFamily,
          fontSize: FONT_SIZES.minCaption,
          fontWeight: TOCHI_THEME.weightMedium,
          color: "#FDE68A",
          boxShadow: "0 6px 16px rgba(0, 0, 0, 0.48)",
          zIndex: 21,
        }}
      >
        {disclaimerText}
      </div>
    </AbsoluteFill>
  );
};
