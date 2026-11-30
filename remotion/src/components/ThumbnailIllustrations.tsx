import React from "react";
import { TOCHI_THEME } from "../theme";
import { estimateTextWidth, Rect } from "../utils/layout";

/**
 * Clean 2-layer outlined SVG label where stroke is drawn behind fill so kanji counters never crush.
 */
export const OutlinedSvgLabel: React.FC<{
  x: number;
  y: number;
  text: string;
  fontSize?: number;
  fill?: string;
  strokeColor?: string;
  strokeWidth?: number;
  textAnchor?: "start" | "middle" | "end";
}> = ({
  x,
  y,
  text,
  fontSize = 42,
  fill = "#FFFFFF",
  strokeColor = "#080E18",
  strokeWidth = 11,
  textAnchor = "middle",
}) => {
  return (
    <g>
      <text
        x={x}
        y={y}
        textAnchor={textAnchor}
        fill={strokeColor}
        stroke={strokeColor}
        strokeWidth={strokeWidth}
        strokeLinejoin="round"
        strokeLinecap="round"
        paintOrder="stroke fill"
        fontSize={fontSize}
        fontWeight={900}
        fontFamily={TOCHI_THEME.thumbnailFontFamily}
        letterSpacing="0.04em"
      >
        {text}
      </text>
      <text
        x={x}
        y={y}
        textAnchor={textAnchor}
        fill={fill}
        fontSize={fontSize}
        fontWeight={900}
        fontFamily={TOCHI_THEME.thumbnailFontFamily}
        letterSpacing="0.04em"
      >
        {text}
      </text>
    </g>
  );
};

/**
 * Isometric skyscraper cluster illustration (for hub dominance / population concentration comparisons).
 */
export const IsometricSkyscraperCluster: React.FC<{
  x: number;
  y: number;
  scale?: "large" | "medium" | "small";
}> = ({ x, y, scale = "large" }) => {
  const factor = scale === "large" ? 1.0 : scale === "medium" ? 0.62 : 0.42;

  const drawTower = (
    tx: number,
    ty: number,
    w: number,
    d: number,
    h: number,
    key: string
  ) => {
    const frontPts = `${tx},${ty} ${tx + w},${ty + d * 0.45} ${tx + w},${ty + d * 0.45 - h} ${tx},${ty - h}`;
    const sidePts = `${tx + w},${ty + d * 0.45} ${tx + w + d},${ty} ${tx + w + d},${ty - h} ${tx + w},${ty + d * 0.45 - h}`;
    const roofPts = `${tx},${ty - h} ${tx + w},${ty + d * 0.45 - h} ${tx + w + d},${ty - h} ${tx + d},${ty - d * 0.45 - h}`;

    const rows = Math.max(3, Math.floor(h / 24));
    const windowLines: React.ReactNode[] = [];
    for (let r = 1; r < rows; r++) {
      const wy = ty - r * (h / rows);
      windowLines.push(
        <line
          key={`${key}-fw-${r}`}
          x1={tx + 4}
          y1={wy + 2}
          x2={tx + w - 4}
          y2={wy + d * 0.45 - 2}
          stroke="#60A5FA"
          strokeWidth={4.5}
          strokeLinecap="butt"
          opacity={0.78}
        />
      );
      windowLines.push(
        <line
          key={`${key}-sw-${r}`}
          x1={tx + w + 4}
          y1={wy + d * 0.45 - 2}
          x2={tx + w + d - 4}
          y2={wy + 2}
          stroke="#3B82F6"
          strokeWidth={4.5}
          strokeLinecap="butt"
          opacity={0.7}
        />
      );
    }

    return (
      <g key={key}>
        <polygon points={frontPts} fill="#F8FAFC" stroke="#0F172A" strokeWidth={3.5} strokeLinejoin="round" />
        <polygon points={sidePts} fill="#CBD5E1" stroke="#0F172A" strokeWidth={3.5} strokeLinejoin="round" />
        <polygon points={roofPts} fill="#E2E8F0" stroke="#0F172A" strokeWidth={3.5} strokeLinejoin="round" />
        {windowLines}
      </g>
    );
  };

  return (
    <g transform={`translate(${x}, ${y}) scale(${factor})`}>
      <ellipse cx={16} cy={14} rx={118} ry={28} fill="rgba(5, 10, 20, 0.42)" />
      {drawTower(-86, -12, 46, 36, 170, "t-back-l")}
      {drawTower(16, -24, 52, 40, 210, "t-back-r")}
      {drawTower(-40, 8, 52, 40, 235, "t-center")}
      {drawTower(-94, 24, 42, 34, 148, "t-front-l")}
      {drawTower(32, 18, 48, 36, 182, "t-front-r")}
    </g>
  );
};

