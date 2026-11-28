import React from "react";
import { AbsoluteFill, Img, staticFile } from "remotion";
import { useEnsureFontsLoaded } from "../fonts";
import { MAP_THEME, TOCHI_THEME } from "../theme";
import { ThumbnailProps } from "../types";
import { curvedArrowPath, pointsToSmoothSvgPath, polygonToSvgPath } from "../utils/geoPath";
import { estimateTextWidth } from "../utils/layout";
import {
  BoldYellowPointerArrow,
  BullseyeTargetPin,
  IsometricBuildingWithTag,
  IsometricSkyscraperCluster,
  OutlinedSvgLabel,
  TransitBadge,
} from "./ThumbnailIllustrations";

/**
 * Split bottom headline cleanly around an optional emphasis substring for dual-color SVG tspans.
 */
function splitEmphasis(
  text: string,
  emphasisWord: string
): { before: string; emphasis: string; after: string } {
  const target = (emphasisWord || "").trim();
  if (!target || !text.includes(target)) {
    return { before: text, emphasis: "", after: "" };
  }
  const idx = text.indexOf(target);
  return {
    before: text.slice(0, idx),
    emphasis: target,
    after: text.slice(idx + target.length),
  };
}

/**
 * Pure outward-stroked 2-tier SVG headline stack.
 * Separating stroke-only layer behind pure-fill layer prevents dense kanji strokes from crushing.
 */
const OutlinedHeadlineSvg: React.FC<{
  topHook: string;
  bottomImpact: string;
  emphasisWord: string;
  bottomColor: string;
  emphasisColor: string;
  questionMark: boolean;
  hasBadge: boolean;
}> = ({
  topHook,
  bottomImpact,
  emphasisWord,
  bottomColor,
  emphasisColor,
  questionMark,
  hasBadge,
}) => {
  const startX = 44;
  const maxWidth = questionMark ? 1050 : 1150;

  let topFont = (topHook || "").length > 10 ? 58 : 66;
  while (topFont > 44 && estimateTextWidth(topHook, topFont) * 1.06 > maxWidth) {
    topFont -= 2;
  }

  let bottomFont = (bottomImpact || "").length > 10 ? 84 : (bottomImpact || "").length > 8 ? 96 : 108;
  while (bottomFont > 56 && estimateTextWidth(bottomImpact, bottomFont) * 1.08 > maxWidth) {
    bottomFont -= 4;
  }

  const topY = hasBadge ? 148 : 96;
  const bottomY = topY + Math.round(bottomFont * 1.12);
  const topStrokeW = Math.max(14, Math.round(topFont * 0.26));
  const bottomStrokeW = Math.max(18, Math.round(bottomFont * 0.24));

  const parts = splitEmphasis(bottomImpact, emphasisWord);
  const estBottomW = Math.ceil(estimateTextWidth(bottomImpact, bottomFont) * 1.08);
  const qX = Math.min(1196, startX + estBottomW + 34);
  const qY = bottomY + 6;
  const qFont = Math.round(bottomFont * 1.24);

  return (
    <svg
      width={1280}
      height={420}
      viewBox="0 0 1280 420"
      style={{ position: "absolute", left: 0, top: 0, zIndex: 12, overflow: "visible" }}
    >
      <defs>
        <filter id="thumbTextShadow" x="-15%" y="-15%" width="140%" height="140%">
          <feDropShadow dx="0" dy="6" stdDeviation="6" floodColor="#000000" floodOpacity="0.82" />
        </filter>
      </defs>

      {/* Top Premise Hook: Drop Shadow -> Outward Black Border -> Pure Crisp White Fill */}
      <g filter="url(#thumbTextShadow)">
        <text
          x={startX}
          y={topY}
          fill="#060A12"
          stroke="#060A12"
          strokeWidth={topStrokeW}
          strokeLinejoin="round"
          strokeLinecap="round"
          paintOrder="stroke fill"
          fontSize={topFont}
          fontWeight={900}
          fontFamily={TOCHI_THEME.thumbnailFontFamily}
          letterSpacing="0.04em"
        >
          {topHook}
        </text>
        <text
          x={startX}
          y={topY}
          fill="#FFFFFF"
          fontSize={topFont}
          fontWeight={900}
          fontFamily={TOCHI_THEME.thumbnailFontFamily}
          letterSpacing="0.04em"
        >
          {topHook}
        </text>
      </g>

      {/* Bottom Impact Line: Drop Shadow -> Outward Black Border -> Pure Yellow/Red Fill */}
      <g filter="url(#thumbTextShadow)">
        <text
          x={startX}
          y={bottomY}
          fill="#060A12"
          stroke="#060A12"
          strokeWidth={bottomStrokeW}
          strokeLinejoin="round"
          strokeLinecap="round"
          paintOrder="stroke fill"
          fontSize={bottomFont}
          fontWeight={900}
          fontFamily={TOCHI_THEME.thumbnailFontFamily}
          letterSpacing="0.04em"
        >
          {bottomImpact}
        </text>
        <text
          x={startX}
          y={bottomY}
          fill={bottomColor}
          fontSize={bottomFont}
          fontWeight={900}
          fontFamily={TOCHI_THEME.thumbnailFontFamily}
          letterSpacing="0.04em"
        >
          {parts.before ? <tspan>{parts.before}</tspan> : null}
          {parts.emphasis ? <tspan fill={emphasisColor}>{parts.emphasis}</tspan> : null}
          {parts.after ? <tspan>{parts.after}</tspan> : null}
        </text>
      </g>

      {/* Question Mark Accent: Black Outer -> White Mid -> Vivid Crimson Fill */}
      {questionMark ? (
        <g transform={`translate(${qX}, ${qY}) rotate(7)`} filter="url(#thumbTextShadow)">
          <text
            x={0}
            y={0}
            fill="#060A12"
            stroke="#060A12"
            strokeWidth={Math.round(qFont * 0.25)}
            strokeLinejoin="round"
            strokeLinecap="round"
            fontSize={qFont}
            fontWeight={900}
            fontFamily={TOCHI_THEME.thumbnailFontFamily}
          >
            ？
          </text>
          <text
            x={0}
            y={0}
            fill="#FFFFFF"
            stroke="#FFFFFF"
            strokeWidth={Math.round(qFont * 0.13)}
            strokeLinejoin="round"
            strokeLinecap="round"
            fontSize={qFont}
            fontWeight={900}
            fontFamily={TOCHI_THEME.thumbnailFontFamily}
          >
            ？
          </text>
          <text
            x={0}
            y={0}
            fill="#E52521"
            fontSize={qFont}
            fontWeight={900}
            fontFamily={TOCHI_THEME.thumbnailFontFamily}
          >
            ？
          </text>
        </g>
      ) : null}
    </svg>
  );
};

