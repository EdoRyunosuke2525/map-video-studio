export interface Earth3DCameraParams {
  tiltDeg: number;
  bearingDeg: number;
  scale: number;
  panY: number;
  perspectivePx?: number;
  perspectiveOriginX?: number;
  perspectiveOriginY?: number;
  viewportWidth?: number;
  viewportHeight?: number;
}

export interface ProjectedEarthScreenPoint {
  x: number;
  y: number;
  depthScale: number;
  visible: boolean;
}

/**
 * Project a 1920x1080 ground-plane canvas coordinate (canvasX, canvasY) onto
 * 2D screen coordinates matching CSS Transforms Level 2 right-to-left evaluation of:
 *   transform: translateY(panY) rotateX(tiltDeg) rotateZ(bearingDeg) scale(scale)
 * centered on the 1920x1080 viewport with perspective(perspectivePx) at
 * perspectiveOrigin (perspectiveOriginX, perspectiveOriginY).
 */
export function projectEarth3DPointToScreen(
  canvasX: number,
  canvasY: number,
  cam: Earth3DCameraParams
): ProjectedEarthScreenPoint {
  const viewW = cam.viewportWidth ?? 1920;
  const viewH = cam.viewportHeight ?? 1080;
  const ox = cam.perspectiveOriginX ?? viewW * 0.5;
  const oy = cam.perspectiveOriginY ?? viewH * 0.42;
  const D = cam.perspectivePx ?? 1150;

  const u = canvasX - viewW * 0.5;
  const v = canvasY - viewH * 0.5;

  // Step 1: scale(cam.scale)
  const x1 = u * cam.scale;
  const y1 = v * cam.scale;

  // Step 2: rotateZ(bearingDeg) in CSS screen space (+X right, +Y down, +Z out toward viewer)
  const bRad = (cam.bearingDeg * Math.PI) / 180;
  const cosB = Math.cos(bRad);
  const sinB = Math.sin(bRad);
  const x2 = x1 * cosB - y1 * sinB;
  const y2 = x1 * sinB + y1 * cosB;

  // Step 3: rotateX(tiltDeg) in CSS 3D space (+Y down rotated toward -Z for positive angle)
  const tRad = (cam.tiltDeg * Math.PI) / 180;
  const cosT = Math.cos(tRad);
  const sinT = Math.sin(tRad);
  const x3 = x2;
  const y3 = y2 * cosT;
  const z3 = y2 * sinT;

  // Step 4: translateY(panY) in viewport coordinates
  const vx = viewW * 0.5 + x3;
  const vy = viewH * 0.5 + y3 + cam.panY;
  const vz = z3;

  // Step 5: perspective divide around (ox, oy)
  const denom = D - vz;
  if (denom <= 40) {
    return { x: ox, y: oy, depthScale: 0, visible: false };
  }
  const depthScale = D / denom;
  return {
    x: ox + (vx - ox) * depthScale,
    y: oy + (vy - oy) * depthScale,
    depthScale,
    visible: true,
  };
}