export type BuildingIconKind = "skyscraper" | "building" | "port" | "train" | "house";
export type TagPlacementSide = "left" | "right" | "top";

function getIconLocalExtent(icon: BuildingIconKind): {
  left: number;
  right: number;
  top: number;
  bottom: number;
} {
  if (icon === "port") {
    return { left: -102, right: 106, top: -132, bottom: 82 };
  }
  if (icon === "train") {
    return { left: -104, right: 104, top: -106, bottom: 72 };
  }
  if (icon === "house") {
    return { left: -82, right: 98, top: -108, bottom: 76 };
  }
  if (icon === "skyscraper") {
    return { left: -74, right: 86, top: -162, bottom: 82 };
  }
  return { left: -74, right: 80, top: -116, bottom: 78 };
}

function getTagGeometry(
  tagText: string,
  icon: BuildingIconKind,
  tagPlacement: TagPlacementSide
): {
  tagW: number;
  tagH: number;
  tagX: number;
  tagY: number;
  fontSize: number;
  anchorX: number;
  anchorY: number;
} {
  const clean = (tagText || "").trim();
  let fontSize = clean.length >= 7 ? 33 : clean.length >= 5 ? 36 : 42;
  let estW = estimateTextWidth(clean, fontSize);
  while (fontSize > 26 && estW + 64 > 340) {
    fontSize -= 2;
    estW = estimateTextWidth(clean, fontSize);
  }
  const tagW = Math.max(148, estW + 64);
  const tagH = Math.max(66, Math.round(fontSize * 1.65));
  const ext = getIconLocalExtent(icon);

  if (tagPlacement === "top") {
    const tagX = -tagW / 2;
    const tagY = ext.top - tagH - 18;
    return {
      tagW,
      tagH,
      tagX,
      tagY,
      fontSize,
      anchorX: 0,
      anchorY: ext.top + 8,
    };
  }
  if (tagPlacement === "left") {
    const tagX = ext.left - 30 - tagW;
    const tagY = -Math.round(tagH * 0.56);
    return {
      tagW,
      tagH,
      tagX,
      tagY,
      fontSize,
      anchorX: ext.left + 8,
      anchorY: 0,
    };
  }
  const tagX = ext.right + 30;
  const tagY = -Math.round(tagH * 0.56);
  return {
    tagW,
    tagH,
    tagX,
    tagY,
    fontSize,
    anchorX: ext.right - 8,
    anchorY: 0,
  };
}

export function computeBuildingWithTagBounds(params: {
  x: number;
  y: number;
  tagText?: string;
  label?: string;
  tagSide?: TagPlacementSide;
  scale?: number;
  icon?: BuildingIconKind;
}): Rect {
  const {
    x,
    y,
    tagText = "¥？",
    label = "",
    tagSide = "right",
    scale = 1.0,
    icon = "building",
  } = params;
  const ext = getIconLocalExtent(icon);
  let minX = ext.left;
  let maxX = ext.right;
  let minY = ext.top;
  let maxY = ext.bottom;

  if ((tagText || "").trim()) {
    const tg = getTagGeometry(tagText, icon, tagSide);
    minX = Math.min(minX, tg.tagX - 6);
    maxX = Math.max(maxX, tg.tagX + tg.tagW + 6);
    minY = Math.min(minY, tg.tagY - 6);
    maxY = Math.max(maxY, tg.tagY + tg.tagH + 6);
  }
  if ((label || "").trim()) {
    const lw = estimateTextWidth(label, 36) + 28;
    minX = Math.min(minX, -lw / 2);
    maxX = Math.max(maxX, lw / 2);
    maxY = Math.max(maxY, 132);
  }
  return {
    x: x + minX * scale,
    y: y + minY * scale,
    w: (maxX - minX) * scale,
    h: (maxY - minY) * scale,
  };
}

