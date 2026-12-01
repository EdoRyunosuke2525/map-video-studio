import { Easing, interpolate } from "remotion";
import { MapView } from "../types";
import {
  estimateTextWidth,
  Point,
  Rect,
  rectsOverlap,
  segmentIntersectsRect,
  segmentsIntersect,
  wrapLabelText,
} from "./layout";

export interface Earth3DCameraParams {
  tiltDeg: number;
  bearingDeg: number;
  scale: number;
  panX?: number;
  panY: number;
  perspectivePx?: number;
  perspectiveOriginX?: number;
  perspectiveOriginY?: number;
  viewportWidth?: number;
  viewportHeight?: number;
}

export interface Earth3DCameraState {
  tiltDeg: number;
  bearingDeg: number;
  scale: number;
  effectiveScale: number;
  panX: number;
  panY: number;
  perspectivePx: number;
  perspectiveOriginX: number;
  perspectiveOriginY: number;
  stageW: number;
  stageH: number;
}

export interface ProjectedEarthScreenPoint {
  x: number;
  y: number;
  depthScale: number;
  visible: boolean;
}

export interface Earth3DMarkerInput {
  name: string;
  kind: string;
  x: number;
  y: number;
}

export interface PlannedEarth3DMarkerOffset {
  index: number;
  lines: string[];
  fontSize: number;
  w: number;
  h: number;
  dx: number;
  dy: number;
}

export interface SolvedEarth3DMarkerLabel {
  index: number;
  lines: string[];
  fontSize: number;
  pin: Point;
  box: Rect;
  anchor: Point;
  needsLeader: boolean;
  opacity: number;
}

/**
 * Compute deterministic Earth 3D camera parameters for a given frame so CSS
 * transforms and 2D screen projections stay strictly locked to the same frame.
 */
export function computeEarth3DCamera(
  frame: number,
  durationFrames: number,
  view: MapView | undefined,
  hasEarthTex: boolean,
  earthTextureSize?: number
): Earth3DCameraState {
  const safeDur = Math.max(durationFrames, 1);
  const clampedFrame = Math.max(0, Math.min(safeDur, frame));
  const motion = view?.camera_motion ?? "fly_in";
  const targetPitch = Math.min(64, Math.max(22, view?.pitch ?? 50));
  const bStart = view?.bearing_start ?? -18;
  const bEnd = view?.bearing_end ?? 18;
  // Eased camera time: fly-ins decelerate into the target, other moves ease in-out
  // (linear 3D camera moves read as mechanical). Screen projections use the same state.
  const camT = clampedFrame / safeDur;
  const camFrame =
    safeDur * (motion === "fly_in" ? Easing.out(Easing.cubic)(camT) : Easing.inOut(Easing.sin)(camT));

  let tiltDeg = targetPitch;
  let scale = 1.24;
  let panX = 0;
  let panY = 60;
  let bearingDeg = bStart;

  if (motion === "fly_in") {
    tiltDeg = interpolate(camFrame, [0, safeDur], [18, targetPitch], { extrapolateRight: "clamp" });
    scale = interpolate(camFrame, [0, safeDur], [1.02, 1.38], { extrapolateRight: "clamp" });
    panY = interpolate(camFrame, [0, safeDur], [10, 90], { extrapolateRight: "clamp" });
    bearingDeg = interpolate(camFrame, [0, safeDur], [bStart, bEnd], { extrapolateRight: "clamp" });
  } else if (motion === "zoom_out") {
    tiltDeg = interpolate(camFrame, [0, safeDur], [targetPitch, 18], { extrapolateRight: "clamp" });
    scale = interpolate(camFrame, [0, safeDur], [1.36, 1.02], { extrapolateRight: "clamp" });
    panY = interpolate(camFrame, [0, safeDur], [90, 12], { extrapolateRight: "clamp" });
    bearingDeg = interpolate(camFrame, [0, safeDur], [bStart, bEnd], { extrapolateRight: "clamp" });
  } else if (motion === "orbit") {
    tiltDeg = targetPitch;
    scale = interpolate(camFrame, [0, safeDur], [1.22, 1.28], { extrapolateRight: "clamp" });
    panY = 72;
    bearingDeg = interpolate(camFrame, [0, safeDur], [bStart, bEnd], { extrapolateRight: "clamp" });
  } else if (motion === "pan") {
    tiltDeg = targetPitch;
    scale = interpolate(camFrame, [0, safeDur], [1.22, 1.26], { extrapolateRight: "clamp" });
    panX = interpolate(camFrame, [0, safeDur], [36, -36], { extrapolateRight: "clamp" });
    panY = interpolate(camFrame, [0, safeDur], [56, 68], { extrapolateRight: "clamp" });
    bearingDeg = interpolate(camFrame, [0, safeDur], [bStart, bEnd], { extrapolateRight: "clamp" });
  } else if (motion === "static") {
    tiltDeg = targetPitch;
    scale = 1.24;
    panX = 0;
    panY = 60;
    bearingDeg = bStart;
  } else {
    tiltDeg = interpolate(camFrame, [0, safeDur], [targetPitch - 6, targetPitch], {
      extrapolateRight: "clamp",
    });
    scale = interpolate(camFrame, [0, safeDur], [1.14, 1.3], { extrapolateRight: "clamp" });
    panY = interpolate(camFrame, [0, safeDur], [46, 68], { extrapolateRight: "clamp" });
    bearingDeg = interpolate(camFrame, [0, safeDur], [bStart, bEnd], { extrapolateRight: "clamp" });
  }

  const stageW = hasEarthTex ? (earthTextureSize ?? 2560) : 1920;
  const stageH = hasEarthTex ? stageW : 1080;
  const effectiveScale = hasEarthTex ? scale * (2400 / stageW) : scale;

  return {
    tiltDeg,
    bearingDeg,
    scale,
    effectiveScale,
    panX,
    panY,
    perspectivePx: 1150,
    perspectiveOriginX: 960,
    perspectiveOriginY: 1080 * 0.42,
    stageW,
    stageH,
  };
}

