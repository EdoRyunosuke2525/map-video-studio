export interface XYPoint {
  x: number;
  y: number;
}

export interface GeoRect {
  x: number;
  y: number;
  w: number;
  h: number;
}

function ccwGeo(a: XYPoint, b: XYPoint, c: XYPoint): number {
  return (c.y - a.y) * (b.x - a.x) - (b.y - a.y) * (c.x - a.x);
}

function segmentsCrossGeo(a1: XYPoint, a2: XYPoint, b1: XYPoint, b2: XYPoint): boolean {
  const d1 = ccwGeo(a1, a2, b1);
  const d2 = ccwGeo(a1, a2, b2);
  const d3 = ccwGeo(b1, b2, a1);
  const d4 = ccwGeo(b1, b2, a2);
  return ((d1 > 0 && d2 < 0) || (d1 < 0 && d2 > 0)) && ((d3 > 0 && d4 < 0) || (d3 < 0 && d4 > 0));
}

function segIntersectsRectGeo(p1: XYPoint, p2: XYPoint, rect: GeoRect, pad = 0): boolean {
  const rx1 = rect.x - pad;
  const ry1 = rect.y - pad;
  const rx2 = rect.x + rect.w + pad;
  const ry2 = rect.y + rect.h + pad;
  const minX = Math.min(p1.x, p2.x);
  const maxX = Math.max(p1.x, p2.x);
  const minY = Math.min(p1.y, p2.y);
  const maxY = Math.max(p1.y, p2.y);
  if (maxX < rx1 || minX > rx2 || maxY < ry1 || minY > ry2) return false;
  if (
    (p1.x >= rx1 && p1.x <= rx2 && p1.y >= ry1 && p1.y <= ry2) ||
    (p2.x >= rx1 && p2.x <= rx2 && p2.y >= ry1 && p2.y <= ry2)
  ) {
    return true;
  }
  const tl = { x: rx1, y: ry1 };
  const tr = { x: rx2, y: ry1 };
  const br = { x: rx2, y: ry2 };
  const bl = { x: rx1, y: ry2 };
  return (
    segmentsCrossGeo(p1, p2, tl, tr) ||
    segmentsCrossGeo(p1, p2, tr, br) ||
    segmentsCrossGeo(p1, p2, br, bl) ||
    segmentsCrossGeo(p1, p2, bl, tl)
  );
}

function rectsOverlapGeo(a: GeoRect, b: GeoRect, pad = 0): boolean {
  return !(
    a.x + a.w + pad <= b.x ||
    b.x + b.w + pad <= a.x ||
    a.y + a.h + pad <= b.y ||
    b.y + b.h + pad <= a.y
  );
}

export function sampleQuadraticBezier(
  p0: XYPoint,
  cp: XYPoint,
  p1: XYPoint,
  steps = 16
): XYPoint[] {
  const pts: XYPoint[] = [];
  const n = Math.max(2, steps);
  for (let i = 0; i <= n; i++) {
    const t = i / n;
    const u = 1 - t;
    pts.push({
      x: u * u * p0.x + 2 * u * t * cp.x + t * t * p1.x,
      y: u * u * p0.y + 2 * u * t * cp.y + t * t * p1.y,
    });
  }
  return pts;
}

/**
 * Convert an array of projected pixel points into a smooth SVG path using clamped
 * Catmull-Rom to cubic Bezier segments so natural river/coastline bends render fluidly
 * without overshooting sharp turns.
 */