/**
 * Isometric building with bright yellow/slate comparison tag (zero overlap between icon, tag, and label).
 */
export const IsometricBuildingWithTag: React.FC<{
  x: number;
  y: number;
  tagText?: string;
  label?: string;
  tagSide?: TagPlacementSide;
  scale?: number;
  icon?: BuildingIconKind;
  highlight?: boolean;
}> = ({
  x,
  y,
  tagText = "¥？",
  label = "",
  tagSide = "right",
  scale = 1.0,
  icon = "building",
  highlight = true,
}) => {
  const w = icon === "skyscraper" ? 86 : icon === "house" ? 88 : 78;
  const d = icon === "house" ? 58 : 54;
  const h = icon === "skyscraper" ? 196 : icon === "house" ? 96 : 152;
  const tx = -66;
  const ty = 48;

  const renderTagContent = (txt: string) => {
    const clean = (txt || "").trim();
    const qMatch = clean.match(/([?？]+)$/);
    const mainPart = qMatch ? clean.slice(0, clean.length - qMatch[1].length) : clean;
    const qPart = qMatch ? qMatch[1] : "";
    return { mainPart, qPart };
  };

  const { mainPart, qPart } = renderTagContent(tagText);
  const tg = getTagGeometry(tagText, icon, tagSide);
  const tagBg = highlight ? "#FFD600" : "#F1F5F9";
  const tagStroke = highlight ? "#0B1220" : "#1E293B";

  return (
    <g transform={`translate(${x}, ${y}) scale(${scale})`}>
      <ellipse cx={0} cy={70} rx={96} ry={22} fill="rgba(4, 9, 18, 0.34)" />
      {icon === "port" ? (
        <g>
          {/* Harbor quay + cargo crane + vessel */}
          <polygon points="-92,56 76,56 96,24 -72,24" fill="#CBD5E1" stroke="#0F172A" strokeWidth={4} strokeLinejoin="round" />
          <polygon points="-92,56 76,56 76,74 -92,74" fill="#64748B" stroke="#0F172A" strokeWidth={4} strokeLinejoin="round" />
          <path d="M -52 24 L -52 -118 L 48 -98" fill="none" stroke="#EA580C" strokeWidth={12} strokeLinecap="round" strokeLinejoin="round" />
          <path d="M -52 -118 L 48 -98" fill="none" stroke="#FDBA74" strokeWidth={5} strokeLinecap="round" />
          <line x1={18} y1={-104} x2={18} y2={-24} stroke="#0F172A" strokeWidth={4} />
          <rect x={-4} y={-24} width={44} height={28} rx={4} fill="#EF4444" stroke="#0F172A" strokeWidth={3.5} />
          <polygon points="-14,42 82,42 64,66 -2,66" fill="#1E3A8A" stroke="#0F172A" strokeWidth={3.5} strokeLinejoin="round" />
        </g>
      ) : icon === "train" ? (
        <g>
          {/* Stylized high-speed bullet train front */}
          <rect x={-96} y={48} width={192} height={14} rx={5} fill="#334155" stroke="#0F172A" strokeWidth={3.5} />
          <path d="M -78 48 L -78 -36 Q -78 -86 -16 -96 L 62 -96 Q 82 -96 82 -68 L 82 48 Z" fill="#F8FAFC" stroke="#0F172A" strokeWidth={4.5} strokeLinejoin="round" />
          <path d="M -76 2 L 80 2" stroke="#2563EB" strokeWidth={12} />
          <path d="M -58 -68 L 54 -68 L 62 -30 L -64 -30 Z" fill="#1E293B" stroke="#0F172A" strokeWidth={3} strokeLinejoin="round" />
          <circle cx={-48} cy={24} r={8} fill="#FACC15" stroke="#0F172A" strokeWidth={2.5} />
          <circle cx={52} cy={24} r={8} fill="#FACC15" stroke="#0F172A" strokeWidth={2.5} />
        </g>
      ) : (
        <g>
          {/* Isometric building / skyscraper / house */}
          <polygon
            points={`${tx},${ty} ${tx + w},${ty + d * 0.42} ${tx + w},${ty + d * 0.42 - h} ${tx},${ty - h}`}
            fill={icon === "house" ? "#FEF3C7" : "#FFFFFF"}
            stroke="#0F172A"
            strokeWidth={4}
            strokeLinejoin="round"
          />
          <polygon
            points={`${tx + w},${ty + d * 0.42} ${tx + w + d},${ty} ${tx + w + d},${ty - h} ${tx + w},${ty + d * 0.42 - h}`}
            fill={icon === "house" ? "#FDE68A" : "#CBD5E1"}
            stroke="#0F172A"
            strokeWidth={4}
            strokeLinejoin="round"
          />
          {icon === "house" ? (
            <polygon
              points={`${tx - 10},${ty - h} ${tx + w / 2},${ty - h - 54} ${tx + w + d + 10},${ty - h} ${tx + w},${ty + d * 0.42 - h}`}
              fill="#DC2626"
              stroke="#0F172A"
              strokeWidth={4}
              strokeLinejoin="round"
            />
          ) : (
            <polygon
              points={`${tx},${ty - h} ${tx + w},${ty + d * 0.42 - h} ${tx + w + d},${ty - h} ${tx + d},${ty - d * 0.42 - h}`}
              fill="#E2E8F0"
              stroke="#0F172A"
              strokeWidth={4}
              strokeLinejoin="round"
            />
          )}
          {/* Window grid */}
          {Array.from({ length: icon === "skyscraper" ? 6 : icon === "house" ? 2 : 5 }, (_, row) =>
            [0, 1, 2].map((col) => {
              const wx = tx + 11 + col * 20;
              const wy = ty - h + 18 + row * 24 + col * 4.5;
              return (
                <rect
                  key={`bw-${row}-${col}`}
                  x={wx}
                  y={wy}
                  width={13}
                  height={13}
                  fill="#60A5FA"
                  stroke="#1E293B"
                  strokeWidth={1.5}
                  transform="skewY(15)"
                />
              );
            })
          )}
          {/* Door */}
          <rect x={tx + 24} y={ty - 14} width={22} height={24} fill="#64748B" stroke="#0F172A" strokeWidth={2.5} />
        </g>
      )}

      {/* Non-overlapping hanging/top stat comparison tag */}
      {tagText ? (
        <g>
          {tagSide === "top" ? (
            <>
              <line
                x1={tg.anchorX}
                y1={tg.anchorY}
                x2={0}
                y2={tg.tagY + tg.tagH}
                stroke="#0F172A"
                strokeWidth={4.5}
              />
              <rect
                x={tg.tagX + 3}
                y={tg.tagY + 5}
                width={tg.tagW}
                height={tg.tagH}
                rx={14}
                fill="rgba(0,0,0,0.38)"
              />
              <rect
                x={tg.tagX}
                y={tg.tagY}
                width={tg.tagW}
                height={tg.tagH}
                rx={14}
                fill={tagBg}
                stroke={tagStroke}
                strokeWidth={5}
              />
              <text
                x={0}
                y={tg.tagY + tg.tagH * 0.67}
                textAnchor="middle"
                fill="#0F172A"
                fontSize={tg.fontSize}
                fontWeight={900}
                fontFamily={TOCHI_THEME.thumbnailFontFamily}
              >
                {mainPart}
                {qPart ? (
                  <tspan fill="#DC2626" stroke="#FFFFFF" strokeWidth={4} paintOrder="stroke fill">
                    {qPart}
                  </tspan>
                ) : null}
              </text>
            </>
          ) : (
            <>
              <line
                x1={tg.anchorX}
                y1={tg.anchorY}
                x2={tagSide === "right" ? tg.tagX + 18 : tg.tagX + tg.tagW - 18}
                y2={tg.tagY + tg.tagH / 2}
                stroke="#0F172A"
                strokeWidth={4.5}
              />
              {tagSide === "right" ? (
                <polygon
                  points={`${tg.tagX + 26},${tg.tagY} ${tg.tagX + tg.tagW},${tg.tagY} ${tg.tagX + tg.tagW},${tg.tagY + tg.tagH} ${tg.tagX + 26},${tg.tagY + tg.tagH} ${tg.tagX},${tg.tagY + tg.tagH / 2}`}
                  fill={tagBg}
                  stroke={tagStroke}
                  strokeWidth={5}
                  strokeLinejoin="round"
                />
              ) : (
                <polygon
                  points={`${tg.tagX},${tg.tagY} ${tg.tagX + tg.tagW - 26},${tg.tagY} ${tg.tagX + tg.tagW},${tg.tagY + tg.tagH / 2} ${tg.tagX + tg.tagW - 26},${tg.tagY + tg.tagH} ${tg.tagX},${tg.tagY + tg.tagH}`}
                  fill={tagBg}
                  stroke={tagStroke}
                  strokeWidth={5}
                  strokeLinejoin="round"
                />
              )}
              <circle
                cx={tagSide === "right" ? tg.tagX + 18 : tg.tagX + tg.tagW - 18}
                cy={tg.tagY + tg.tagH / 2}
                r={6}
                fill="#FFFFFF"
                stroke={tagStroke}
                strokeWidth={3}
              />
              <text
                x={tg.tagX + tg.tagW / 2 + (tagSide === "right" ? 8 : -8)}
                y={tg.tagY + tg.tagH * 0.67}
                textAnchor="middle"
                fill="#0F172A"
                fontSize={tg.fontSize}
                fontWeight={900}
                fontFamily={TOCHI_THEME.thumbnailFontFamily}
              >
                {mainPart}
                {qPart ? (
                  <tspan fill="#DC2626" stroke="#FFFFFF" strokeWidth={4} paintOrder="stroke fill">
                    {qPart}
                  </tspan>
                ) : null}
              </text>
            </>
          )}
        </g>
      ) : null}

      {label ? (
        <OutlinedSvgLabel
          x={0}
          y={114}
          text={label}
          fontSize={36}
          fill={highlight ? "#FEF08A" : "#FFFFFF"}
          strokeColor="#080E18"
          strokeWidth={10}
        />
      ) : null}
    </g>
  );
};