function projectEarth3DCameraPoint(
  canvasX: number,
  canvasY: number,
  cam: Earth3DCameraState
): ProjectedEarthScreenPoint {
  return projectEarth3DPointToScreen(canvasX, canvasY, {
    tiltDeg: cam.tiltDeg,
    bearingDeg: cam.bearingDeg,
    scale: cam.effectiveScale,
    panX: cam.panX,
    panY: cam.panY,
    perspectivePx: cam.perspectivePx,
    perspectiveOriginX: cam.perspectiveOriginX,
    perspectiveOriginY: cam.perspectiveOriginY,
  });
}

/**
 * Project a 1920x1080 ground-plane canvas coordinate (canvasX, canvasY) onto
 * 2D screen coordinates matching CSS Transforms Level 2 right-to-left evaluation of:
 *   transform: translate3d(panX, panY, 0px) rotateX(tiltDeg) rotateZ(bearingDeg) scale(scale)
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

  // Step 4: translate3d(panX, panY, 0) in viewport coordinates
  const vx = viewW * 0.5 + x3 + (cam.panX ?? 0);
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

function computeBoxFromOffset(
  pinX: number,
  pinY: number,
  dx: number,
  dy: number,
  w: number,
  h: number,
  bounds: Rect
): { box: Rect; clampedDelta: number } {
  const rawX = pinX + dx - w / 2;
  const rawY = pinY + dy - h / 2;
  const clamped = clampBoxToBounds(rawX, rawY, w, h, bounds);
  return {
    box: { x: clamped.x, y: clamped.y, w, h },
    clampedDelta: Math.hypot(clamped.x - rawX, clamped.y - rawY),
  };
}

function pushClearTopObstacles(box: Rect, obstacles: Rect[], bounds: Rect): Rect {
  let x = box.x;
  let y = box.y;
  for (const obs of obstacles) {
    if (rectsOverlap({ x, y, w: box.w, h: box.h }, obs, 8)) {
      // Only push downward monotonically for top-band obstacles so labels never flip side-to-side
      if (obs.y < 340) {
        y = Math.max(y, obs.y + obs.h + 10);
      }
    }
  }
  const clamped = clampBoxToBounds(x, y, box.w, box.h, bounds);
  return { x: clamped.x, y: clamped.y, w: box.w, h: box.h };
}

/**
 * Plan a single, scene-invariant offset (dx, dy) for each 3D map marker by
 * evaluating candidate offsets over 5 trajectory samples. Because the offset is
 * constant across the shot, labels never flip sides or jump between slots.
 */