export function pointsToSmoothSvgPath(points: XYPoint[], tension = 0.5): string {
  if (!points || points.length === 0) return "";
  if (points.length === 1) return `M ${points[0].x} ${points[0].y}`;
  if (points.length === 2) {
    return `M ${points[0].x} ${points[0].y} L ${points[1].x} ${points[1].y}`;
  }

  const parts: string[] = [`M ${points[0].x.toFixed(1)} ${points[0].y.toFixed(1)}`];
  const factor = tension / 3;

  for (let i = 0; i < points.length - 1; i++) {
    const p0 = points[Math.max(0, i - 1)];
    const p1 = points[i];
    const p2 = points[i + 1];
    const p3 = points[Math.min(points.length - 1, i + 2)];

    let cp1x = p1.x + (p2.x - p0.x) * factor;
    let cp1y = p1.y + (p2.y - p0.y) * factor;
    let cp2x = p2.x - (p3.x - p1.x) * factor;
    let cp2y = p2.y - (p3.y - p1.y) * factor;

    // Clamp control point reach to 0.45 * segment length to avoid loops on sharp river hairpins
    const segLen = Math.hypot(p2.x - p1.x, p2.y - p1.y);
    const maxHandle = Math.max(2, segLen * 0.45);
    const d1 = Math.hypot(cp1x - p1.x, cp1y - p1.y);
    if (d1 > maxHandle) {
      cp1x = p1.x + ((cp1x - p1.x) / d1) * maxHandle;
      cp1y = p1.y + ((cp1y - p1.y) / d1) * maxHandle;
    }
    const d2 = Math.hypot(cp2x - p2.x, cp2y - p2.y);
    if (d2 > maxHandle) {
      cp2x = p2.x + ((cp2x - p2.x) / d2) * maxHandle;
      cp2y = p2.y + ((cp2y - p2.y) / d2) * maxHandle;
    }

    parts.push(
      `C ${cp1x.toFixed(1)} ${cp1y.toFixed(1)}, ${cp2x.toFixed(1)} ${cp2y.toFixed(1)}, ${p2.x.toFixed(1)} ${p2.y.toFixed(1)}`
    );
  }

  return parts.join(" ");
}

/**
 * Build a straight or gently curved vector arrow path between two canvas points,
 * automatically curving around text-box/banner obstacles when provided,
 * and returning the SVG path, arrival tangent angle, tip, sample points, and control point.
 */