/**
 * Bold yellow pointer arrow with crisp dark casing pointing directly at a map target.
 */
export const BoldYellowPointerArrow: React.FC<{
  fromX: number;
  fromY: number;
  toX: number;
  toY: number;
}> = ({ fromX, fromY, toX, toY }) => {
  const dx = toX - fromX;
  const dy = toY - fromY;
  const dist = Math.max(40, Math.hypot(dx, dy));
  const angleDeg = (Math.atan2(dy, dx) * 180) / Math.PI;
  const len = Math.max(80, dist - 28);
  const headLen = 58;
  const shaftEnd = Math.max(20, len - headLen);

  const pts = [
    `0,-17`,
    `${shaftEnd},-17`,
    `${shaftEnd},-40`,
    `${len},0`,
    `${shaftEnd},40`,
    `${shaftEnd},17`,
    `0,17`,
  ].join(" ");

  return (
    <g transform={`translate(${fromX}, ${fromY}) rotate(${angleDeg})`}>
      <polygon points={pts} fill="rgba(0,0,0,0.45)" transform="translate(4, 8)" />
      <polygon
        points={pts}
        fill="#FFD600"
        stroke="#090D16"
        strokeWidth={7.5}
        strokeLinejoin="round"
      />
    </g>
  );
};

/**
 * Concentric white + crimson bullseye city pin used on high-contrast region maps.
 */