export function planStableEarth3DMarkerOffsets(params: {
  markers: Earth3DMarkerInput[];
  durationFrames: number;
  view: MapView | undefined;
  hasEarthTex: boolean;
  earthTextureSize?: number;
  obstacles?: Rect[];
  bounds?: Rect;
  primaryFontSize?: number;
  secondaryFontSize?: number;
}): PlannedEarth3DMarkerOffset[] {
  const {
    markers,
    durationFrames,
    view,
    hasEarthTex,
    earthTextureSize,
    obstacles = [],
    bounds = { x: 84, y: 152, w: 1752, h: 686 },
    primaryFontSize = 28,
    secondaryFontSize = 25,
  } = params;

  if (markers.length === 0) return [];

  const safeDur = Math.max(1, durationFrames);
  const sampleFractions = [0, 0.25, 0.5, 0.75, 1.0];
  const sampleCams = sampleFractions.map((t) =>
    computeEarth3DCamera(t * safeDur, safeDur, view, hasEarthTex, earthTextureSize)
  );
  const samplePins = sampleCams.map((cam) =>
    markers.map((mk) => projectEarth3DCameraPoint(mk.x, mk.y, cam))
  );

  // Compute invariant box dimensions once per marker
  const dims = markers.map((mk, idx) => {
    const isPrimary = idx === 0;
    const fontSize = isPrimary ? primaryFontSize : secondaryFontSize;
    const lines = wrapLabelText(mk.name, 330, fontSize, 2);
    const maxTextW = Math.max(...lines.map((ln) => estimateTextWidth(ln, fontSize)));
    const w = Math.max(136, maxTextW + 66);
    const lineH = Math.round(fontSize * 1.28);
    const h = lines.length * lineH + 16;
    return { lines, fontSize, w, h };
  });

  const planned: PlannedEarth3DMarkerOffset[] = [];
  const plannedSampleBoxes: Rect[][] = sampleFractions.map(() => []);
  const plannedSampleLeaders: Array<[Point, Point]>[] = sampleFractions.map(() => []);

  for (let idx = 0; idx < markers.length; idx++) {
    const { lines, fontSize, w, h } = dims[idx];
    const nearX = w / 2 + 28;
    const nearY = h / 2 + 26;

    // 8 compact near-pin offsets + 12 medium radial leader offsets
    const candidateOffsets: Array<[number, number]> = [
      [0, -nearY],
      [nearX, -nearY * 0.75],
      [nearX, 0],
      [-nearX, -nearY * 0.75],
      [-nearX, 0],
      [0, nearY],
      [nearX, nearY * 0.75],
      [-nearX, nearY * 0.75],
    ];
    for (const radius of [104, 162]) {
      for (let s = 0; s < 12; s++) {
        const ang = (s / 12) * Math.PI * 2 - Math.PI / 2;
        candidateOffsets.push([Math.round(Math.cos(ang) * (radius + w * 0.2)), Math.round(Math.sin(ang) * radius)]);
      }
    }

    let bestDx = candidateOffsets[0][0];
    let bestDy = candidateOffsets[0][1];
    let bestScore = Number.POSITIVE_INFINITY;

    for (const [dx, dy] of candidateOffsets) {
      let score = Math.hypot(dx, dy) * 0.75;

      for (let sIdx = 0; sIdx < samplePins.length; sIdx++) {
        const pin = samplePins[sIdx][idx];
        if (!pin.visible) continue;

        const { box, clampedDelta } = computeBoxFromOffset(pin.x, pin.y, dx, dy, w, h, bounds);
        score += clampedDelta * 25;

        for (const obs of obstacles) {
          if (rectsOverlap(box, obs, 8)) score += 9000;
        }
        for (const prevBox of plannedSampleBoxes[sIdx]) {
          if (rectsOverlap(box, prevBox, 12)) score += 14000;
        }
        for (let pIdx = 0; pIdx < markers.length; pIdx++) {
          const otherPin = samplePins[sIdx][pIdx];
          if (!otherPin.visible) continue;
          const r = pIdx === 0 ? 22 : 16;
          const pinRect: Rect = { x: otherPin.x - r, y: otherPin.y - r, w: r * 2, h: r * 2 };
          if (rectsOverlap(box, pinRect, 6)) {
            score += pIdx === idx ? 8000 : 6000;
          }
        }

        const anchor = nearestAnchorOnRect(pin, box);
        for (const [lp1, lp2] of plannedSampleLeaders[sIdx]) {
          if (segmentsIntersect(pin, anchor, lp1, lp2)) score += 800;
        }
        for (const prevBox of plannedSampleBoxes[sIdx]) {
          if (segmentIntersectsRect(pin, anchor, prevBox, 4)) score += 700;
        }
      }

      if (score < bestScore) {
        bestScore = score;
        bestDx = dx;
        bestDy = dy;
      }
    }

    planned.push({ index: idx, lines, fontSize, w, h, dx: bestDx, dy: bestDy });
    for (let sIdx = 0; sIdx < samplePins.length; sIdx++) {
      const pin = samplePins[sIdx][idx];
      const { box } = computeBoxFromOffset(pin.x, pin.y, bestDx, bestDy, w, h, bounds);
      const cleared = pushClearTopObstacles(box, obstacles, bounds);
      plannedSampleBoxes[sIdx].push(cleared);
      const anchor = nearestAnchorOnRect(pin, cleared);
      plannedSampleLeaders[sIdx].push([{ x: pin.x, y: pin.y }, anchor]);
    }
  }

  return planned;
}