export function curvedArrowPath(
  p0: XYPoint,
  p1: XYPoint,
  curved = false,
  options?: {
    obstacles?: GeoRect[];
    startInset?: number;
    endInset?: number;
    pad?: number;
    bounds?: GeoRect;
  }
): {
  d: string;
  tipAngleDeg: number;
  tip: XYPoint;
  samplePoints: XYPoint[];
  controlPoint: XYPoint;
} {
  const rawDx = p1.x - p0.x;
  const rawDy = p1.y - p0.y;
  const rawDist = Math.max(1, Math.hypot(rawDx, rawDy));
  const ux = rawDx / rawDist;
  const uy = rawDy / rawDist;

  const startInset = options?.startInset ?? (rawDist > 70 ? 14 : 0);
  const endInset = options?.endInset ?? (rawDist > 70 ? 16 : 0);
  const safeInsetTotal = Math.min(rawDist * 0.45, startInset + endInset);
  const sRatio = startInset + endInset > 0 ? safeInsetTotal * (startInset / (startInset + endInset)) : 0;
  const eRatio = startInset + endInset > 0 ? safeInsetTotal * (endInset / (startInset + endInset)) : 0;

  const start: XYPoint = { x: p0.x + ux * sRatio, y: p0.y + uy * sRatio };
  const end: XYPoint = { x: p1.x - ux * eRatio, y: p1.y - uy * eRatio };

  const dx = end.x - start.x;
  const dy = end.y - start.y;
  const dist = Math.max(1, Math.hypot(dx, dy));
  const nx = -dy / dist;
  const ny = dx / dist;
  const midX = (start.x + end.x) / 2;
  const midY = (start.y + end.y) / 2;

  const obstacles = options?.obstacles ?? [];
  const pad = options?.pad ?? 14;
  const bounds: GeoRect = options?.bounds ?? { x: 56, y: 56, w: 1808, h: 808 };

  const base = Math.min(115, Math.max(48, dist * 0.16));
  const candidateOffsets = curved
    ? [base, -base, base * 1.65, -base * 1.65, base * 2.3, -base * 2.3, base * 3.0, -base * 3.0, 0]
    : [0, base, -base, base * 1.65, -base * 1.65, base * 2.3, -base * 2.3, base * 3.0, -base * 3.0];

  // Short-circuit when no obstacles and straight arrow requested
  if (obstacles.length === 0 && (!curved || dist < 40)) {
    const angle = (Math.atan2(dy, dx) * 180) / Math.PI;
    const cp = { x: midX, y: midY };
    return {
      d: `M ${start.x.toFixed(1)} ${start.y.toFixed(1)} L ${end.x.toFixed(1)} ${end.y.toFixed(1)}`,
      tipAngleDeg: angle,
      tip: end,
      samplePoints: sampleQuadraticBezier(start, cp, end, 16),
      controlPoint: cp,
    };
  }

  let bestScore = Number.POSITIVE_INFINITY;
  let bestOffset = candidateOffsets[0];
  let bestCp: XYPoint = { x: midX + nx * bestOffset, y: midY + ny * bestOffset };
  let bestSamples: XYPoint[] = sampleQuadraticBezier(start, bestCp, end, 16);

  for (let cIdx = 0; cIdx < candidateOffsets.length; cIdx++) {
    const off = candidateOffsets[cIdx];
    const cp: XYPoint = { x: midX + nx * off, y: midY + ny * off };
    const samples = sampleQuadraticBezier(start, cp, end, 16);
    const tipBox: GeoRect = { x: end.x - 20, y: end.y - 20, w: 40, h: 40 };

    let score = Math.abs(off) * 0.12 + cIdx * 4;
    let hits = 0;

    for (const obs of obstacles) {
      if (rectsOverlapGeo(tipBox, obs, Math.max(4, pad - 4))) {
        score += 18000;
        hits += 1;
      }
      for (let i = 0; i < samples.length - 1; i++) {
        if (segIntersectsRectGeo(samples[i], samples[i + 1], obs, pad)) {
          score += 20000;
          hits += 1;
          break;
        }
      }
    }

    for (const pt of samples) {
      if (
        pt.x < bounds.x ||
        pt.x > bounds.x + bounds.w ||
        pt.y < bounds.y ||
        pt.y > bounds.y + bounds.h
      ) {
        score += 2400;
      }
    }

    if (score < bestScore) {
      bestScore = score;
      bestOffset = off;
      bestCp = cp;
      bestSamples = samples;
    }
    if (hits === 0 && score < 500) {
      break;
    }
  }

  if (Math.abs(bestOffset) < 1e-3) {
    const angle = (Math.atan2(dy, dx) * 180) / Math.PI;
    return {
      d: `M ${start.x.toFixed(1)} ${start.y.toFixed(1)} L ${end.x.toFixed(1)} ${end.y.toFixed(1)}`,
      tipAngleDeg: angle,
      tip: end,
      samplePoints: bestSamples,
      controlPoint: bestCp,
    };
  }

  const angle = (Math.atan2(end.y - bestCp.y, end.x - bestCp.x) * 180) / Math.PI;
  return {
    d: `M ${start.x.toFixed(1)} ${start.y.toFixed(1)} Q ${bestCp.x.toFixed(1)} ${bestCp.y.toFixed(1)} ${end.x.toFixed(1)} ${end.y.toFixed(1)}`,
    tipAngleDeg: angle,
    tip: end,
    samplePoints: bestSamples,
    controlPoint: bestCp,
  };
}

/** Convert a closed polygon ring [[x, y], ...] to an SVG path string. */
export function polygonToSvgPath(ring: [number, number][]): string {
  if (!ring || ring.length < 3) return "";
  return (
    ring
      .map(([x, y], idx) => `${idx === 0 ? "M" : "L"} ${x.toFixed(1)} ${y.toFixed(1)}`)
      .join(" ") + " Z"
  );
}