export const BullseyeTargetPin: React.FC<{ x: number; y: number; r?: number }> = ({ x, y, r = 24 }) => (
  <g>
    <circle cx={x} cy={y} r={r + 3} fill="rgba(0,0,0,0.45)" />
    <circle cx={x} cy={y} r={r} fill="#FFFFFF" stroke="#111827" strokeWidth={3.5} />
    <circle cx={x} cy={y} r={r * 0.68} fill="#DC2626" />
    <circle cx={x} cy={y} r={r * 0.34} fill="#FFFFFF" />
    <circle cx={x} cy={y} r={r * 0.16} fill="#111827" />
  </g>
);

/**
 * Numbered bullseye pin + outlined name label for 「〇選」 multi-city thumbnails.
 * `labelSide` lets the caller alternate labels above/below to avoid collisions.
 */
export const NumberedCityPin: React.FC<{
  x: number;
  y: number;
  rank: number;
  name: string;
  labelSide: "above" | "below" | "right" | "left";
  emphasize?: boolean;
}> = ({ x, y, rank, name, labelSide, emphasize = false }) => {
  const r = emphasize ? 34 : 28;
  const fontSize = emphasize ? 44 : 38;
  const labelY =
    labelSide === "above"
      ? y - r - 18
      : labelSide === "below"
        ? y + r + fontSize + 6
        : y + Math.round(fontSize * 0.36);
  const labelX = labelSide === "right" ? x + r + 12 : labelSide === "left" ? x - r - 12 : x;
  const anchor: "start" | "middle" | "end" = labelSide === "right" ? "start" : labelSide === "left" ? "end" : "middle";
  return (
    <g>
      <circle cx={x} cy={y + 4} r={r + 4} fill="rgba(0,0,0,0.42)" />
      <circle cx={x} cy={y} r={r} fill={emphasize ? "#DC2626" : "#FFD600"} stroke="#0F172A" strokeWidth={5} />
      <text
        x={x}
        y={y + Math.round(r * 0.42)}
        textAnchor="middle"
        fill={emphasize ? "#FFFFFF" : "#0F172A"}
        fontSize={Math.round(r * 1.25)}
        fontWeight={900}
        fontFamily={TOCHI_THEME.thumbnailFontFamily}
      >
        {rank}
      </text>
      {name ? (
        <OutlinedSvgLabel
          x={labelX}
          y={labelY}
          text={name}
          fontSize={fontSize}
          fill="#FFFFFF"
          strokeColor="#080E18"
          strokeWidth={11}
          textAnchor={anchor}
        />
      ) : null}
    </g>
  );
};

/**
 * Sky-blue or white rounded transit badge (e.g. 上越新幹線).
 */
export const TransitBadge: React.FC<{
  x: number;
  y: number;
  text: string;
  bgColor?: string;
}> = ({ x, y, text, bgColor = "#7DD3FC" }) => {
  const clean = (text || "").trim();
  if (!clean) return null;
  const w = Math.max(170, clean.length * 34 + 44);
  const h = 58;
  return (
    <g transform={`translate(${x - w / 2}, ${y - h / 2})`}>
      <rect x={3} y={6} width={w} height={h} rx={12} fill="rgba(0,0,0,0.42)" />
      <rect x={0} y={0} width={w} height={h} rx={12} fill={bgColor} stroke="#0F172A" strokeWidth={4} />
      <text
        x={w / 2}
        y={40}
        textAnchor="middle"
        fill="#0F172A"
        fontSize={32}
        fontWeight={900}
        fontFamily={TOCHI_THEME.thumbnailFontFamily}
      >
        {clean}
      </text>
    </g>
  );
};