const TEMPORAL_KERNEL: ReadonlyArray<readonly [number, number]> = [
  [-3, 0.06],
  [-2, 0.12],
  [-1, 0.20],
  [0, 0.24],
  [1, 0.20],
  [2, 0.12],
  [3, 0.06],
];

function computeEdgeFadeOpacity(pin: ProjectedEarthScreenPoint): number {
  if (!pin.visible) return 0;
  const margin = 60;
  const minX = -40;
  const maxX = 1960;
  const minY = -40;
  const maxY = 1120;

  const dx = Math.min(pin.x - minX, maxX - pin.x);
  const dy = Math.min(pin.y - minY, maxY - pin.y);
  const edgeDist = Math.min(dx, dy);
  if (edgeDist <= 0) return 0;
  if (edgeDist >= margin) return 1;
  return Math.round((edgeDist / margin) * 1000) / 1000;
}

/**
 * Solve temporally smooth, clamped, collision-free screen-space 3D marker labels
 * purely from `(frame, durationFrames, ...)` — completely stateless for parallel
 * Remotion rendering while eliminating frame-to-frame jitter and slot flipping.
 */
export function solveStableEarth3DLabels(params: {
  frame: number;
  durationFrames: number;
  markers: Earth3DMarkerInput[];
  plannedOffsets: PlannedEarth3DMarkerOffset[];
  view: MapView | undefined;
  hasEarthTex: boolean;
  earthTextureSize?: number;
  obstacles?: Rect[];
  bounds?: Rect;
}): SolvedEarth3DMarkerLabel[] {
  const {
    frame,
    durationFrames,
    markers,
    plannedOffsets,
    view,
    hasEarthTex,
    earthTextureSize,
    obstacles = [],
    bounds = { x: 84, y: 152, w: 1752, h: 686 },
  } = params;

  if (markers.length === 0 || plannedOffsets.length === 0) return [];
  const safeDur = Math.max(1, durationFrames);

  const evaluateAtFrame = (sampleFrame: number): Rect[] => {
    const fClamped = Math.max(0, Math.min(safeDur, sampleFrame));
    const cam = computeEarth3DCamera(fClamped, safeDur, view, hasEarthTex, earthTextureSize);
    const boxes: Rect[] = plannedOffsets.map((plan) => {
      const mk = markers[plan.index];
      const pin = projectEarth3DCameraPoint(mk.x, mk.y, cam);
      const { box } = computeBoxFromOffset(pin.x, pin.y, plan.dx, plan.dy, plan.w, plan.h, bounds);
      return pushClearTopObstacles(box, obstacles, bounds);
    });

    // Lightweight deterministic pairwise soft-separation passes
    const pad = 12;
    for (let pass = 0; pass < 3; pass++) {
      for (let i = 0; i < boxes.length; i++) {
        for (let j = i + 1; j < boxes.length; j++) {
          const a = boxes[i];
          const b = boxes[j];
          if (!rectsOverlap(a, b, pad)) continue;
          const overlapX = Math.min(a.x + a.w + pad - b.x, b.x + b.w + pad - a.x);
          const overlapY = Math.min(a.y + a.h + pad - b.y, b.y + b.h + pad - a.y);
          if (overlapX <= 0 || overlapY <= 0) continue;

          const acx = a.x + a.w / 2;
          const acy = a.y + a.h / 2;
          const bcx = b.x + b.w / 2;
          const bcy = b.y + b.h / 2;

          if (overlapY <= overlapX) {
            const dir = bcy >= acy ? 1 : -1;
            const shift = overlapY * 0.55;
            // Lower-priority box (j) absorbs more displacement so primary label stays rock-steady
            a.y -= dir * shift * 0.25;
            b.y += dir * shift * 0.75;
          } else {
            const dir = bcx >= acx ? 1 : -1;
            const shift = overlapX * 0.55;
            a.x -= dir * shift * 0.25;
            b.x += dir * shift * 0.75;
          }

          const ca = clampBoxToBounds(a.x, a.y, a.w, a.h, bounds);
          a.x = ca.x;
          a.y = ca.y;
          const cb = clampBoxToBounds(b.x, b.y, b.w, b.h, bounds);
          b.x = cb.x;
          b.y = cb.y;
        }
      }
    }
    return boxes;
  };

  // Exact current-frame camera & pins so pins & leader endpoints never lag behind CSS stage
  const currentCam = computeEarth3DCamera(frame, safeDur, view, hasEarthTex, earthTextureSize);
  const currentPins = markers.map((mk) => projectEarth3DCameraPoint(mk.x, mk.y, currentCam));

  // Pure symmetric temporal Gaussian filter over +/- 3 frames (or exact on static motion)
  const isStatic = view?.camera_motion === "static";
  const tapBoxes = isStatic
    ? [[0, 1.0, evaluateAtFrame(frame)] as const]
    : TEMPORAL_KERNEL.map(([dt, w]) => [dt, w, evaluateAtFrame(frame + dt)] as const);

  return plannedOffsets.map((plan, idx) => {
    const pin = currentPins[plan.index];
    let avgX = 0;
    let avgY = 0;
    for (const [, weight, sampleList] of tapBoxes) {
      avgX += sampleList[idx].x * weight;
      avgY += sampleList[idx].y * weight;
    }
    const clamped = clampBoxToBounds(avgX, avgY, plan.w, plan.h, bounds);
    const box: Rect = {
      x: Math.round(clamped.x * 10) / 10,
      y: Math.round(clamped.y * 10) / 10,
      w: plan.w,
      h: plan.h,
    };
    const pinPt: Point = {
      x: Math.round(pin.x * 10) / 10,
      y: Math.round(pin.y * 10) / 10,
    };
    const anchor = nearestAnchorOnRect(pinPt, box);
    const dist = Math.hypot(anchor.x - pinPt.x, anchor.y - pinPt.y);

    return {
      index: plan.index,
      lines: plan.lines,
      fontSize: plan.fontSize,
      pin: pinPt,
      box,
      anchor: {
        x: Math.round(anchor.x * 10) / 10,
        y: Math.round(anchor.y * 10) / 10,
      },
      needsLeader: dist > 18,
      opacity: computeEdgeFadeOpacity(pin),
    };
  });
}
