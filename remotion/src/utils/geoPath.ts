export interface XYPoint {
  x: number;
  y: number;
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
 * returning the SVG path and the arrival tangent angle in degrees for arrowhead orientation.
 */
export function curvedArrowPath(
  p0: XYPoint,
  p1: XYPoint,
  curved = false
): { d: string; tipAngleDeg: number; tip: XYPoint } {
  const dx = p1.x - p0.x;
  const dy = p1.y - p0.y;
  const dist = Math.max(1, Math.hypot(dx, dy));

  if (!curved || dist < 40) {
    const angle = (Math.atan2(dy, dx) * 180) / Math.PI;
    return {
      d: `M ${p0.x.toFixed(1)} ${p0.y.toFixed(1)} L ${p1.x.toFixed(1)} ${p1.y.toFixed(1)}`,
      tipAngleDeg: angle,
      tip: p1,
    };
  }

  // Gentle arc perpendicular to chord
  const nx = -dy / dist;
  const ny = dx / dist;
  const offset = Math.min(90, dist * 0.14);
  const cx = (p0.x + p1.x) / 2 + nx * offset;
  const cy = (p0.y + p1.y) / 2 + ny * offset;
  const angle = (Math.atan2(p1.y - cy, p1.x - cx) * 180) / Math.PI;

  return {
    d: `M ${p0.x.toFixed(1)} ${p0.y.toFixed(1)} Q ${cx.toFixed(1)} ${cy.toFixed(1)} ${p1.x.toFixed(1)} ${p1.y.toFixed(1)}`,
    tipAngleDeg: angle,
    tip: p1,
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
