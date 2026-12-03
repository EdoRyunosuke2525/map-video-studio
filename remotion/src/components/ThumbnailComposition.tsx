import React from "react";
import { AbsoluteFill, Img, staticFile } from "remotion";
import { useEnsureFontsLoaded } from "../fonts";
import { MAP_THEME, TOCHI_THEME } from "../theme";
import { ThumbnailProps } from "../types";
import { curvedArrowPath, pointsToSmoothSvgPath, polygonToSvgPath } from "../utils/geoPath";
import { estimateTextWidth, Rect, rectsOverlap, segmentIntersectsRect } from "../utils/layout";
import {
  BoldYellowPointerArrow,
  BuildingIconKind,
  BullseyeTargetPin,
  computeBuildingWithTagBounds,
  IsometricBuildingWithTag,
  IsometricSkyscraperCluster,
  NumberedCityPin,
  OutlinedSvgLabel,
  TagPlacementSide,
  TransitBadge,
} from "./ThumbnailIllustrations";
import { rankCardsByValue } from "../utils/jpNumber";
import { BoundaryLabelsLayer, BoundaryLinesLayer } from "./ThumbnailBoundaryLayer";
import { SplitCompareBackdrops, SplitCompareOverlay } from "./ThumbnailSplitCompare";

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

const InfographicPanel: React.FC<{
  cards: Array<{ rank: number; label: string; value: string }>;
  fallbackValue: string;
  fallbackLabel: string;
}> = ({ cards, fallbackValue, fallbackLabel }) => {
  const list = cards.length > 0 ? cards : fallbackValue ? [{ rank: 0, label: fallbackLabel, value: fallbackValue }] : [];
  if (list.length === 0) return null;
  const compact = list.length > 3;
  return (
    <div
      style={{
        position: "absolute",
        left: 30,
        top: 318,
        width: 470,
        display: "flex",
        flexDirection: "column",
        gap: compact ? 8 : 12,
        zIndex: 11,
      }}
    >
      {list.map((c) => (
        <div
          key={`card-${c.rank}-${c.label}`}
          style={{
            display: "flex",
            alignItems: "center",
            gap: 14,
            backgroundColor: "#FFFFFF",
            border: "3px solid #0F172A",
            borderRadius: 12,
            padding: compact ? "4px 14px" : "8px 16px",
            boxShadow: "0 6px 0 #0F172A",
          }}
        >
          {c.rank > 0 ? (
            <div
              style={{
                minWidth: compact ? 38 : 46,
                height: compact ? 38 : 46,
                borderRadius: 999,
                backgroundColor: "#FFD600",
                border: "3px solid #0F172A",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                fontFamily: TOCHI_THEME.thumbnailFontFamily,
                fontWeight: 900,
                fontSize: compact ? 22 : 26,
                color: "#0F172A",
              }}
            >
              {c.rank}
            </div>
          ) : null}
          <div
            style={{
              fontFamily: TOCHI_THEME.thumbnailFontFamily,
              fontWeight: 900,
              fontSize: compact ? 26 : 30,
              color: "#0F172A",
              whiteSpace: "nowrap",
              overflow: "hidden",
              textOverflow: "clip",
              flex: 1,
            }}
          >
            {c.label}
          </div>
          {c.value ? (
            <div
              style={{
                fontFamily: TOCHI_THEME.thumbnailFontFamily,
                fontWeight: 900,
                fontSize: compact ? 28 : 36,
                color: "#DC2626",
                whiteSpace: "nowrap",
              }}
            >
              {c.value}
            </div>
          ) : null}
        </div>
      ))}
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
    secondaryRegionOverlayPath,
    secondaryRegionPolygons,
    targetFocusPoint,
    projectedCompareItems,
    projectedNeighborCities,
    projectedPins,
    insetMap,
    splitPanels,
    boundaryOverlay,
    targetPlace,
    assetBase,
  } = props;
  // Distant compare pairs: two city-zoom panels replace the shared map (thumbnail_stage split_mode).
  const isSplit = (splitPanels?.length ?? 0) === 2;
  useEnsureFontsLoaded();
  // Map pins and stat cards share one ranking: by number (largest = 1), not LLM list order.
  const compareRankByLabel = new Map(
    rankCardsByValue((projectedCompareItems ?? []).slice(0, 3).map((it) => ({ label: it.label, value: it.tag_text || "" }))).map(
      (c) => [c.label, c.rank] as const,
    ),
  );

  const style = spec.visual_style;
  // A 「5選」 badge next to 「14万人の街5選」 says the same thing twice: drop the badge then.
  const badgeText =
    spec.badge_text && !`${spec.top_hook || ""}${spec.bottom_impact || ""}`.includes(spec.badge_text.trim())
      ? spec.badge_text
      : "";
  const isIllustrated = style === "illustrated_map" || style === "illustrated_compare";
  // Art direction per concept so the 3 variants read as 3 different pictures:
  //   map_focus → bright map / illustration_compare → infographic cards / hook_banner → dark impact
  const tone: "map" | "infographic" | "impact" =
    spec.concept === "illustration_compare" ? "infographic" : spec.concept === "hook_banner" ? "impact" : "map";
  const isBannerMode = spec.text_layout === "banner" || (spec.text_layout !== "outlined" && style === "banner_impact");
  // Banner thumbnails now share the bright, subject-framed relief map with illustrated ones.
  const usesBrightMap = isIllustrated || style === "banner_impact";

  // Choose aligned bright relief backdrop (framed from the thumbnail's own subjects)
  const rawBackdrop =
    (usesBrightMap && fallbackReliefBackdrop) ||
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
  const showPointerArrow =
    motif !== "compare_buildings" &&
    motif !== "bullseye_pins" &&
    Boolean(illSpec?.pointer_arrow || motif === "transit_arrow" || style === "illustrated_map");
  const compareItems = illSpec?.compare_items ?? [];
  const neighborCities = projectedNeighborCities ?? [];
  const mapCreditText = (usesBrightMap && resolvedBackdropCredit) || scene?.visual_spec?.map_credit || "";

  // In illustrated mode, render routes ONLY when motif === "transit_arrow" to prevent unexplained stray lines
  const visibleRoutes = isIllustrated
    ? motif === "transit_arrow"
      ? routes.filter((rt) => rt.kind !== "coastline").slice(0, 1)
      : []
    : routes.filter((rt) => rt.kind !== "coastline" || sceneGeo?.show_coastline_highlight);

  // Prefer projected municipal/target region polygons (falls back to scene regions)
  const effectivePolygons: [number, number][][][] =
    targetRegionPolygons && targetRegionPolygons.length > 0
      ? [targetRegionPolygons]
      : regions.length > 0
        ? regions.map((r) => r.polygons)
        : [];
  const secondaryPolys: [number, number][][] = secondaryRegionPolygons ?? [];

  // Compute bounding box of the primary target region for collision-free label/arrow placement
  let polyMinX = Number.POSITIVE_INFINITY;
  let polyMinY = Number.POSITIVE_INFINITY;
  let polyMaxX = Number.NEGATIVE_INFINITY;
  let polyMaxY = Number.NEGATIVE_INFINITY;
  for (const polyGroup of effectivePolygons) {
    for (const ring of polyGroup) {
      for (const pt of ring) {
        if (pt[0] < polyMinX) polyMinX = pt[0];
        if (pt[1] < polyMinY) polyMinY = pt[1];
        if (pt[0] > polyMaxX) polyMaxX = pt[0];
        if (pt[1] > polyMaxY) polyMaxY = pt[1];
      }
    }
  }
  const hasPolyBounds =
    Number.isFinite(polyMinX) &&
    Number.isFinite(polyMinY) &&
    Number.isFinite(polyMaxX) &&
    Number.isFinite(polyMaxY);
  const targetCenterX = targetRegionCentroid?.x ?? (hasPolyBounds ? (polyMinX + polyMaxX) / 2 : focusX);
  const targetCenterY = targetRegionCentroid?.y ?? (hasPolyBounds ? (polyMinY + polyMaxY) / 2 : focusY);
  const pins = (projectedPins ?? []).filter((p) => p.x >= 40 && p.x <= 1880 && p.y >= 40 && p.y <= 1040);
  const pinHeadlineSafeY = isBannerMode ? 440 : badgeText ? 445 : 410;
  const insetRect: Rect | null = insetMap ? { x: insetMap.x - 12, y: insetMap.y - 12, w: insetMap.w + 24, h: insetMap.h + 24 } : null;
  // Place each pin label on the free side (above / below / right / left) of its pin.
  const pinLabelPlacements: Array<{ rank: number; side: "above" | "below" | "right" | "left" }> = (() => {
    const placed: Rect[] = pins.map((p) => ({ x: p.x - 36, y: p.y - 36, w: 72, h: 72 }));
    const out: Array<{ rank: number; side: "above" | "below" | "right" | "left" }> = [];
    for (const pin of [...pins].sort((a, b) => a.rank - b.rank)) {
      const fs = pin.rank === 1 ? 44 : 38;
      const lw = Math.round(estimateTextWidth(pin.name, fs) * 1.08) + 24;
      const lh = fs + 14;
      const r = pin.rank === 1 ? 34 : 28;
      const cands: Array<{ side: "above" | "below" | "right" | "left"; box: Rect }> = [
        { side: "above", box: { x: pin.x - lw / 2, y: pin.y - r - 18 - fs, w: lw, h: lh } },
        { side: "below", box: { x: pin.x - lw / 2, y: pin.y + r + 6, w: lw, h: lh } },
        { side: "right", box: { x: pin.x + r + 12, y: pin.y - lh / 2, w: lw, h: lh } },
        { side: "left", box: { x: pin.x - r - 12 - lw, y: pin.y - lh / 2, w: lw, h: lh } },
      ];
      let best = cands[0];
      let bestScore = Number.POSITIVE_INFINITY;
      for (const c of cands) {
        let sc = 0;
        if (c.box.y < pinHeadlineSafeY || c.box.y + c.box.h > 1000 || c.box.x < 30 || c.box.x + c.box.w > 1890) sc += 1000;
        for (const o of placed) if (rectsOverlap(c.box, o, 6)) sc += 100;
        if (insetRect) {
          const inside =
            c.box.x >= insetRect.x && c.box.y >= insetRect.y &&
            c.box.x + c.box.w <= insetRect.x + insetRect.w && c.box.y + c.box.h <= insetRect.y + insetRect.h;
          // inset pins keep their labels inside the inset; main-map labels never cover it
          if (pin.in_inset ? !inside : rectsOverlap(c.box, insetRect, 4)) sc += 500;
        }
        if (sc < bestScore) {
          bestScore = sc;
          best = c;
        }
        if (sc === 0) break;
      }
      placed.push(best.box);
      out.push({ rank: pin.rank, side: best.side });
    }
    return out;
  })();
  const pinCenterX = pins.length ? pins.reduce((acc, p) => acc + p.x, 0) / pins.length : targetCenterX;
  const pinCenterY = pins.length ? pins.reduce((acc, p) => acc + p.y, 0) / pins.length : targetCenterY;
  const spotlightX = Math.min(1700, Math.max(220, motif === "bullseye_pins" ? pinCenterX : targetCenterX));
  const spotlightY = Math.min(960, Math.max(480, motif === "bullseye_pins" ? pinCenterY : targetCenterY));
  const targetPolyBox: Rect = hasPolyBounds
    ? {
        x: polyMinX,
        y: polyMinY,
        w: Math.max(48, polyMaxX - polyMinX),
        h: Math.max(48, polyMaxY - polyMinY),
      }
    : { x: focusX - 55, y: focusY - 55, w: 110, h: 110 };

  const hasBadge = Boolean(!isBannerMode && badgeText);
  const headlineSafeY = isBannerMode ? 440 : hasBadge ? 445 : 410;
  const mapSafeArea: Rect = {
    x: 48,
    y: headlineSafeY + 12,
    w: 1824,
    h: 985 - (headlineSafeY + 12),
  };

  // Pre-compute collision-free placements for target callout, pointer arrow, and neighbor labels
  const useUnifiedOverlayLayout =
    motif !== "compare_buildings" && motif !== "city_skyscrapers" && motif !== "bullseye_pins" && style !== "banner_impact";

  // Transit badge is reserved up-front so callouts / neighbor labels never sit on top of it.
  const transitBadgeText =
    isIllustrated && motif === "transit_arrow" ? illSpec?.route_badge || visibleRoutes[0]?.label || "" : "";
  const transitBadgePos = transitBadgeText
    ? {
        x: Math.min(1620, Math.max(460, focusX + 220)),
        y: Math.min(920, Math.max(540, focusY + 180)),
        w: Math.max(170, transitBadgeText.length * 34 + 44),
        h: 58,
      }
    : null;

  const baseOccupied: Rect[] = [
    { x: 0, y: 0, w: 1920, h: headlineSafeY },
    { x: 0, y: 1005, w: 940, h: 75 },
    ...(transitBadgePos
      ? [{ x: transitBadgePos.x - transitBadgePos.w / 2 - 10, y: transitBadgePos.y - 39, w: transitBadgePos.w + 20, h: 78 }]
      : []),
    {
      x: targetPolyBox.x - 16,
      y: targetPolyBox.y - 16,
      w: targetPolyBox.w + 32,
      h: targetPolyBox.h + 32,
    },
  ];

  let placedCallout: {
    cx: number;
    cy: number;
    box: Rect;
    needsLeader: boolean;
    connectX: number;
    connectY: number;
  } | null = null;
  let placedArrow: { fx: number; fy: number; tx: number; ty: number } | null = null;
  const placedNeighbors: Array<{
    name: string;
    px: number;
    py: number;
    lx: number;
    ly: number;
    anchor: "start" | "middle" | "end";
  }> = [];

  if (useUnifiedOverlayLayout) {
    const occupied: Rect[] = [...baseOccupied];

    // 1. Place target callout pill clear of the target polygon and headline
    if (calloutText) {
      const estW = Math.max(220, Math.round(estimateTextWidth(calloutText, 42) * 1.06) + 52);
      const estH = 68;
      const tLeft = targetPolyBox.x;
      const tRight = targetPolyBox.x + targetPolyBox.w;
      const tTop = targetPolyBox.y;
      const tBot = targetPolyBox.y + targetPolyBox.h;

      const calloutCandidates: Array<{ cx: number; cy: number }> = [
        { cx: tRight + estW / 2 + 44, cy: targetCenterY },
        { cx: tRight + estW / 2 + 36, cy: tBot + 38 },
        { cx: targetCenterX, cy: tBot + estH / 2 + 40 },
        { cx: tLeft - estW / 2 - 44, cy: targetCenterY },
        { cx: tLeft - estW / 2 - 36, cy: tBot + 38 },
        { cx: targetCenterX, cy: tTop - estH / 2 - 40 },
        { cx: tRight + estW / 2 + 36, cy: tTop - 34 },
        { cx: tLeft - estW / 2 - 36, cy: tTop - 34 },
      ];

      let bestCalloutScore = Number.POSITIVE_INFINITY;
      let bestCalloutCand = calloutCandidates[0];
      for (const c of calloutCandidates) {
        const bx = c.cx - estW / 2;
        const by = c.cy - estH / 2;
        const box: Rect = { x: bx, y: by, w: estW, h: estH };
        let s = Math.hypot(c.cx - targetCenterX, c.cy - targetCenterY) * 0.12;
        if (bx < mapSafeArea.x) s += 50000 + (mapSafeArea.x - bx) * 20;
        if (bx + estW > mapSafeArea.x + mapSafeArea.w) {
          s += 50000 + (bx + estW - (mapSafeArea.x + mapSafeArea.w)) * 20;
        }
        if (by < mapSafeArea.y) s += 50000 + (mapSafeArea.y - by) * 20;
        if (by + estH > mapSafeArea.y + mapSafeArea.h) {
          s += 50000 + (by + estH - (mapSafeArea.y + mapSafeArea.h)) * 20;
        }
        for (const occ of occupied) {
          if (rectsOverlap(box, occ, 14)) s += 35000;
        }
        if (s < bestCalloutScore) {
          bestCalloutScore = s;
          bestCalloutCand = c;
        }
      }

      const finalBox: Rect = {
        x: Math.max(mapSafeArea.x, Math.min(mapSafeArea.x + mapSafeArea.w - estW, bestCalloutCand.cx - estW / 2)),
        y: Math.max(mapSafeArea.y, Math.min(mapSafeArea.y + mapSafeArea.h - estH, bestCalloutCand.cy - estH / 2)),
        w: estW,
        h: estH,
      };
      const finalCx = finalBox.x + estW / 2;
      const finalCy = finalBox.y + estH / 2;
      const connectX = Math.max(finalBox.x, Math.min(finalBox.x + finalBox.w, targetCenterX));
      const connectY = Math.max(finalBox.y, Math.min(finalBox.y + finalBox.h, targetCenterY));
      placedCallout = {
        cx: finalCx,
        cy: finalCy,
        box: finalBox,
        needsLeader: Math.hypot(connectX - targetCenterX, connectY - targetCenterY) > 18,
        connectX,
        connectY,
      };
      occupied.push(finalBox);
    }

    // 2. Place bold yellow pointer arrow clear of callout, headline, and polygon center
    if (showPointerArrow) {
      const tx = Math.min(1700, Math.max(220, targetCenterX));
      const ty = Math.min(920, Math.max(headlineSafeY + 60, targetCenterY));
      const edgePadX = Math.max(46, Math.min(96, targetPolyBox.w * 0.5 + 16));
      const edgePadY = Math.max(38, Math.min(84, targetPolyBox.h * 0.5 + 14));
      const arrowCandidates: Array<{ fx: number; fy: number; tx: number; ty: number }> = [
        { fx: tx - 320, fy: ty - 48, tx: tx - edgePadX, ty: ty - 8 },
        { fx: tx - 280, fy: ty + 120, tx: tx - edgePadX * 0.85, ty: ty + edgePadY * 0.45 },
        { fx: tx + 320, fy: ty - 48, tx: tx + edgePadX, ty: ty - 8 },
        { fx: tx + 280, fy: ty + 120, tx: tx + edgePadX * 0.85, ty: ty + edgePadY * 0.45 },
        { fx: tx - 220, fy: ty - 165, tx: tx - edgePadX * 0.7, ty: ty - edgePadY * 0.7 },
        { fx: tx + 220, fy: ty - 165, tx: tx + edgePadX * 0.7, ty: ty - edgePadY * 0.7 },
        { fx: tx - 220, fy: ty + 185, tx: tx - edgePadX * 0.65, ty: ty + edgePadY * 0.75 },
        { fx: tx + 220, fy: ty + 185, tx: tx + edgePadX * 0.65, ty: ty + edgePadY * 0.75 },
      ];
      let bestArrow = arrowCandidates[0];
      let bestArrowScore = Number.POSITIVE_INFINITY;
      for (const c of arrowCandidates) {
        let s = 0;
        if (c.fx < 72 || c.fx > 1848) s += 40000;
        if (c.fy < headlineSafeY + 26 || c.fy > 965) s += 40000;
        if (placedCallout && segmentIntersectsRect({ x: c.fx, y: c.fy }, { x: c.tx, y: c.ty }, placedCallout.box, 26)) {
          s += 30000;
        }
        // Avoid crossing the bottom-left attribution
        if (segmentIntersectsRect({ x: c.fx, y: c.fy }, { x: c.tx, y: c.ty }, { x: 0, y: 1005, w: 940, h: 75 }, 16)) {
          s += 25000;
        }
        if (s < bestArrowScore) {
          bestArrowScore = s;
          bestArrow = c;
        }
        if (s === 0) break;
      }
      placedArrow = bestArrow;
      // Reserve arrow corridor so neighbor labels never cross the arrow
      const arrMinX = Math.min(bestArrow.fx, bestArrow.tx) - 24;
      const arrMaxX = Math.max(bestArrow.fx, bestArrow.tx) + 24;
      const arrMinY = Math.min(bestArrow.fy, bestArrow.ty) - 28;
      const arrMaxY = Math.max(bestArrow.fy, bestArrow.ty) + 28;
      occupied.push({
        x: arrMinX,
        y: arrMinY,
        w: arrMaxX - arrMinX,
        h: arrMaxY - arrMinY,
      });
    }

    // 3. Place up to 3 neighbor labels strictly without overlap (omit if obstructed rather than colliding)
    for (const nc of neighborCities.slice(0, 3)) {
      if (nc.y < headlineSafeY + 18 || nc.y > 990) continue;
      if (rectsOverlap({ x: nc.x - 16, y: nc.y - 16, w: 32, h: 32 }, targetPolyBox, 18)) continue;

      const lw = Math.round(estimateTextWidth(nc.name, 38) * 1.06) + 26;
      const lh = 48;
      const cands = [
        { x: nc.x, y: nc.y - 24, anchor: "middle" as const, bx: nc.x - lw / 2, by: nc.y - 62 },
        { x: nc.x + 24, y: nc.y + 14, anchor: "start" as const, bx: nc.x + 24, by: nc.y - 24 },
        { x: nc.x - 24, y: nc.y + 14, anchor: "end" as const, bx: nc.x - 24 - lw, by: nc.y - 24 },
        { x: nc.x, y: nc.y + 56, anchor: "middle" as const, bx: nc.x - lw / 2, by: nc.y + 18 },
        { x: nc.x + 24, y: nc.y - 26, anchor: "start" as const, bx: nc.x + 24, by: nc.y - 64 },
        { x: nc.x - 24, y: nc.y - 26, anchor: "end" as const, bx: nc.x - 24 - lw, by: nc.y - 64 },
      ];

      let chosen: (typeof cands)[number] | null = null;
      for (const cand of cands) {
        if (
          cand.bx < mapSafeArea.x ||
          cand.bx + lw > mapSafeArea.x + mapSafeArea.w ||
          cand.by < mapSafeArea.y ||
          cand.by + lh > mapSafeArea.y + mapSafeArea.h
        ) {
          continue;
        }
        const candBox: Rect = { x: cand.bx, y: cand.by, w: lw, h: lh };
        const hits = occupied.some((o) => rectsOverlap(candBox, o, 14));
        const hitsArrow =
          placedArrow !== null &&
          segmentIntersectsRect(
            { x: placedArrow.fx, y: placedArrow.fy },
            { x: placedArrow.tx, y: placedArrow.ty },
            candBox,
            22
          );
        if (!hits && !hitsArrow) {
          chosen = cand;
          occupied.push(candBox);
          break;
        }
      }
      if (chosen) {
        placedNeighbors.push({
          name: nc.name,
          px: nc.x,
          py: nc.y,
          lx: chosen.x,
          ly: chosen.y,
          anchor: chosen.anchor,
        });
      }
    }
  }

  return (
    <AbsoluteFill
      style={{
        width: 1280,
        height: 720,
        background: usesBrightMap
          ? "linear-gradient(160deg, #0D6AE0 0%, #0952B8 100%)"
          : "radial-gradient(circle at 68% 52%, #17365D 0%, #0A1628 75%)",
        overflow: "hidden",
      }}
    >
      {/* Map Backdrop */}
      {isSplit ? (
        <SplitCompareBackdrops panels={splitPanels ?? []} assetBase={assetBase} />
      ) : rawBackdrop ? (
        <Img
          src={staticFile(`${assetBase}/${rawBackdrop}`)}
          style={{
            position: "absolute",
            inset: 0,
            width: "100%",
            height: "100%",
            objectFit: "cover",
            filter:
              tone === "infographic"
                ? "brightness(1.14) contrast(0.96) saturate(0.62)"
                : tone === "impact"
                  ? "brightness(0.52) contrast(1.32) saturate(0.72)"
                  : isIllustrated
                    ? "brightness(1.06) contrast(1.12) saturate(1.24)"
                    : style === "banner_impact"
                      ? "brightness(0.95) contrast(1.10) saturate(1.10)"
                      : "brightness(0.84) contrast(1.22) saturate(1.20)",
          }}
        />
      ) : null}

      {/* Administrative boundary lines: above the map, BELOW the red fill, arrows and text */}
      {usesBrightMap && !isSplit ? <BoundaryLinesLayer overlay={boundaryOverlay} width={1280} height={720} /> : null}

      {/* Land-clipped Municipality Highlight Overlays (secondary cobalt behind primary crimson) */}
      {secondaryRegionOverlayPath ? (
        <Img
          src={staticFile(`${assetBase}/${secondaryRegionOverlayPath}`)}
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
            ? "linear-gradient(180deg, rgba(6, 18, 40, 0.48) 0%, rgba(6, 18, 40, 0.14) 34%, rgba(6, 18, 40, 0.0) 52%)"
            : isBannerMode
              ? "linear-gradient(108deg, rgba(6, 12, 24, 0.42) 0%, rgba(6, 12, 24, 0.18) 55%, rgba(6, 12, 24, 0.12) 100%)"
              : "linear-gradient(108deg, rgba(6, 12, 24, 0.84) 0%, rgba(6, 12, 24, 0.52) 48%, rgba(6, 12, 24, 0.12) 100%)",
          pointerEvents: "none",
        }}
      />

      {/* Tone wash: warm paper for the infographic variant, deep navy duotone for the impact variant */}
      {tone !== "map" && !isSplit ? (
        <div
          style={{
            position: "absolute",
            inset: 0,
            background:
              tone === "infographic"
                ? "linear-gradient(90deg, rgba(250,247,240,0.92) 0%, rgba(250,247,240,0.78) 34%, rgba(250,247,240,0.18) 52%, rgba(250,247,240,0.06) 100%)"
                : "radial-gradient(ellipse 70% 70% at 70% 62%, rgba(10,22,48,0.0) 0%, rgba(6,12,30,0.55) 100%), linear-gradient(180deg, rgba(8,16,40,0.35) 0%, rgba(8,16,40,0.05) 60%)",
            pointerEvents: "none",
          }}
        />
      ) : null}

      {/* Subject spotlight: gently darken edges so the eye lands on the red region / pins first */}
      {usesBrightMap && !isSplit ? (
        <div
          style={{
            position: "absolute",
            inset: 0,
            background: `radial-gradient(ellipse 62% 58% at ${((spotlightX / 1920) * 100).toFixed(1)}% ${((spotlightY / 1080) * 100).toFixed(1)}%, rgba(0,0,0,0) 55%, rgba(4, 12, 28, 0.30) 100%)`,
            pointerEvents: "none",
          }}
        />
      ) : null}

      {/* Remote-subject inset (e.g. Okinawa): bordered window with its own seamless map */}
      {insetMap ? (
        <div
          style={{
            position: "absolute",
            left: (insetMap.x * 2) / 3,
            top: (insetMap.y * 2) / 3,
            width: (insetMap.w * 2) / 3,
            height: (insetMap.h * 2) / 3,
            border: "4px solid #FFFFFF",
            outline: "2.5px solid #0F172A",
            borderRadius: 10,
            overflow: "hidden",
            boxShadow: "0 10px 26px rgba(0,0,0,0.5)",
            zIndex: 2,
          }}
        >
          <Img
            src={staticFile(`${assetBase}/${insetMap.imagePath}`)}
            style={{ width: "100%", height: "100%", objectFit: "fill", filter: "brightness(1.06) contrast(1.1) saturate(1.2)" }}
          />
          {insetMap.label ? (
            <div
              style={{
                position: "absolute",
                left: 8,
                top: 8,
                backgroundColor: "#0F172A",
                color: "#FFFFFF",
                padding: "2px 12px",
                borderRadius: 6,
                fontFamily: TOCHI_THEME.thumbnailFontFamily,
                fontSize: 22,
                fontWeight: 900,
                letterSpacing: "0.04em",
              }}
            >
              {insetMap.label}
            </div>
          ) : null}
        </div>
      ) : null}

      {isSplit ? <SplitCompareOverlay panels={splitPanels ?? []} /> : null}

      {/* Scaled 1920x1080 GIS & Illustration Layer */}
      {!isSplit ? (
      <svg
        width={1280}
        height={720}
        viewBox="0 0 1920 1080"
        style={{ position: "absolute", inset: 0, zIndex: 3 }}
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

        {/* Secondary highlight region (crisp cobalt SVG fallback when land-clipped PNG overlay is not present) */}
        {!secondaryRegionOverlayPath && secondaryPolys.length > 0 ? (
          <g>
            {secondaryPolys.map((ring, pIdx) => {
              const d = polygonToSvgPath(ring);
              if (!d) return null;
              return (
                <g key={`sec-reg-${pIdx}`}>
                  <path d={d} fill="none" stroke="#080E18" strokeWidth={12} strokeLinejoin="round" />
                  <path d={d} fill="none" stroke="#FFFFFF" strokeWidth={7} strokeLinejoin="round" />
                  <path
                    d={d}
                    fill="rgba(37, 99, 235, 0.78)"
                    stroke="#FFFFFF"
                    strokeWidth={2.5}
                    strokeLinejoin="round"
                  />
                </g>
              );
            })}
          </g>
        ) : null}

        {/* Primary highlight region (crisp SVG polygon fallback when land-clipped PNG overlay is not present) */}
        {!targetRegionOverlayPath &&
          effectivePolygons.map((polyGroup, rIdx) => (
          <g key={`th-reg-${rIdx}`}>
            {polyGroup.map((ring, pIdx) => {
              const d = polygonToSvgPath(ring);
              if (!d) return null;
              if (isIllustrated || isBannerMode) {
                return (
                  <g key={pIdx}>
                    <path d={d} fill="none" stroke="rgba(250, 204, 21, 0.85)" strokeWidth={22} strokeLinejoin="round" />
                    <path d={d} fill="none" stroke="#060A12" strokeWidth={13} strokeLinejoin="round" />
                    <path d={d} fill="none" stroke="#FFFFFF" strokeWidth={8} strokeLinejoin="round" />
                    <path
                      d={d}
                      fill={isBannerMode ? "rgba(220, 38, 38, 0.28)" : "rgba(235, 24, 48, 0.90)"}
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

        {/* Routes (gated strictly to transit_arrow in illustrated mode; no mystery lines) */}
        {visibleRoutes.map((rt, idx) => {
          const pts = rt.points ?? [];
          if (pts.length < 2) return null;

          if (isIllustrated) {
            const d = pointsToSmoothSvgPath(pts);
            const midPt = pts[Math.floor(pts.length * 0.55)];
            const endPt = pts[pts.length - 1];
            const startPt = pts[0];
            return (
              <g key={`th-ill-rt-${idx}`}>
                <path d={d} fill="none" stroke="#0B1220" strokeWidth={22} strokeLinecap="round" strokeLinejoin="round" />
                <path d={d} fill="none" stroke="#FBBF24" strokeWidth={12} strokeLinecap="round" strokeLinejoin="round" />
                {[startPt, midPt, endPt].map((p, sIdx) => (
                  <circle
                    key={`st-${idx}-${sIdx}`}
                    cx={p.x}
                    cy={p.y}
                    r={10}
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

        {/* Optional transit badge ONLY when motif === "transit_arrow" */}
        {transitBadgePos ? (
          <TransitBadge x={transitBadgePos.x} y={transitBadgePos.y} text={transitBadgeText} />
        ) : null}

        {/* Collision-free Geographic Neighbor City Labels */}
        {useUnifiedOverlayLayout
          ? placedNeighbors.map((nb, nIdx) => (
              <g key={`nb-city-${nb.name}-${nIdx}`}>
                <circle cx={nb.px} cy={nb.py} r={9} fill="#FFFFFF" stroke="#080E18" strokeWidth={3.5} />
                <OutlinedSvgLabel
                  x={nb.lx}
                  y={nb.ly}
                  text={nb.name}
                  fontSize={38}
                  fill="#FFFFFF"
                  strokeColor="#080E18"
                  strokeWidth={11}
                  textAnchor={nb.anchor}
                />
              </g>
            ))
          : null}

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

        {/* Compare Buildings Motif: Zoned collision-free placement with leader lines to exact geographic pins */}
        {tone === "infographic" && motif === "compare_buildings"
          ? (projectedCompareItems ?? []).slice(0, 3).map((it, idx) => (
              <NumberedCityPin
                key={`info-pin-${idx}`}
                x={it.x}
                y={it.y}
                rank={compareRankByLabel.get(it.label) || idx + 1}
                name={it.label}
                labelSide={it.in_inset ? "below" : "above"}
                emphasize={(compareRankByLabel.get(it.label) || idx + 1) === 1}
              />
            ))
          : null}

        {motif === "compare_buildings" && tone !== "infographic"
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

              const safeZone: Rect = { x: 42, y: 448, w: 1836, h: 562 };
              const pinAvoids: Rect[] = [
                ...items.map((it) => ({
                  x: it.x - 70,
                  y: it.y - 70,
                  w: 140,
                  h: 140,
                })),
                ...(insetRect ? [insetRect] : []),
              ];

              const leftIdx = items.length >= 2 && items[1].x < items[0].x ? 1 : 0;
              const placements: Array<{
                item: (typeof items)[number];
                bx: number;
                by: number;
                tagSide: TagPlacementSide;
                scale: number;
                icon: BuildingIconKind;
                bounds: Rect;
                needsLeader: boolean;
              }> = [];

              const placedBoxes: Rect[] = [];
              const order = items.length >= 2 ? [leftIdx, 1 - leftIdx] : [0];

              for (const idx of order) {
                const item = items[idx];
                const isLeft = items.length >= 2 ? idx === leftIdx : item.x < 960;
                const scale = item.scale === "small" ? 0.88 : 1.02;
                const icon: BuildingIconKind = (item.icon || "building") as BuildingIconKind;
                const tagText = item.tag_text || "¥？";

                const candXs = isLeft
                  ? [
                      Math.min(480, Math.max(240, item.x - 310)),
                      Math.min(620, Math.max(260, item.x - 220)),
                      340,
                      520,
                    ]
                  : [
                      Math.max(1440, Math.min(1680, item.x + 310)),
                      Math.max(1300, Math.min(1660, item.x + 220)),
                      1580,
                      1400,
                    ];
                const candYs = [695, 750, 640, 810];
                const candSides: TagPlacementSide[] = isLeft
                  ? ["left", "top", "right"]
                  : ["right", "top", "left"];

                let bestScore = Number.POSITIVE_INFINITY;
                let bestChoice = {
                  bx: candXs[0],
                  by: candYs[0],
                  tagSide: candSides[0],
                  bounds: computeBuildingWithTagBounds({
                    x: candXs[0],
                    y: candYs[0],
                    tagText,
                    label: item.label,
                    tagSide: candSides[0],
                    scale,
                    icon,
                  }),
                };

                for (const tagSide of candSides) {
                  for (const by of candYs) {
                    for (const bx of candXs) {
                      const b = computeBuildingWithTagBounds({
                        x: bx,
                        y: by,
                        tagText,
                        label: item.label,
                        tagSide,
                        scale,
                        icon,
                      });
                      let score =
                        Math.hypot(bx - item.x, by - item.y) * 0.35 +
                        (tagSide === "top" ? 35 : 0);

                      // Enforce strict canvas & headline safe zone
                      if (b.x < safeZone.x) score += 40000 + (safeZone.x - b.x) * 20;
                      if (b.x + b.w > safeZone.x + safeZone.w) {
                        score += 40000 + (b.x + b.w - (safeZone.x + safeZone.w)) * 20;
                      }
                      if (b.y < safeZone.y) score += 40000 + (safeZone.y - b.y) * 20;
                      if (b.y + b.h > safeZone.y + safeZone.h) {
                        score += 40000 + (b.y + b.h - (safeZone.y + safeZone.h)) * 20;
                      }

                      // Keep clear of the other item's building + tag + label
                      for (const prev of placedBoxes) {
                        if (rectsOverlap(b, prev, 28)) score += 35000;
                      }
                      // Keep clear of map pins & highlighted city polygons
                      for (let pIdx = 0; pIdx < pinAvoids.length; pIdx++) {
                        if (rectsOverlap(b, pinAvoids[pIdx], 12)) {
                          score += pIdx === idx ? 12000 : 18000;
                        }
                      }

                      if (score < bestScore) {
                        bestScore = score;
                        bestChoice = { bx, by, tagSide, bounds: b };
                      }
                    }
                  }
                }

                placedBoxes.push(bestChoice.bounds);
                const needsLeader =
                  Math.hypot(bestChoice.bx - item.x, bestChoice.by + 48 - item.y) > 74;
                placements[idx] = {
                  item,
                  bx: bestChoice.bx,
                  by: bestChoice.by,
                  tagSide: bestChoice.tagSide,
                  scale,
                  icon,
                  bounds: bestChoice.bounds,
                  needsLeader,
                };
              }

              return (
                <g>
                  {/* Dark-cased leader lines connecting exact geographic pins to each building card */}
                  {placements.map((pl, idx) => {
                    if (!pl || !pl.needsLeader) return null;
                    const connectX = pl.bx >= pl.item.x ? pl.bx - 64 : pl.bx + 64;
                    const connectY = pl.by + 48;
                    const lineColor = pl.item.highlight ? "#FFD600" : "#93C5FD";
                    return (
                      <g key={`cmp-ldr-${idx}`}>
                        <line
                          x1={pl.item.x}
                          y1={pl.item.y}
                          x2={connectX}
                          y2={connectY}
                          stroke="#080E18"
                          strokeWidth={9}
                          strokeLinecap="round"
                        />
                        <line
                          x1={pl.item.x}
                          y1={pl.item.y}
                          x2={connectX}
                          y2={connectY}
                          stroke={lineColor}
                          strokeWidth={4}
                          strokeLinecap="round"
                        />
                      </g>
                    );
                  })}
                  {/* Exact geographic ground pins */}
                  {placements.map((pl, idx) =>
                    pl ? (
                      <g key={`cmp-pin-${idx}`}>
                        <circle cx={pl.item.x} cy={pl.item.y} r={14} fill="#080E18" />
                        <circle
                          cx={pl.item.x}
                          cy={pl.item.y}
                          r={9.5}
                          fill={pl.item.highlight ? "#EF4444" : "#3B82F6"}
                          stroke="#FFFFFF"
                          strokeWidth={2.5}
                        />
                      </g>
                    ) : null
                  )}
                  {/* Isometric buildings + non-overlapping comparison tags */}
                  {placements.map((pl, idx) =>
                    pl ? (
                      <IsometricBuildingWithTag
                        key={`cmp-b-${idx}`}
                        x={pl.bx}
                        y={pl.by}
                        tagText={pl.item.tag_text || "¥？"}
                        label={pl.item.label}
                        tagSide={pl.tagSide}
                        scale={pl.scale}
                        icon={pl.icon}
                        highlight={pl.item.highlight !== false}
                      />
                    ) : null
                  )}
                </g>
              );
            })()
          : null}

        {/* Bullseye pins (pattern for 2-tier banner or multi-city hubs) */}
        {motif === "bullseye_pins" || style === "banner_impact" ? (
          pins.length >= 2 ? (
            <g>
              {pins.map((pin) => (
                <NumberedCityPin
                  key={`npin-${pin.rank}`}
                  x={pin.x}
                  y={pin.y}
                  rank={pin.rank}
                  name={pin.name}
                  labelSide={pinLabelPlacements.find((pl) => pl.rank === pin.rank)?.side ?? "above"}
                  emphasize={pin.rank === 1}
                />
              ))}
            </g>
          ) : (
            <g>
              {(usesBrightMap
                ? [{ name: targetPlace, x: pins[0]?.x ?? focusX, y: pins[0]?.y ?? focusY }]
                : markers.length > 0
                  ? markers.slice(0, 5)
                  : [{ name: targetPlace, x: focusX, y: focusY }]
              )
                .filter((mk) => mk.x >= 40 && mk.x <= 1880 && mk.y >= 40 && mk.y <= 1040)
                .map((mk, idx) => (
                  <BullseyeTargetPin key={`bpin-${idx}`} x={mk.x} y={mk.y} r={idx === 0 ? 30 : 22} />
                ))}
            </g>
          )
        ) : null}

        {/* Bold Yellow Directional Pointer Arrow pointing cleanly at target region (collision-aware) */}
        {useUnifiedOverlayLayout && placedArrow ? (
          <BoldYellowPointerArrow
            fromX={placedArrow.fx}
            fromY={placedArrow.fy}
            toX={placedArrow.tx}
            toY={placedArrow.ty}
          />
        ) : showPointerArrow && !useUnifiedOverlayLayout ? (
          <BoldYellowPointerArrow
            fromX={Math.max(120, focusX - 310)}
            fromY={Math.min(920, focusY - 64)}
            toX={focusX - 48}
            toY={focusY - 10}
          />
        ) : null}

        {/* Spotlight Ring + High-Contrast Callout Pill for Target Region */}
        {motif !== "compare_buildings" && motif !== "bullseye_pins" && style !== "banner_impact" ? (
          <>
            {!isIllustrated ? (
              <>
                <circle
                  cx={targetCenterX}
                  cy={targetCenterY}
                  r={68}
                  fill="rgba(220, 38, 38, 0.24)"
                  stroke="#FFD600"
                  strokeWidth={5}
                  strokeDasharray="16 10"
                />
                <circle cx={targetCenterX} cy={targetCenterY} r={18} fill="#DC2626" stroke="#FFFFFF" strokeWidth={5} />
              </>
            ) : motif !== "city_skyscrapers" ? (
              <>
                {targetPolyBox.w < 240 && targetPolyBox.h < 240 ? (
                  <g>
                    <circle
                      cx={targetCenterX}
                      cy={targetCenterY}
                      r={Math.max(76, Math.round(Math.hypot(targetPolyBox.w, targetPolyBox.h) * 0.54 + 22))}
                      fill="none"
                      stroke="#080E18"
                      strokeWidth={11}
                      strokeDasharray="18 12"
                    />
                    <circle
                      cx={targetCenterX}
                      cy={targetCenterY}
                      r={Math.max(76, Math.round(Math.hypot(targetPolyBox.w, targetPolyBox.h) * 0.54 + 22))}
                      fill="none"
                      stroke="#FACC15"
                      strokeWidth={5.5}
                      strokeDasharray="18 12"
                    />
                  </g>
                ) : null}
                <circle cx={targetCenterX} cy={targetCenterY} r={14} fill="#FFFFFF" stroke="#0B1220" strokeWidth={5} />
              </>
            ) : null}

            {calloutText ? (
              useUnifiedOverlayLayout && placedCallout ? (
                <g>
                  {placedCallout.needsLeader ? (
                    <g>
                      <line
                        x1={targetCenterX}
                        y1={targetCenterY}
                        x2={placedCallout.connectX}
                        y2={placedCallout.connectY}
                        stroke="#080E18"
                        strokeWidth={9}
                        strokeLinecap="round"
                      />
                      <line
                        x1={targetCenterX}
                        y1={targetCenterY}
                        x2={placedCallout.connectX}
                        y2={placedCallout.connectY}
                        stroke="#FACC15"
                        strokeWidth={4.5}
                        strokeLinecap="round"
                      />
                    </g>
                  ) : null}
                  <rect
                    x={placedCallout.box.x}
                    y={placedCallout.box.y}
                    width={placedCallout.box.w}
                    height={placedCallout.box.h}
                    rx={14}
                    fill="rgba(9, 17, 31, 0.94)"
                    stroke="#FACC15"
                    strokeWidth={4}
                  />
                  <text
                    x={placedCallout.cx}
                    y={placedCallout.cy + 14}
                    textAnchor="middle"
                    fill="#FFFFFF"
                    fontSize={42}
                    fontWeight={900}
                    fontFamily={TOCHI_THEME.thumbnailFontFamily}
                    letterSpacing="0.04em"
                  >
                    {calloutText}
                  </text>
                </g>
              ) : isIllustrated ? (
                <OutlinedSvgLabel
                  x={Math.min(1680, Math.max(240, focusX))}
                  y={Math.min(970, focusY + 78)}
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
      ) : null}

      {/* Prefecture / municipality name labels: above red fill & arrows, below the headline */}
      {usesBrightMap && !isSplit ? <BoundaryLabelsLayer overlay={boundaryOverlay} width={1280} height={720} /> : null}

      {/* Optional top-left red pill badge in outlined modes (highlights '〇選' listicle count too) */}
      {!isBannerMode && badgeText ? (
        <div
          style={{
            position: "absolute",
            left: 44,
            top: 26,
            backgroundColor: /[0-9０-９]+選/.test(badgeText) ? "#FFD600" : "#DC2626",
            color: /[0-9０-９]+選/.test(badgeText) ? "#0F172A" : "#FFFFFF",
            border: /[0-9０-９]+選/.test(badgeText) ? "3.5px solid #0F172A" : "3px solid #FFFFFF",
            borderRadius: /[0-9０-９]+選/.test(badgeText) ? 999 : 10,
            padding: "4px 24px",
            fontFamily: TOCHI_THEME.thumbnailFontFamily,
            fontSize: 32,
            fontWeight: 900,
            letterSpacing: "0.04em",
            boxShadow: "0 8px 20px rgba(0, 0, 0, 0.55)",
            zIndex: 14,
          }}
        >
          {badgeText}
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
          hasBadge={Boolean(badgeText)}
        />
      )}

      {/* Infographic stat cards (left-bottom; the map is framed to the right of them) */}
      {tone === "infographic" && !isSplit ? (
        <InfographicPanel
          cards={
            (projectedCompareItems ?? []).length > 0
              ? rankCardsByValue((projectedCompareItems ?? []).slice(0, 3).map((it) => ({ label: it.label, value: it.tag_text || "" })))
              : (projectedPins ?? []).slice(0, 5).map((p) => ({ rank: p.rank, label: p.name, value: "" }))
          }
          fallbackValue={spec.emphasis_word || spec.map_callout || ""}
          fallbackLabel={spec.map_callout || targetPlace}
        />
      ) : null}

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