/**
 * Pattern B: High-contrast White Banner (Black Bold) + Red Banner (White Bold).
 */
const BannerHeadlineOverlay: React.FC<{
  topHook: string;
  bottomImpact: string;
  questionMark: boolean;
}> = ({ topHook, bottomImpact, questionMark }) => {
  const topLen = (topHook || "").length;
  const botText = questionMark && !/[?？]$/.test(bottomImpact) ? `${bottomImpact}？` : bottomImpact;
  const botLen = botText.length;
  const topSize = topLen > 10 ? 58 : 68;
  const botSize = botLen > 10 ? 68 : 78;

  return (
    <div
      style={{
        position: "absolute",
        left: 42,
        top: 40,
        maxWidth: 1120,
        display: "flex",
        flexDirection: "column",
        alignItems: "flex-start",
        gap: 12,
        zIndex: 14,
      }}
    >
      <div
        style={{
          backgroundColor: "#FFFFFF",
          color: "#090D16",
          padding: "8px 26px",
          fontFamily: TOCHI_THEME.thumbnailFontFamily,
          fontSize: topSize,
          fontWeight: 900,
          lineHeight: 1.15,
          letterSpacing: "0.04em",
          boxShadow: "0 10px 24px rgba(0, 0, 0, 0.52)",
        }}
      >
        {topHook}
      </div>
      <div
        style={{
          backgroundColor: "#DC2626",
          color: "#FFFFFF",
          padding: "10px 28px",
          fontFamily: TOCHI_THEME.thumbnailFontFamily,
          fontSize: botSize,
          fontWeight: 900,
          lineHeight: 1.15,
          letterSpacing: "0.04em",
          boxShadow: "0 10px 24px rgba(0, 0, 0, 0.56)",
        }}
      >
        {botText}
      </div>
    </div>
  );
};

  export const ThumbnailComposition: React.FC<ThumbnailProps> = (props) => {
  const {
    spec,
    scene,
    sceneGeo,
    backdropFallback,
    fallbackReliefBackdrop,
    resolvedBackdropCredit,
    targetRegionOverlayPath,
    targetRegionPolygons,
    targetRegionCentroid,
    targetFocusPoint,
    projectedCompareItems,
    projectedNeighborCities,
    targetPlace,
    assetBase,
  } = props;
  useEnsureFontsLoaded();

  const style = spec.visual_style;
  const isIllustrated = style === "illustrated_map" || style === "illustrated_compare";
  const isBannerMode = spec.text_layout === "banner" || (spec.text_layout !== "outlined" && style === "banner_impact");

  // Choose aligned bright relief backdrop when available in illustrated patterns
  const rawBackdrop =
    (isIllustrated && fallbackReliefBackdrop) ||
    sceneGeo?.backdrop_path ||
    sceneGeo?.earth_texture_path ||
    backdropFallback ||
    fallbackReliefBackdrop ||
    "";

  const routes = sceneGeo?.routes ?? [];
  const regions = sceneGeo?.regions ?? [];
  const markers = sceneGeo?.markers ?? [];
  const primaryMarker = markers[0];

  const isCyanScheme = spec.color_scheme === "cyan_yellow";
  const isGoldScheme = spec.color_scheme === "gold_white";
  const bottomMainColor = isCyanScheme ? "#FACC15" : isGoldScheme ? "#FFFFFF" : "#FFD600";
  const emphasisColor = isCyanScheme ? "#38BDF8" : isGoldScheme ? "#FDE047" : "#FF3B30";

  // Strictly use real geographic projected coordinate (no fake clamp to ocean/far corner)
  const focusX = targetFocusPoint?.x ?? targetRegionCentroid?.x ?? primaryMarker?.x ?? 960;
  const focusY = targetFocusPoint?.y ?? targetRegionCentroid?.y ?? primaryMarker?.y ?? 620;
  const calloutText = spec.map_callout || primaryMarker?.name || targetPlace;

  const illSpec = spec.illustration_elements;
  const motif =
    illSpec?.motif ||
    (style === "illustrated_compare"
      ? "compare_buildings"
      : style === "illustrated_map"
        ? "region_highlight"
        : style === "banner_impact"
          ? "bullseye_pins"
          : "none");
  const showPointerArrow = Boolean(illSpec?.pointer_arrow || motif === "transit_arrow" || style === "illustrated_map");
  const compareItems = illSpec?.compare_items ?? [];
  const neighborCities = projectedNeighborCities ?? [];
  const mapCreditText = (isIllustrated && resolvedBackdropCredit) || scene?.visual_spec?.map_credit || "";

  // Prefer projected municipal/target region polygons (falls back to scene regions)
  const effectivePolygons: [number, number][][][] =
    targetRegionPolygons && targetRegionPolygons.length > 0
      ? [targetRegionPolygons]
      : regions.length > 0
        ? regions.map((r) => r.polygons)
        : [];

  return (
    <AbsoluteFill
      style={{
        width: 1280,
        height: 720,
        background: isIllustrated
          ? "linear-gradient(160deg, #0D6AE0 0%, #0952B8 100%)"
          : "radial-gradient(circle at 68% 52%, #17365D 0%, #0A1628 75%)",
        overflow: "hidden",
      }}
    >
      {/* Map Backdrop */}
      {rawBackdrop ? (
        <Img
          src={staticFile(`${assetBase}/${rawBackdrop}`)}
          style={{
            position: "absolute",
            inset: 0,
            width: "100%",
            height: "100%",
            objectFit: "cover",
            filter: isIllustrated
              ? "brightness(1.06) contrast(1.12) saturate(1.24)"
              : style === "banner_impact"
                ? "brightness(0.74) contrast(1.14) saturate(0.82)"
                : "brightness(0.84) contrast(1.22) saturate(1.20)",
          }}
        />
      ) : null}

      {/* Land-clipped Crimson Municipality Highlight Overlay (when GSI shoreline mask was resolved) */}
      {targetRegionOverlayPath ? (
        <Img
          src={staticFile(`${assetBase}/${targetRegionOverlayPath}`)}
          style={{
            position: "absolute",
            inset: 0,
            width: "100%",
            height: "100%",
            objectFit: "cover",
            pointerEvents: "none",
          }}
        />
      ) : null}

      {/* Soft readability scrim tuned per visual mode (bright maps stay vivid!) */}
      <div
        style={{
          position: "absolute",
          inset: 0,
          background: isIllustrated
            ? "linear-gradient(180deg, rgba(6, 22, 48, 0.36) 0%, rgba(6, 22, 48, 0.06) 44%, rgba(6, 22, 48, 0.02) 100%)"
            : isBannerMode
              ? "linear-gradient(108deg, rgba(6, 12, 24, 0.42) 0%, rgba(6, 12, 24, 0.18) 55%, rgba(6, 12, 24, 0.12) 100%)"
              : "linear-gradient(108deg, rgba(6, 12, 24, 0.84) 0%, rgba(6, 12, 24, 0.52) 48%, rgba(6, 12, 24, 0.12) 100%)",
          pointerEvents: "none",
        }}
      />

      {/* Scaled 1920x1080 GIS & Illustration Layer */}
      <svg
        width={1280}
        height={720}
        viewBox="0 0 1920 1080"
        style={{ position: "absolute", inset: 0 }}
      >
        <defs>
          <filter id="thumbGlow" x="-30%" y="-30%" width="160%" height="160%">
            <feGaussianBlur stdDeviation="10" result="blur" />
          </filter>
        </defs>

        {/* Subtle documentary focus rays on satellite/callout modes only */}
        {!isIllustrated && !isBannerMode
          ? Array.from({ length: 16 }, (_, i) => {
              const angle = (i / 16) * Math.PI * 2;
              return (
                <line
                  key={`ray-${i}`}
                  x1={focusX + Math.cos(angle) * 220}
                  y1={focusY + Math.sin(angle) * 220}
                  x2={focusX + Math.cos(angle) * 1500}
                  y2={focusY + Math.sin(angle) * 1500}
                  stroke="rgba(255, 255, 255, 0.08)"
                  strokeWidth={i % 2 === 0 ? 4 : 2}
                />
              );
            })
          : null}

        {/* Highlight regions (crisp SVG polygon fallback when land-clipped PNG overlay is not present) */}
        {!targetRegionOverlayPath &&
          effectivePolygons.map((polyGroup, rIdx) => (
          <g key={`th-reg-${rIdx}`}>
            {polyGroup.map((ring, pIdx) => {
              const d = polygonToSvgPath(ring);
              if (!d) return null;
              if (isIllustrated || isBannerMode) {
                return (
                  <g key={pIdx}>
                    <path d={d} fill="none" stroke="#080E18" strokeWidth={13} strokeLinejoin="round" />
                    <path d={d} fill="none" stroke="#FFFFFF" strokeWidth={8} strokeLinejoin="round" />
                    <path
                      d={d}
                      fill={isBannerMode ? "rgba(220, 38, 38, 0.24)" : "rgba(225, 29, 46, 0.84)"}
                      stroke={isBannerMode ? "#EF4444" : "#FFFFFF"}
                      strokeWidth={isBannerMode ? 4 : 3}
                      strokeLinejoin="round"
                    />
                  </g>
                );
              }
              return (
                <g key={pIdx}>
                  <path
                    d={d}
                    fill="none"
                    stroke={style === "vector_arrow" ? MAP_THEME.coralGlow : "rgba(250, 204, 21, 0.45)"}
                    strokeWidth={16}
                    strokeLinejoin="round"
                  />
                  <path
                    d={d}
                    fill={style === "vector_arrow" ? "rgba(220, 59, 36, 0.24)" : "rgba(245, 158, 11, 0.16)"}
                    stroke="#FFFFFF"
                    strokeWidth={4}
                    strokeLinejoin="round"
                  />
                </g>
              );
            })}
          </g>
        ))}

        {/* Routes (bright sky-blue rail corridor on illustrated_map / red vector / blue river / amber glow) */}
        {routes.map((rt, idx) => {
          if (rt.kind === "coastline" && !sceneGeo?.show_coastline_highlight) return null;
          const pts = rt.points ?? [];
          if (pts.length < 2) return null;

          if (isIllustrated) {
            const d = pointsToSmoothSvgPath(pts);
            const midPt = pts[Math.floor(pts.length * 0.55)];
            const endPt = pts[pts.length - 1];
            const startPt = pts[0];
            return (
              <g key={`th-ill-rt-${idx}`}>
                <path d={d} fill="none" stroke="#0B1220" strokeWidth={24} strokeLinecap="round" strokeLinejoin="round" />
                <path d={d} fill="none" stroke="#5BC8FA" strokeWidth={14} strokeLinecap="round" strokeLinejoin="round" />
                {[startPt, midPt, endPt].map((p, sIdx) => (
                  <circle
                    key={`st-${idx}-${sIdx}`}
                    cx={p.x}
                    cy={p.y}
                    r={11}
                    fill="#FFFFFF"
                    stroke="#0B1220"
                    strokeWidth={4}
                  />
                ))}
              </g>
            );
          }

          if (rt.kind === "vector_arrow" || style === "vector_arrow") {
            const arr = curvedArrowPath(pts[0], pts[pts.length - 1], Boolean(rt.curved));
            return (
              <g key={`th-rt-${idx}`}>
                <path d={arr.d} fill="none" stroke="#FFFFFF" strokeWidth={18} strokeLinecap="round" />
                <path d={arr.d} fill="none" stroke="#DC2626" strokeWidth={11} strokeLinecap="round" />
                <g transform={`translate(${arr.tip.x}, ${arr.tip.y}) rotate(${arr.tipAngleDeg})`}>
                  <polygon
                    points="6,0 -34,-20 -24,0 -34,20"
                    fill="#DC2626"
                    stroke="#FFFFFF"
                    strokeWidth={4}
                    strokeLinejoin="round"
                  />
                </g>
              </g>
            );
          }

          const d = pointsToSmoothSvgPath(pts);
          if (rt.kind === "river" || rt.kind === "diversion" || style === "hydrology") {
            return (
              <g key={`th-rt-${idx}`}>
                {rt.kind === "diversion" || rt.highlight_band ? (
                  <path d={d} fill="none" stroke={MAP_THEME.diversionFill} strokeWidth={34} strokeLinecap="round" />
                ) : null}
                <path d={d} fill="none" stroke={MAP_THEME.riverOuterBlue} strokeWidth={20} strokeLinecap="round" />
                <path d={d} fill="none" stroke={MAP_THEME.riverCoreBlue} strokeWidth={12} strokeLinecap="round" />
              </g>
            );
          }

          return (
            <g key={`th-rt-${idx}`}>
              <path
                d={d}
                fill="none"
                stroke={MAP_THEME.coastGlowOuter}
                strokeWidth={30}
                strokeLinecap="round"
                opacity={0.7}
                filter="url(#thumbGlow)"
              />
              <path
                d={d}
                fill="none"
                stroke={MAP_THEME.coastGlowCore}
                strokeWidth={9}
                strokeLinecap="round"
              />
            </g>
          );
        })}

        {/* Optional route badge in illustrated mode (kept clear of skyscraper/building clusters) */}
        {isIllustrated &&
        motif !== "compare_buildings" &&
        (illSpec?.route_badge || (motif !== "city_skyscrapers" && routes[0]?.label)) ? (
          <TransitBadge
            x={
              motif === "city_skyscrapers"
                ? Math.max(360, focusX - 380)
                : Math.min(1620, Math.max(460, focusX + 220))
            }
            y={Math.min(920, Math.max(540, focusY + 180))}
            text={illSpec?.route_badge || routes[0]?.label || ""}
          />
        ) : null}

        {/* Geographic Neighbor City Labels (pins stay on exact lat/lon; labels avoid focal label box) */}
        {motif !== "city_skyscrapers" &&
          (() => {
            const occupied: Array<{ x: number; y: number; w: number; h: number }> = [];
            if (calloutText) {
              const cw = calloutText.length * 46 + 24;
              const cy = Math.max(490, Math.min(940, focusY - 46));
              occupied.push({ x: focusX - cw / 2, y: cy - 42, w: cw, h: 52 });
            }
            return neighborCities.slice(0, 4).map((nc, nIdx) => {
              const lw = nc.name.length * 40 + 24;
              const lh = 44;
              const candidates = [
                { x: nc.x, y: nc.y - 24, anchor: "middle" as const, bx: nc.x - lw / 2, by: nc.y - 62 },
                { x: nc.x + 26, y: nc.y + 18, anchor: "start" as const, bx: nc.x + 26, by: nc.y - 20 },
                { x: nc.x - 26, y: nc.y + 18, anchor: "end" as const, bx: nc.x - 26 - lw, by: nc.y - 20 },
                { x: nc.x + 36, y: nc.y + 48, anchor: "start" as const, bx: nc.x + 36, by: nc.y + 10 },
                { x: nc.x, y: nc.y + 62, anchor: "middle" as const, bx: nc.x - lw / 2, by: nc.y + 24 },
              ];
              let chosen: (typeof candidates)[number] | null = null;
              for (const cand of candidates) {
                const hits = occupied.some(
                  (o) => !(cand.bx + lw + 8 <= o.x || o.x + o.w + 8 <= cand.bx || cand.by + lh + 6 <= o.y || o.y + o.h + 6 <= cand.by)
                );
                if (!hits) {
                  chosen = cand;
                  break;
                }
              }
              if (!chosen) {
                return <circle key={`nb-city-${nc.name}-${nIdx}`} cx={nc.x} cy={nc.y} r={8} fill="#FFFFFF" stroke="#080E18" strokeWidth={3} />;
              }
              occupied.push({ x: chosen.bx, y: chosen.by, w: lw, h: lh });
              return (
                <g key={`nb-city-${nc.name}-${nIdx}`}>
                  <circle cx={nc.x} cy={nc.y} r={9} fill="#FFFFFF" stroke="#080E18" strokeWidth={3.5} />
                  <OutlinedSvgLabel
                    x={chosen.x}
                    y={Math.min(975, Math.max(465, chosen.y))}
                    text={nc.name}
                    fontSize={38}
                    fill="#FFFFFF"
                    strokeColor="#080E18"
                    strokeWidth={10}
                    textAnchor={chosen.anchor}
                  />
                </g>
              );
            });
          })()}

        {/* City Skyscrapers Motif: Anchor large cluster on real focus city, non-occluded small clusters on real neighbor cities */}
        {motif === "city_skyscrapers"
          ? (() => {
              const visibleNeighbors = neighborCities.slice(0, 4).filter((nc) => {
                // Hide mini-cluster ONLY if the neighbor physically falls directly inside the tall primary skyscraper silhouette
                const dx = nc.x - focusX;
                const dy = nc.y - focusY;
                const insidePrimaryTower = Math.abs(dx) < 145 && dy > -235 && dy < 75;
                return !insidePrimaryTower;
              });
              return (
                <g>
                  {visibleNeighbors.map((nc, idx) => (
                    <g key={`sc-nb-${nc.name}-${idx}`}>
                      <IsometricSkyscraperCluster x={nc.x} y={nc.y} scale="small" />
                      <OutlinedSvgLabel
                        x={nc.x}
                        y={Math.min(980, nc.y + 56)}
                        text={nc.name}
                        fontSize={36}
                        fill="#FFFFFF"
                        strokeColor="#080E18"
                        strokeWidth={10}
                      />
                    </g>
                  ))}
                  <IsometricSkyscraperCluster x={focusX} y={focusY} scale="large" />
                </g>
              );
            })()
          : null}

        {/* Compare Buildings Motif: True geographic pins + leader lines when closely spaced */}
        {motif === "compare_buildings"
          ? (() => {
              const items =
                projectedCompareItems && projectedCompareItems.length > 0
                  ? projectedCompareItems.slice(0, 2)
                  : compareItems.slice(0, 2).map((item, idx) => ({
                      ...item,
                      lat: 0,
                      lon: 0,
                      x: idx === 0 ? focusX - 110 : focusX + 110,
                      y: focusY,
                    }));
              if (items.length === 0) return null;

              const p0 = items[0];
              const p1 = items[1];
              const dist = p1 ? Math.hypot(p1.x - p0.x, p1.y - p0.y) : 999;

              const placements = items.map((item, idx) => {
                let bx = item.x;
                let by = Math.max(550, Math.min(820, item.y - 46));
                let tagSide: "left" | "right" = idx === 0 ? "right" : "left";

                if (p1 && dist < 440) {
                  const midX = (p0.x + p1.x) / 2;
                  const midY = (p0.y + p1.y) / 2;
                  const onLeft = p0.x <= p1.x ? idx === 0 : idx === 1;
                  const sep = 300;
                  bx = Math.max(240, Math.min(1680, onLeft ? midX - sep : midX + sep));
                  by = Math.max(580, Math.min(810, midY - 10));
                  tagSide = onLeft ? "left" : "right";
                } else if (p1) {
                  const isLeftmost = idx === 0 ? p0.x <= p1.x : p1.x < p0.x;
                  tagSide = isLeftmost ? "right" : "left";
                }
                const needsLeader = Math.hypot(bx - item.x, by + 50 - item.y) > 78;
                return { item, bx, by, tagSide, needsLeader };
              });

              return (
                <g>
                  {/* Dark-cased leader lines connecting buildings to exact geographic pins */}
                  {placements.map((pl, idx) =>
                    pl.needsLeader ? (
                      <g key={`cmp-ldr-${idx}`}>
                        <line
                          x1={pl.item.x}
                          y1={pl.item.y}
                          x2={pl.bx}
                          y2={pl.by + 56}
                          stroke="#080E18"
                          strokeWidth={9}
                          strokeLinecap="round"
                        />
                        <line
                          x1={pl.item.x}
                          y1={pl.item.y}
                          x2={pl.bx}
                          y2={pl.by + 56}
                          stroke="#FFD600"
                          strokeWidth={4}
                          strokeLinecap="round"
                        />
                      </g>
                    ) : null
                  )}
                  {/* Exact geographic ground pins */}
                  {placements.map((pl, idx) => (
                    <g key={`cmp-pin-${idx}`}>
                      <circle cx={pl.item.x} cy={pl.item.y} r={14} fill="#080E18" />
                      <circle
                        cx={pl.item.x}
                        cy={pl.item.y}
                        r={10}
                        fill={pl.item.highlight ? "#DC2626" : "#FFFFFF"}
                        stroke="#FFFFFF"
                        strokeWidth={2.5}
                      />
                    </g>
                  ))}
                  {/* Isometric buildings + yellow comparison tags */}
                  {placements.map((pl, idx) => (
                    <IsometricBuildingWithTag
                      key={`cmp-b-${idx}`}
                      x={pl.bx}
                      y={pl.by}
                      tagText={pl.item.tag_text || "¥？"}
                      label={pl.item.label}
                      tagSide={pl.tagSide}
                      scale={pl.item.scale === "small" ? 0.86 : 1.02}
                      icon={pl.item.icon || "building"}
                    />
                  ))}
                </g>
              );
            })()
          : null}

        {/* Bullseye pins (pattern for 2-tier banner or multi-city hubs) */}
        {motif === "bullseye_pins" || style === "banner_impact" ? (
          <g>
            {(markers.length > 0
              ? markers.slice(0, 5)
              : [{ name: targetPlace, x: focusX, y: focusY, lat: 0, lon: 0, kind: "city" as const }]
            )
              .filter((mk) => mk.x >= 40 && mk.x <= 1880 && mk.y >= 40 && mk.y <= 1040)
              .map((mk, idx) => (
                <BullseyeTargetPin
                  key={`bpin-${idx}`}
                  x={mk.x}
                  y={mk.y}
                  r={idx === 0 ? 28 : 22}
                />
              ))}
          </g>
        ) : null}

        {/* Bold Yellow Directional Pointer Arrow pointing directly at target red region / focal city (kept below headline safe zone) */}
        {showPointerArrow
          ? (() => {
              const targetX = Math.min(1760, Math.max(160, targetRegionCentroid?.x ?? focusX));
              const targetY = Math.min(920, Math.max(460, targetRegionCentroid?.y ?? focusY));
              const arrowOnLeft = targetX >= 680;
              const fromX = arrowOnLeft ? Math.max(150, targetX - 360) : Math.min(1770, targetX + 360);
              const fromY = Math.max(460, Math.min(820, targetY - 96));
              return (
                <BoldYellowPointerArrow
                  fromX={fromX}
                  fromY={fromY}
                  toX={arrowOnLeft ? targetX - 46 : targetX + 46}
                  toY={targetY - 10}
                />
              );
            })()
          : null}

        {/* Focal ring + callout label anchored directly to projected city */}
        {motif !== "compare_buildings" && motif !== "bullseye_pins" && style !== "banner_impact" ? (
          <>
            {!isIllustrated ? (
              <>
                <circle
                  cx={focusX}
                  cy={focusY}
                  r={66}
                  fill="rgba(220, 38, 38, 0.24)"
                  stroke="#FFD600"
                  strokeWidth={5}
                  strokeDasharray="16 10"
                />
                <circle cx={focusX} cy={focusY} r={18} fill="#DC2626" stroke="#FFFFFF" strokeWidth={5} />
              </>
            ) : motif !== "city_skyscrapers" ? (
              <circle cx={focusX} cy={focusY} r={15} fill="#FFFFFF" stroke="#0B1220" strokeWidth={5} />
            ) : null}

            {calloutText ? (
              isIllustrated ? (
                <OutlinedSvgLabel
                  x={Math.min(1680, Math.max(240, focusX))}
                  y={
                    motif === "city_skyscrapers"
                      ? Math.min(970, focusY + 78)
                      : Math.max(490, Math.min(940, focusY - 46))
                  }
                  text={calloutText}
                  fontSize={48}
                  fill="#FFFFFF"
                  strokeColor="#080E18"
                  strokeWidth={13}
                />
              ) : (
                <g transform={`translate(${Math.min(1440, focusX - 60)}, ${Math.max(580, Math.min(920, focusY + 95))})`}>
                  <rect
                    x={0}
                    y={0}
                    width={Math.max(250, calloutText.length * 42 + 76)}
                    height={76}
                    rx={12}
                    fill="rgba(16, 24, 38, 0.94)"
                    stroke="#FFFFFF"
                    strokeWidth={3}
                  />
                  <rect x={0} y={0} width={12} height={76} rx={4} fill={MAP_THEME.accentOrange} />
                  <text
                    x={34}
                    y={52}
                    fill="#FFFFFF"
                    fontSize={38}
                    fontWeight={900}
                    fontFamily={TOCHI_THEME.thumbnailFontFamily}
                  >
                    {calloutText}
                  </text>
                </g>
              )
            ) : null}
          </>
        ) : null}
      </svg>

      {/* Top-right contour channel emblem */}
      <div
        style={{
          position: "absolute",
          top: 26,
          right: 28,
          width: 58,
          height: 58,
          borderRadius: "50%",
          backgroundColor: isIllustrated ? "#FFFFFF" : "rgba(16, 24, 36, 0.80)",
          border: isIllustrated ? "2.5px solid #0F172A" : "2px solid rgba(255, 255, 255, 0.45)",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          boxShadow: "0 6px 14px rgba(0,0,0,0.42)",
          zIndex: 16,
        }}
      >
        <svg width={40} height={40} viewBox="0 0 44 44">
          <circle
            cx={22}
            cy={22}
            r={18}
            fill="none"
            stroke={isIllustrated ? "rgba(15,23,42,0.55)" : "rgba(255,255,255,0.65)"}
            strokeWidth={2}
          />
          <circle
            cx={22}
            cy={22}
            r={11}
            fill="none"
            stroke={isIllustrated ? "rgba(15,23,42,0.8)" : "rgba(255,255,255,0.85)"}
            strokeWidth={2}
          />
          <circle cx={22} cy={22} r={5} fill="#EAB308" />
        </svg>
      </div>

      {/* Optional top-left red pill badge in outlined modes (highlights '〇選' listicle count too) */}
      {!isBannerMode && spec.badge_text ? (
        <div
          style={{
            position: "absolute",
            left: 44,
            top: 26,
            backgroundColor: /[0-9０-９]+選/.test(spec.badge_text) ? "#FFD600" : "#DC2626",
            color: /[0-9０-９]+選/.test(spec.badge_text) ? "#0F172A" : "#FFFFFF",
            border: /[0-9０-９]+選/.test(spec.badge_text) ? "3.5px solid #0F172A" : "3px solid #FFFFFF",
            borderRadius: /[0-9０-９]+選/.test(spec.badge_text) ? 999 : 10,
            padding: "4px 24px",
            fontFamily: TOCHI_THEME.thumbnailFontFamily,
            fontSize: 32,
            fontWeight: 900,
            letterSpacing: "0.04em",
            boxShadow: "0 8px 20px rgba(0, 0, 0, 0.55)",
            zIndex: 14,
          }}
        >
          {spec.badge_text}
        </div>
      ) : null}

      {/* Main High-CTR Headline (Pattern A: Pure SVG Outward Stroke vs Pattern B: 2-Tier Banner) */}
      {isBannerMode ? (
        <BannerHeadlineOverlay
          topHook={spec.top_hook}
          bottomImpact={spec.bottom_impact}
          questionMark={Boolean(spec.question_mark_accent)}
        />
      ) : (
        <OutlinedHeadlineSvg
          topHook={spec.top_hook}
          bottomImpact={spec.bottom_impact}
          emphasisWord={spec.emphasis_word}
          bottomColor={bottomMainColor}
          emphasisColor={emphasisColor}
          questionMark={Boolean(spec.question_mark_accent)}
          hasBadge={Boolean(spec.badge_text)}
        />
      )}

      {/* Subtle bottom-left attribution */}
      {mapCreditText ? (
        <div
          style={{
            position: "absolute",
            left: 28,
            bottom: 16,
            fontFamily: TOCHI_THEME.fontFamily,
            fontSize: 18,
            fontWeight: TOCHI_THEME.weightMedium,
            color: isIllustrated ? "rgba(255, 255, 255, 0.90)" : "rgba(241, 245, 249, 0.78)",
            textShadow: "0 2px 6px rgba(0, 0, 0, 0.9)",
            zIndex: 12,
          }}
        >
          {mapCreditText}
        </div>
      ) : null}
    </AbsoluteFill>
  );
};
