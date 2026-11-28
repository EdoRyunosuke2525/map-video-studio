import { MAP_THEME } from "../theme";
import { ProjectedRegionPolygon } from "../types";
import { curvedArrowPath } from "./geoPath";

export interface Rect {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface Point {
  x: number;
  y: number;
}

export function rectsOverlap(a: Rect, b: Rect, pad = 0): boolean {
  return !(
    a.x + a.w + pad <= b.x ||
    b.x + b.w + pad <= a.x ||
    a.y + a.h + pad <= b.y ||
    b.y + b.h + pad <= a.y
  );
}

function ccw(a: Point, b: Point, c: Point): number {
  return (c.y - a.y) * (b.x - a.x) - (b.y - a.y) * (c.x - a.x);
}

export function segmentsIntersect(a1: Point, a2: Point, b1: Point, b2: Point): boolean {
  const d1 = ccw(a1, a2, b1);
  const d2 = ccw(a1, a2, b2);
  const d3 = ccw(b1, b2, a1);
  const d4 = ccw(b1, b2, a2);
  if (((d1 > 0 && d2 < 0) || (d1 < 0 && d2 > 0)) && ((d3 > 0 && d4 < 0) || (d3 < 0 && d4 > 0))) {
    return true;
  }
  return false;
}

export function segmentIntersectsRect(p1: Point, p2: Point, rect: Rect, pad = 0): boolean {
  const rx1 = rect.x - pad;
  const ry1 = rect.y - pad;
  const rx2 = rect.x + rect.w + pad;
  const ry2 = rect.y + rect.h + pad;

  const minX = Math.min(p1.x, p2.x);
  const maxX = Math.max(p1.x, p2.x);
  const minY = Math.min(p1.y, p2.y);
  const maxY = Math.max(p1.y, p2.y);
  if (maxX < rx1 || minX > rx2 || maxY < ry1 || minY > ry2) {
    return false;
  }

  const p1In = p1.x >= rx1 && p1.x <= rx2 && p1.y >= ry1 && p1.y <= ry2;
  const p2In = p2.x >= rx1 && p2.x <= rx2 && p2.y >= ry1 && p2.y <= ry2;
  if (p1In || p2In) return true;

  const tl = { x: rx1, y: ry1 };
  const tr = { x: rx2, y: ry1 };
  const br = { x: rx2, y: ry2 };
  const bl = { x: rx1, y: ry2 };
  return (
    segmentsIntersect(p1, p2, tl, tr) ||
    segmentsIntersect(p1, p2, tr, br) ||
    segmentsIntersect(p1, p2, br, bl) ||
    segmentsIntersect(p1, p2, bl, tl)
  );
}

export function estimateTextWidth(text: string, fontSize: number): number {
  let width = 0;
  for (const ch of text) {
    const code = ch.charCodeAt(0);
    if (code <= 0x7f || (code >= 0xff61 && code <= 0xff9f)) {
      width += fontSize * 0.58;
    } else {
      width += fontSize * 1.04;
    }
  }
  return Math.ceil(width);
}

export function wrapLabelText(
  text: string,
  maxWidthPx: number,
  fontSize: number,
  maxLines = 2
): string[] {
  const clean = (text || "").trim();
  if (!clean) return [""];
  if (estimateTextWidth(clean, fontSize) <= maxWidthPx || maxLines <= 1) {
    return [clean];
  }

  const lines: string[] = [];
  let remaining = clean;

  while (remaining.length > 0 && lines.length < maxLines - 1) {
    if (estimateTextWidth(remaining, fontSize) <= maxWidthPx) {
      break;
    }
    let bestBreak = -1;
    let accum = "";
    for (let i = 0; i < remaining.length; i++) {
      accum += remaining[i];
      if (estimateTextWidth(accum, fontSize) > maxWidthPx) {
        if (bestBreak < 1) bestBreak = Math.max(1, i);
        break;
      }
      const ch = remaining[i];
      const next = remaining[i + 1] ?? "";
      if (next === "（" || next === "(") {
        bestBreak = i + 1;
      } else if (ch === " " || ch === "・" || ch === "、") {
        bestBreak = i + 1;
      }
    }
    const splitAt = bestBreak > 0 ? bestBreak : Math.max(1, Math.floor(remaining.length / 2));
    lines.push(remaining.slice(0, splitAt).trim());
    remaining = remaining.slice(splitAt).trim();
  }

  if (remaining) {
    lines.push(remaining);
  }
  return lines;
}

function clampBoxToBounds(x: number, y: number, w: number, h: number, bounds: Rect): { x: number; y: number } {
  const maxX = Math.max(bounds.x, bounds.x + bounds.w - w);
  const maxY = Math.max(bounds.y, bounds.y + bounds.h - h);
  return {
    x: Math.max(bounds.x, Math.min(maxX, x)),
    y: Math.max(bounds.y, Math.min(maxY, y)),
  };
}

function nearestAnchorOnRect(pt: Point, rect: Rect): Point {
  return {
    x: Math.max(rect.x, Math.min(rect.x + rect.w, pt.x)),
    y: Math.max(rect.y, Math.min(rect.y + rect.h, pt.y)),
  };
}

export interface MapMarkerInput {
  name: string;
  kind: string;
  x: number;
  y: number;
}

export interface MapRouteInput {
  label: string;
  kind: string;
  mode_label?: string;
  curved?: boolean;
  points?: Array<{ x: number; y: number }>;
  sampledPoints?: Point[];
}

export interface SolvedMapLabel {
  index: number;
  lines: string[];
  fontSize: number;
  box: Rect;
  anchor: Point;
  target: Point;
  needsLeader: boolean;
}

export interface SolveMapLabelsResult {
  markers: SolvedMapLabel[];
  routes: SolvedMapLabel[];
}

export function solveMapLabels(params: {
  markers: MapMarkerInput[];
  routes?: MapRouteInput[];
  obstacles?: Rect[];
  bounds?: Rect;
  primaryFontSize?: number;
  secondaryFontSize?: number;
  routeFontSize?: number;
}): SolveMapLabelsResult {
  const {
    markers,
    routes = [],
    obstacles = [],
    bounds = { x: 96, y: 148, w: 1728, h: 710 },
    primaryFontSize = 28,
    secondaryFontSize = 25,
    routeFontSize = 23,
  } = params;

  const placedRects: Rect[] = [];
  const leaderSegments: Array<[Point, Point]> = [];

  const pinRects: Rect[] = markers.map((mk, idx) => {
    const r = idx === 0 ? 22 : 16;
    return { x: mk.x - r, y: mk.y - r, w: r * 2, h: r * 2 };
  });

  const routeSegments: Array<[Point, Point]> = [];
  const arrowSegments: Array<[Point, Point]> = [];
  const arrowHeadRects: Rect[] = [];

  for (const rt of routes) {
    const pts = rt.sampledPoints && rt.sampledPoints.length >= 2 ? rt.sampledPoints : rt.points ?? [];
    if (pts.length < 2) continue;

    if (rt.kind === "vector_arrow") {
      let curvePts = rt.sampledPoints;
      let tipPt = pts[pts.length - 1];
      if (!curvePts || curvePts.length < 2) {
        const arrowRes = curvedArrowPath(pts[0], pts[pts.length - 1], Boolean(rt.curved), { obstacles });
        curvePts = arrowRes.samplePoints;
        tipPt = arrowRes.tip;
      }
      for (let i = 0; i < curvePts.length - 1; i++) {
        arrowSegments.push([
          { x: curvePts[i].x, y: curvePts[i].y },
          { x: curvePts[i + 1].x, y: curvePts[i + 1].y },
        ]);
      }
      arrowHeadRects.push({ x: tipPt.x - 20, y: tipPt.y - 20, w: 40, h: 40 });
    } else {
      for (let i = 0; i < pts.length - 1; i++) {
        routeSegments.push([
          { x: pts[i].x, y: pts[i].y },
          { x: pts[i + 1].x, y: pts[i + 1].y },
        ]);
      }
    }
  }

  const markerResults: SolvedMapLabel[] = new Array(markers.length);
  const markerOrder = markers.map((_, i) => i);

  for (const idx of markerOrder) {
    const mk = markers[idx];
    const isPrimary = idx === 0;
    const fontSize = isPrimary ? primaryFontSize : secondaryFontSize;
    const lines = wrapLabelText(mk.name, 330, fontSize, 2);
    const maxTextW = Math.max(...lines.map((ln) => estimateTextWidth(ln, fontSize)));
    const glyphPad = 36;
    const boxW = Math.max(136, maxTextW + glyphPad + 30);
    const lineH = Math.round(fontSize * 1.28);
    const boxH = lines.length * lineH + 16;

    const candidates: Array<{ x: number; y: number; needsLeader: boolean }> = [];

    // Ring 1: tight 8-directional placement around pin (no leader needed)
    const gap1 = isPrimary ? 24 : 18;
    const ring1: Array<[number, number]> = [
      [mk.x + gap1, mk.y - boxH / 2],
      [mk.x + gap1, mk.y - boxH - gap1 * 0.5],
      [mk.x + gap1, mk.y + gap1 * 0.5],
      [mk.x - boxW / 2, mk.y - boxH - gap1],
      [mk.x - boxW / 2, mk.y + gap1],
      [mk.x - boxW - gap1, mk.y - boxH / 2],
      [mk.x - boxW - gap1, mk.y - boxH - gap1 * 0.5],
      [mk.x - boxW - gap1, mk.y + gap1 * 0.5],
    ];
    for (const [cx, cy] of ring1) {
      candidates.push({ x: cx, y: cy, needsLeader: false });
    }

    // Rings 2-7: radial leader callout placements
    const radialSpecs = [
      { dist: 64, steps: 16 },
      { dist: 120, steps: 16 },
      { dist: 184, steps: 16 },
      { dist: 252, steps: 16 },
      { dist: 324, steps: 16 },
      { dist: 400, steps: 16 },
    ];
    for (const spec of radialSpecs) {
      for (let s = 0; s < spec.steps; s++) {
        const angle = (s / spec.steps) * Math.PI * 2;
        const dx = Math.cos(angle);
        const dy = Math.sin(angle);
        // Push box outward from pin along radial direction
        const anchorOffsetX = dx * spec.dist;
        const anchorOffsetY = dy * spec.dist;
        const bx = mk.x + anchorOffsetX - (dx < -0.25 ? boxW : dx > 0.25 ? 0 : boxW / 2);
        const by = mk.y + anchorOffsetY - (dy < -0.25 ? boxH : dy > 0.25 ? 0 : boxH / 2);
        candidates.push({ x: bx, y: by, needsLeader: true });
      }
    }

    let bestScore = Number.POSITIVE_INFINITY;
    let bestBox: Rect = { x: mk.x + 22, y: mk.y - boxH / 2, w: boxW, h: boxH };
    let bestNeedsLeader = false;

    const evalMarkerCand = (candX: number, candY: number, needsLeader: boolean) => {
      const clamped = clampBoxToBounds(candX, candY, boxW, boxH, bounds);
      const box: Rect = { x: clamped.x, y: clamped.y, w: boxW, h: boxH };
      const anchor = nearestAnchorOnRect(mk, box);
      const dist = Math.hypot(anchor.x - mk.x, anchor.y - mk.y);

      let score = dist * 1.15 + (needsLeader ? 24 : 0);

      for (const prev of placedRects) {
        if (rectsOverlap(box, prev, 12)) score += 18000;
      }
      for (const obs of obstacles) {
        if (rectsOverlap(box, obs, 10)) score += 14000;
      }
      for (let pIdx = 0; pIdx < pinRects.length; pIdx++) {
        if (rectsOverlap(box, pinRects[pIdx], 10)) {
          score += pIdx === idx ? 12000 : 10000;
        }
      }
      for (const [ap1, ap2] of arrowSegments) {
        if (segmentIntersectsRect(ap1, ap2, box, 18)) {
          score += 24000;
        }
      }
      for (const ah of arrowHeadRects) {
        if (rectsOverlap(box, ah, 14)) {
          score += 20000;
        }
      }
      for (const [rp1, rp2] of routeSegments) {
        if (segmentIntersectsRect(rp1, rp2, box, 14)) {
          score += 16000;
        }
      }
      if (dist > 28) {
        for (const [ap1, ap2] of arrowSegments) {
          if (segmentsIntersect(mk, anchor, ap1, ap2)) score += 2600;
        }
        for (const prev of placedRects) {
          if (segmentIntersectsRect(mk, anchor, prev, 4)) score += 1200;
        }
        for (let pIdx = 0; pIdx < pinRects.length; pIdx++) {
          if (pIdx !== idx && segmentIntersectsRect(mk, anchor, pinRects[pIdx], 4)) {
            score += 1000;
          }
        }
        for (const [lp1, lp2] of leaderSegments) {
          if (segmentsIntersect(mk, anchor, lp1, lp2)) score += 800;
        }
      }

      if (score < bestScore) {
        bestScore = score;
        bestBox = box;
        bestNeedsLeader = dist > 26;
      }
    };

    for (const cand of candidates) {
      evalMarkerCand(cand.x, cand.y, cand.needsLeader);
    }

    // Wide grid fallback when all radial rings collide with arrows/routes/labels
    if (bestScore >= 10000) {
      for (const dy of [-260, -180, -100, 100, 180, 260]) {
        for (const dx of [-520, -360, -200, 200, 360, 520]) {
          evalMarkerCand(mk.x + dx - boxW / 2, mk.y + dy - boxH / 2, true);
        }
      }
    }

    const finalAnchor = nearestAnchorOnRect(mk, bestBox);
    placedRects.push(bestBox);
    if (bestNeedsLeader) {
      leaderSegments.push([{ x: mk.x, y: mk.y }, finalAnchor]);
    }
    markerResults[idx] = {
      index: idx,
      lines,
      fontSize,
      box: bestBox,
      anchor: finalAnchor,
      target: { x: mk.x, y: mk.y },
      needsLeader: bestNeedsLeader,
    };
  }

  // Solve route labels against all placed marker labels, pins, routes, and UI obstacles
  const routeResults: SolvedMapLabel[] = [];
  for (let rIdx = 0; rIdx < routes.length; rIdx++) {
    const rt = routes[rIdx];
    const pts = rt.sampledPoints && rt.sampledPoints.length >= 2 ? rt.sampledPoints : rt.points ?? [];
    if (pts.length < 2) continue;

    const fullText = rt.mode_label ? `${rt.label} (${rt.mode_label})` : rt.label;
    const lines = wrapLabelText(fullText, 270, routeFontSize, 3);
    const maxTextW = Math.max(...lines.map((ln) => estimateTextWidth(ln, routeFontSize)));
    const boxW = Math.max(150, maxTextW + 32);
    const lineH = Math.round(routeFontSize * 1.24);
    const boxH = lines.length * lineH + 14;

    const tSamples = [0.5, 0.35, 0.65, 0.25, 0.75, 0.15, 0.85];
    const perpOffsets = [0, -48, 48, -96, 96, -150, 150, -210, 210, -280, 280, -360, 360, -440, 440];
    const routeMidPt = pts[Math.floor(pts.length / 2)];

    let bestScore = Number.POSITIVE_INFINITY;
    let bestBox: Rect = { x: pts[0].x, y: pts[0].y - boxH - 16, w: boxW, h: boxH };
    let bestTarget: Point = { x: pts[0].x, y: pts[0].y };
    let bestNeedsLeader = false;

    const evalRouteCandidate = (cx: number, cy: number, px: number, py: number, tPenalty: number) => {
      const clamped = clampBoxToBounds(cx - boxW / 2, cy - boxH / 2, boxW, boxH, bounds);
      const box: Rect = { x: clamped.x, y: clamped.y, w: boxW, h: boxH };
      const anchor = nearestAnchorOnRect({ x: px, y: py }, box);
      const dist = Math.hypot(anchor.x - px, anchor.y - py);

      let score = tPenalty + dist * 0.9;
      for (const prev of placedRects) {
        if (rectsOverlap(box, prev, 12)) score += 18000;
      }
      for (const obs of obstacles) {
        if (rectsOverlap(box, obs, 10)) score += 14000;
      }
      for (const pin of pinRects) {
        if (rectsOverlap(box, pin, 10)) score += 12000;
      }
      for (const [ap1, ap2] of arrowSegments) {
        if (segmentIntersectsRect(ap1, ap2, box, 18)) score += 24000;
      }
      for (const ah of arrowHeadRects) {
        if (rectsOverlap(box, ah, 14)) score += 20000;
      }
      for (const [rp1, rp2] of routeSegments) {
        if (segmentIntersectsRect(rp1, rp2, box, 14)) score += 16000;
      }
      for (const [lp1, lp2] of leaderSegments) {
        if (segmentsIntersect({ x: px, y: py }, anchor, lp1, lp2)) score += 800;
      }

      if (score < bestScore) {
        bestScore = score;
        bestBox = box;
        bestTarget = { x: px, y: py };
        bestNeedsLeader = dist > 20;
      }
    };

    for (const t of tSamples) {
      const segFloat = t * (pts.length - 1);
      const segIdx = Math.min(pts.length - 2, Math.max(0, Math.floor(segFloat)));
      const localT = segFloat - segIdx;
      const p0 = pts[segIdx];
      const p1 = pts[segIdx + 1];
      const px = p0.x + (p1.x - p0.x) * localT;
      const py = p0.y + (p1.y - p0.y) * localT;
      const segDx = p1.x - p0.x;
      const segDy = p1.y - p0.y;
      const segLen = Math.max(1, Math.hypot(segDx, segDy));
      const nx = -segDy / segLen;
      const ny = segDx / segLen;

      for (const offset of perpOffsets) {
        evalRouteCandidate(px + nx * offset, py + ny * offset, px, py, Math.abs(t - 0.5) * 140);
      }
    }

    if (bestScore >= 12000) {
      for (const dy of [-220, -140, -70, 70, 140, 220]) {
        for (const dx of [-520, -380, -240, 240, 380, 520]) {
          evalRouteCandidate(routeMidPt.x + dx, routeMidPt.y + dy, routeMidPt.x, routeMidPt.y, 120);
        }
      }
    }

    const finalAnchor = nearestAnchorOnRect(bestTarget, bestBox);
    placedRects.push(bestBox);
    if (bestNeedsLeader) {
      leaderSegments.push([bestTarget, finalAnchor]);
    }
    routeResults.push({
      index: rIdx,
      lines,
      fontSize: routeFontSize,
      box: bestBox,
      anchor: finalAnchor,
      target: bestTarget,
      needsLeader: bestNeedsLeader,
    });
  }

  return { markers: markerResults, routes: routeResults };
}

export interface LinePointInput {
  x: number;
  y: number;
  label: string;
  valueText: string;
  highlight: boolean;
}

export interface LineAnnotationInput {
  label: string;
  text: string;
  color?: "yellow" | "red" | "cyan";
}

export interface SolvedLineFlag {
  pointIndex: number;
  pointX: number;
  pointY: number;
  box: Rect;
  text: string;
  color?: "yellow" | "red" | "cyan";
}

export interface SolvedLineValue {
  pointIndex: number;
  box: Rect;
  fontSize: number;
  text: string;
  highlight: boolean;
}

export interface SolvedLineChartLayout {
  flags: SolvedLineFlag[];
  values: SolvedLineValue[];
}

export function solveLineChartLayout(params: {
  points: LinePointInput[];
  annotations: LineAnnotationInput[];
  plotBounds: { left: number; right: number; top: number; bottom: number };
  flagZoneTop: number;
  valueFontSize?: number;
  highlightFontSize?: number;
  flagFontSize?: number;
}): SolvedLineChartLayout {
  const {
    points,
    annotations,
    plotBounds,
    flagZoneTop,
    valueFontSize = 26,
    highlightFontSize = 36,
    flagFontSize = 22,
  } = params;

  const flags: SolvedLineFlag[] = [];
  const placedFlagBoxes: Rect[] = [];
  const poleSegments: Array<[Point, Point]> = [];

  // 1. Place turning-point flags in up to 2 dedicated lanes ABOVE plotBounds.top
  const matchedAnns = annotations
    .map((ann) => ({
      ann,
      ptIdx: points.findIndex((p) => p.label === ann.label),
    }))
    .filter((entry) => entry.ptIdx >= 0)
    .sort((a, b) => points[a.ptIdx].x - points[b.ptIdx].x);

  const laneYs = [flagZoneTop, flagZoneTop + 52, flagZoneTop + 104];
  const flagBoxH = 44;

  for (const { ann, ptIdx } of matchedAnns) {
    const pt = points[ptIdx];
    const boxW = Math.max(168, estimateTextWidth(ann.text, flagFontSize) + 42);
    const minX = plotBounds.left;
    const maxX = Math.max(minX, plotBounds.right - boxW);

    let chosenBox: Rect | null = null;
    for (const laneY of laneYs) {
      const preferredOffsets = [16, -boxW - 16, -boxW / 2, 56, -boxW - 56, 112, -boxW - 112];
      for (const off of preferredOffsets) {
        const bx = Math.max(minX, Math.min(maxX, pt.x + off));
        const cand: Rect = { x: bx, y: laneY, w: boxW, h: flagBoxH };
        if (!placedFlagBoxes.some((prev) => rectsOverlap(cand, prev, 10))) {
          chosenBox = cand;
          break;
        }
      }
      if (chosenBox) break;
    }

    if (!chosenBox) {
      // Shift horizontally both left and right across lanes until clear
      for (const laneY of laneYs) {
        for (let step = 1; step <= 14; step++) {
          for (const dir of [1, -1]) {
            const bx = Math.max(minX, Math.min(maxX, pt.x - boxW / 2 + dir * step * 44));
            const cand: Rect = { x: bx, y: laneY, w: boxW, h: flagBoxH };
            if (!placedFlagBoxes.some((prev) => rectsOverlap(cand, prev, 8))) {
              chosenBox = cand;
              break;
            }
          }
          if (chosenBox) break;
        }
        if (chosenBox) break;
      }
      if (!chosenBox) {
        chosenBox = { x: Math.max(minX, Math.min(maxX, pt.x - boxW / 2)), y: laneYs[1], w: boxW, h: flagBoxH };
      }
    }

    placedFlagBoxes.push(chosenBox);
    flags.push({
      pointIndex: ptIdx,
      pointX: pt.x,
      pointY: pt.y,
      box: chosenBox,
      text: ann.text,
      color: ann.color,
    });
    poleSegments.push([
      { x: pt.x, y: pt.y - 12 },
      { x: pt.x, y: chosenBox.y + chosenBox.h / 2 },
    ]);
  }

  // 2. Place data point values avoiding dots, trend segments, flag poles, and each other
  const dotRects: Rect[] = points.map((p) => ({ x: p.x - 16, y: p.y - 16, w: 32, h: 32 }));
  const trendSegments: Array<[Point, Point]> = [];
  for (let i = 0; i < points.length - 1; i++) {
    trendSegments.push([
      { x: points[i].x, y: points[i].y },
      { x: points[i + 1].x, y: points[i + 1].y },
    ]);
  }

  const order = [
    ...points.map((p, i) => ({ p, i })).filter((e) => e.p.highlight),
    ...points.map((p, i) => ({ p, i })).filter((e) => !e.p.highlight),
  ].map((e) => e.i);

  const placedValueBoxes: Rect[] = [...placedFlagBoxes];
  const values: SolvedLineValue[] = new Array(points.length);
  const fullBounds: Rect = {
    x: plotBounds.left - 24,
    y: plotBounds.top - 10,
    w: plotBounds.right - plotBounds.left + 48,
    h: plotBounds.bottom - plotBounds.top + 10,
  };

  for (const idx of order) {
    const pt = points[idx];
    const fontSize = pt.highlight ? highlightFontSize : valueFontSize;
    const boxW = estimateTextWidth(pt.valueText, fontSize) + 20;
    const boxH = Math.round(fontSize * 1.24) + 8;

    const slots: Array<{ x: number; y: number; prefPenalty: number }> = [
      { x: pt.x - boxW / 2, y: pt.y - boxH - 18, prefPenalty: 0 },
      { x: pt.x - boxW / 2, y: pt.y + 18, prefPenalty: 6 },
      { x: pt.x - boxW - 18, y: pt.y - boxH - 10, prefPenalty: 16 },
      { x: pt.x + 18, y: pt.y - boxH - 10, prefPenalty: 16 },
      { x: pt.x - boxW - 18, y: pt.y + 12, prefPenalty: 22 },
      { x: pt.x + 18, y: pt.y + 12, prefPenalty: 22 },
      { x: pt.x - boxW / 2, y: pt.y - boxH - 50, prefPenalty: 55 },
      { x: pt.x - boxW / 2, y: pt.y + 50, prefPenalty: 55 },
    ];

    let bestScore = Number.POSITIVE_INFINITY;
    let bestBox: Rect = { x: pt.x - boxW / 2, y: pt.y - boxH - 18, w: boxW, h: boxH };

    for (const slot of slots) {
      const clamped = clampBoxToBounds(slot.x, slot.y, boxW, boxH, fullBounds);
      const box: Rect = { x: clamped.x, y: clamped.y, w: boxW, h: boxH };
      let score = slot.prefPenalty;

      for (const prev of placedValueBoxes) {
        if (rectsOverlap(box, prev, 6)) score += 10000;
      }
      for (const dot of dotRects) {
        if (rectsOverlap(box, dot, 4)) score += 6000;
      }
      for (const [fp1, fp2] of poleSegments) {
        if (segmentIntersectsRect(fp1, fp2, box, 4)) score += 3500;
      }
      for (const [tp1, tp2] of trendSegments) {
        if (segmentIntersectsRect(tp1, tp2, box, 4)) score += 3000;
      }

      if (score < bestScore) {
        bestScore = score;
        bestBox = box;
      }
    }

    placedValueBoxes.push(bestBox);
    values[idx] = {
      pointIndex: idx,
      box: bestBox,
      fontSize,
      text: pt.valueText,
      highlight: pt.highlight,
    };
  }

  return { flags, values };
}

export interface SolvedBarAnnotation {
  barIndex: number;
  cx: number;
  targetY: number;
  box: Rect;
  text: string;
  color?: "yellow" | "red" | "cyan";
}

export function solveBarAnnotations(params: {
  bars: Array<{
    barIndex: number;
    cx: number;
    targetY: number;
    text: string;
    color?: "yellow" | "red" | "cyan";
  }>;
  bounds: { left: number; right: number; top: number };
  fontSize?: number;
}): SolvedBarAnnotation[] {
  const { bars, bounds, fontSize = 20 } = params;
  const placed: Rect[] = [];
  const results: SolvedBarAnnotation[] = [];
  const lanes = [bounds.top, bounds.top + 42];
  const boxH = 36;

  for (const item of [...bars].sort((a, b) => a.cx - b.cx)) {
    const boxW = Math.max(152, estimateTextWidth(item.text, fontSize) + 32);
    const minX = bounds.left;
    const maxX = Math.max(minX, bounds.right - boxW);

    let chosen: Rect | null = null;
    for (const laneY of lanes) {
      const bx = Math.max(minX, Math.min(maxX, item.cx - boxW / 2));
      const cand: Rect = { x: bx, y: laneY, w: boxW, h: boxH };
      if (!placed.some((p) => rectsOverlap(cand, p, 10))) {
        chosen = cand;
        break;
      }
    }
    if (!chosen) {
      const laneY = lanes[1];
      let bx = Math.max(minX, Math.min(maxX, item.cx - boxW / 2));
      for (let s = 0; s < 10; s++) {
        const cand: Rect = { x: bx, y: laneY, w: boxW, h: boxH };
        if (!placed.some((p) => rectsOverlap(cand, p, 8))) {
          chosen = cand;
          break;
        }
        bx = Math.min(maxX, bx + 40);
      }
      if (!chosen) {
        chosen = { x: Math.max(minX, Math.min(maxX, item.cx - boxW / 2)), y: laneY, w: boxW, h: boxH };
      }
    }

    placed.push(chosen);
    results.push({
      barIndex: item.barIndex,
      cx: item.cx,
      targetY: item.targetY,
      box: chosen,
      text: item.text,
      color: item.color,
    });
  }
  return results;
}

export interface TimelineCardInput {
  year: string;
  title: string;
  detail?: string;
  highlight: boolean;
  tickX: number;
}

export interface SolvedTimelineCard {
  index: number;
  tickX: number;
  titleLines: string[];
  detailText: string;
  box: Rect;
  tier: 0 | 1;
}

export function solveTimelineCards(params: {
  events: TimelineCardInput[];
  axisY: number;
  bounds?: { left: number; right: number };
  titleFontSize?: number;
  count?: number;
}): SolvedTimelineCard[] {
  const {
    events,
    axisY,
    bounds = { left: 56, right: 1864 },
    titleFontSize = 27,
    count = events.length,
  } = params;

  const showDetail = count <= 4;
  const items = events.map((ev, idx) => {
    const titleLines = wrapLabelText(ev.title, 280, titleFontSize, 2);
    const maxLineW = Math.max(
      estimateTextWidth(ev.year, 20),
      ...titleLines.map((ln) => estimateTextWidth(ln, titleFontSize)),
      showDetail && ev.detail ? estimateTextWidth(ev.detail.slice(0, 18), 20) : 0
    );
    const cardW = Math.min(340, Math.max(210, maxLineW + 46));
    const cardH =
      42 + titleLines.length * Math.round(titleFontSize * 1.25) + (showDetail && ev.detail ? 30 : 12);
    const tier: 0 | 1 = (idx % 2 === 0 ? 0 : 1);
    const centerY = tier === 0 ? axisY - 122 : axisY - 274;
    const minY = 132;
    const maxY = axisY - 18 - cardH;
    const cardY = Math.max(minY, Math.min(maxY, centerY - cardH / 2));
    const minX = bounds.left;
    const maxX = Math.max(minX, bounds.right - cardW);
    const x = Math.max(minX, Math.min(maxX, ev.tickX - cardW / 2));
    return {
      index: idx,
      tickX: ev.tickX,
      titleLines,
      detailText: showDetail && ev.detail ? ev.detail.slice(0, 18) : "",
      tier,
      box: { x, y: cardY, w: cardW, h: cardH },
    };
  });

  // Resolve horizontal collisions within each tier independently
  const minGap = 18;
  for (const tier of [0, 1] as const) {
    const tierCards = items.filter((c) => c.tier === tier).sort((a, b) => a.tickX - b.tickX);
    if (tierCards.length <= 1) continue;

    // Forward pass: push right if overlapping previous card
    for (let i = 1; i < tierCards.length; i++) {
      const prev = tierCards[i - 1];
      const curr = tierCards[i];
      const minAllowedX = prev.box.x + prev.box.w + minGap;
      if (curr.box.x < minAllowedX) {
        curr.box.x = minAllowedX;
      }
    }

    // Clamp last card to right bound and push left if needed
    const last = tierCards[tierCards.length - 1];
    if (last.box.x + last.box.w > bounds.right) {
      last.box.x = bounds.right - last.box.w;
      for (let i = tierCards.length - 2; i >= 0; i--) {
        const next = tierCards[i + 1];
        const curr = tierCards[i];
        const maxAllowedX = next.box.x - curr.box.w - minGap;
        if (curr.box.x > maxAllowedX) {
          curr.box.x = Math.max(bounds.left, maxAllowedX);
        }
      }
    }
  }

  return items;
}

const REGION_MULTI_STROKES = [
  MAP_THEME.coralStroke,
  "#38BDF8",
  "#FBBF24",
  "#4ADE80",
  "#C084FC",
] as const;

export function resolveRegionColors(
  reg: ProjectedRegionPolygon,
  index: number,
  total: number
): { fill: string; glow: string; stroke: string; strokeWidth: number; dashed: boolean } {
  const style = reg.style ?? "coral_contour";
  let fill: string = MAP_THEME.coralFill;
  let glow: string = MAP_THEME.coralGlow;
  let stroke: string = MAP_THEME.coralStroke;
  let strokeWidth = 3.2;
  let dashed = Boolean(reg.is_approximate);

  if (style === "green_fill") {
    fill = "rgba(48, 122, 74, 0.40)";
    glow = "rgba(248, 250, 252, 0.35)";
    stroke = "#F8FAFC";
    strokeWidth = 2.6;
  } else if (style === "amber_glow") {
    fill = "rgba(245, 158, 11, 0.16)";
    glow = MAP_THEME.coastGlowOuter;
    stroke = MAP_THEME.coastGlowMid;
    strokeWidth = 3.2;
  } else if (style === "blue_contour") {
    fill = "rgba(56, 189, 248, 0.16)";
    glow = "rgba(56, 189, 248, 0.38)";
    stroke = "#38BDF8";
  } else if (style === "purple_contour") {
    fill = "rgba(192, 132, 252, 0.18)";
    glow = "rgba(192, 132, 252, 0.38)";
    stroke = "#C084FC";
  } else if (style === "dashed_outline") {
    fill = "rgba(245, 158, 11, 0.12)";
    glow = "rgba(253, 224, 71, 0.32)";
    stroke = "#FACC15";
    dashed = true;
  } else if (total > 1 && !reg.fill_color && !reg.stroke_color) {
    const palStrokes = REGION_MULTI_STROKES;
    const palFills = [
      MAP_THEME.coralFill,
      "rgba(56, 189, 248, 0.16)",
      "rgba(245, 158, 11, 0.16)",
      "rgba(74, 222, 128, 0.16)",
      "rgba(192, 132, 252, 0.18)",
    ];
    const palGlows = [
      MAP_THEME.coralGlow,
      "rgba(56, 189, 248, 0.36)",
      "rgba(245, 158, 11, 0.38)",
      "rgba(74, 222, 128, 0.34)",
      "rgba(192, 132, 252, 0.36)",
    ];
    const pIdx = index % palStrokes.length;
    fill = palFills[pIdx];
    glow = palGlows[pIdx];
    stroke = palStrokes[pIdx];
  }

  return {
    fill: reg.fill_color || fill,
    glow,
    stroke: reg.stroke_color || stroke,
    strokeWidth,
    dashed,
  };
}

export interface RegionLabelPlacement {
  index: number;
  reg: ProjectedRegionPolygon;
  text: string;
  box: Rect;
  stroke: string;
  target: Point;
  anchor: Point;
  needsLeader: boolean;
}

export function resolveRegionLabelPlacements(
  regions: ProjectedRegionPolygon[],
  obstacles: Rect[] = [],
  options?: {
    routeSegments?: Array<[Point, Point]>;
    arrowSegments?: Array<[Point, Point]>;
    arrowHeadRects?: Rect[];
    pinRects?: Rect[];
    bounds?: Rect;
  }
): RegionLabelPlacement[] {
  const placed: Rect[] = [...obstacles];
  const leaderSegments: Array<[Point, Point]> = [];
  const routeSegments = options?.routeSegments ?? [];
  const arrowSegments = options?.arrowSegments ?? [];
  const arrowHeadRects = options?.arrowHeadRects ?? [];
  const pinRects = options?.pinRects ?? [];
  const bounds: Rect = options?.bounds ?? { x: 48, y: 108, w: 1824, h: 724 };
  const out: RegionLabelPlacement[] = [];

  regions.forEach((reg, rIdx) => {
    if (!reg.show_label || reg.centroid_x === undefined || reg.centroid_y === undefined) {
      return;
    }
    const text = (reg.label || reg.name || "").trim();
    if (!text) return;
    const colors = resolveRegionColors(reg, rIdx, regions.length);
    const fontSize = 22;
    const boxW = Math.max(112, estimateTextWidth(text, fontSize) + 30);
    const boxH = 40;
    const cx = reg.centroid_x;
    const cy = reg.centroid_y;
    const target: Point = { x: cx, y: cy };

    const candidates: Array<{ bx: number; by: number; needsLeader: boolean }> = [
      { bx: cx - boxW / 2, by: cy - boxH / 2, needsLeader: false },
      { bx: cx - boxW / 2, by: cy - boxH - 22, needsLeader: false },
      { bx: cx - boxW / 2, by: cy + 22, needsLeader: false },
      { bx: cx + 22, by: cy - boxH / 2, needsLeader: false },
      { bx: cx - boxW - 22, by: cy - boxH / 2, needsLeader: false },
    ];

    const radialRings = [
      { dist: 58, steps: 12 },
      { dist: 108, steps: 16 },
      { dist: 165, steps: 16 },
      { dist: 228, steps: 16 },
      { dist: 296, steps: 16 },
      { dist: 368, steps: 16 },
    ];
    for (const ring of radialRings) {
      for (let s = 0; s < ring.steps; s++) {
        const angle = (s / ring.steps) * Math.PI * 2;
        const dx = Math.cos(angle);
        const dy = Math.sin(angle);
        const bx = cx + dx * ring.dist - (dx < -0.25 ? boxW : dx > 0.25 ? 0 : boxW / 2);
        const by = cy + dy * ring.dist - (dy < -0.25 ? boxH : dy > 0.25 ? 0 : boxH / 2);
        candidates.push({ bx, by, needsLeader: true });
      }
    }

    let bestBox: Rect = {
      x: Math.max(bounds.x, Math.min(bounds.x + bounds.w - boxW, cx - boxW / 2)),
      y: Math.max(bounds.y, Math.min(bounds.y + bounds.h - boxH, cy - boxH / 2)),
      w: boxW,
      h: boxH,
    };
    let bestScore = Number.POSITIVE_INFINITY;
    let bestNeedsLeader = false;

    const evalCand = (bx: number, by: number, needsLeader: boolean) => {
      const clamped = clampBoxToBounds(bx, by, boxW, boxH, bounds);
      const cand: Rect = { x: clamped.x, y: clamped.y, w: boxW, h: boxH };
      const anchor = nearestAnchorOnRect(target, cand);
      const dist = Math.hypot(anchor.x - cx, anchor.y - cy);
      let score = dist * 0.9 + (needsLeader ? 18 : 0);

      for (const obs of placed) {
        if (rectsOverlap(cand, obs, 12)) score += 18000;
      }
      for (const pin of pinRects) {
        if (rectsOverlap(cand, pin, 12)) score += 14000;
      }
      for (const [ap1, ap2] of arrowSegments) {
        if (segmentIntersectsRect(ap1, ap2, cand, 18)) {
          score += 24000;
        }
      }
      for (const ah of arrowHeadRects) {
        if (rectsOverlap(cand, ah, 14)) score += 20000;
      }
      for (const [rp1, rp2] of routeSegments) {
        if (segmentIntersectsRect(rp1, rp2, cand, 14)) {
          score += 16000;
        }
      }
      if (dist > 24) {
        for (const [ap1, ap2] of arrowSegments) {
          if (segmentsIntersect(target, anchor, ap1, ap2)) score += 2400;
        }
        for (const obs of placed) {
          if (segmentIntersectsRect(target, anchor, obs, 4)) score += 900;
        }
        for (const [lp1, lp2] of leaderSegments) {
          if (segmentsIntersect(target, anchor, lp1, lp2)) score += 800;
        }
      }

      if (score < bestScore) {
        bestScore = score;
        bestBox = cand;
        bestNeedsLeader = dist > 24;
      }
    };

    for (const c of candidates) {
      evalCand(c.bx, c.by, c.needsLeader);
    }

    if (bestScore >= 12000) {
      for (const dy of [-240, -160, -90, 90, 160, 240]) {
        for (const dx of [-460, -300, -180, 180, 300, 460]) {
          evalCand(cx + dx - boxW / 2, cy + dy - boxH / 2, true);
        }
      }
    }

    const finalAnchor = nearestAnchorOnRect(target, bestBox);
    placed.push(bestBox);
    if (bestNeedsLeader) {
      leaderSegments.push([target, finalAnchor]);
    }
    out.push({
      index: rIdx,
      reg,
      text,
      box: bestBox,
      stroke: colors.stroke,
      target,
      anchor: finalAnchor,
      needsLeader: bestNeedsLeader,
    });
  });

  return out;
}

export function extractRouteGeometrySegments(
  routes: MapRouteInput[],
  obstacles: Rect[] = []
): {
  routeSegments: Array<[Point, Point]>;
  arrowSegments: Array<[Point, Point]>;
  arrowHeadRects: Rect[];
} {
  const routeSegments: Array<[Point, Point]> = [];
  const arrowSegments: Array<[Point, Point]> = [];
  const arrowHeadRects: Rect[] = [];

  for (const rt of routes) {
    const pts = rt.sampledPoints && rt.sampledPoints.length >= 2 ? rt.sampledPoints : rt.points ?? [];
    if (pts.length < 2) continue;

    if (rt.kind === "vector_arrow") {
      let curvePts = rt.sampledPoints;
      let tipPt = pts[pts.length - 1];
      if (!curvePts || curvePts.length < 2) {
        const arrowRes = curvedArrowPath(pts[0], pts[pts.length - 1], Boolean(rt.curved), { obstacles });
        curvePts = arrowRes.samplePoints;
        tipPt = arrowRes.tip;
      }
      for (let i = 0; i < curvePts.length - 1; i++) {
        arrowSegments.push([
          { x: curvePts[i].x, y: curvePts[i].y },
          { x: curvePts[i + 1].x, y: curvePts[i + 1].y },
        ]);
      }
      arrowHeadRects.push({ x: tipPt.x - 20, y: tipPt.y - 20, w: 40, h: 40 });
    } else {
      for (let i = 0; i < pts.length - 1; i++) {
        routeSegments.push([
          { x: pts[i].x, y: pts[i].y },
          { x: pts[i + 1].x, y: pts[i + 1].y },
        ]);
      }
    }
  }
  return { routeSegments, arrowSegments, arrowHeadRects };
}
