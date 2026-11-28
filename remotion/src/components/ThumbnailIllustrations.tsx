import React from "react";
import { TOCHI_THEME } from "../theme";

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

/**
 * Isometric building with bright yellow comparison tag (e.g. ¥?, population, rent comparison).
 */
export const IsometricBuildingWithTag: React.FC<{
  x: number;
  y: number;
  tagText?: string;
  label?: string;
  tagSide?: "left" | "right";
  scale?: number;
  icon?: "skyscraper" | "building" | "port" | "train" | "house";
}> = ({ x, y, tagText = "¥？", label = "", tagSide = "right", scale = 1.0, icon = "building" }) => {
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
  const tagW = Math.max(150, tagText.length * 36 + 68);
  const tagH = 88;
  const tagX = tagSide === "right" ? 48 : -84 - tagW;
  const tagY = -62;

  return (
    <g transform={`translate(${x}, ${y}) scale(${scale})`}>
      <ellipse cx={0} cy={70} rx={104} ry={24} fill="rgba(4, 9, 18, 0.36)" />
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
            fill={icon === "house" ? "#FDE68A" : "#D1D5DB"}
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
              fill="#E5E7EB"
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
                  fill="#93C5FD"
                  stroke="#1E293B"
                  strokeWidth={1.5}
                  transform={`skewY(15)`}
                />
              );
            })
          )}
          {/* Door */}
          <rect x={tx + 24} y={ty - 14} width={22} height={24} fill="#64748B" stroke="#0F172A" strokeWidth={2.5} />
        </g>
      )}

      {/* Hanging tag cord & price/stat tag */}
      {tagText ? (
        <g>
          <line
            x1={tagSide === "right" ? tx + w + 8 : tx + 10}
            y1={ty - h + 34}
            x2={tagSide === "right" ? tagX + 18 : tagX + tagW - 18}
            y2={tagY + tagH / 2}
            stroke="#0F172A"
            strokeWidth={4}
          />
          {tagSide === "right" ? (
            <polygon
              points={`${tagX + 26},${tagY} ${tagX + tagW},${tagY} ${tagX + tagW},${tagY + tagH} ${tagX + 26},${tagY + tagH} ${tagX},${tagY + tagH / 2}`}
              fill="#FFD600"
              stroke="#0B1220"
              strokeWidth={5}
              strokeLinejoin="round"
            />
          ) : (
            <polygon
              points={`${tagX},${tagY} ${tagX + tagW - 26},${tagY} ${tagX + tagW},${tagY + tagH / 2} ${tagX + tagW - 26},${tagY + tagH} ${tagX},${tagY + tagH}`}
              fill="#FFD600"
              stroke="#0B1220"
              strokeWidth={5}
              strokeLinejoin="round"
            />
          )}
          <circle
            cx={tagSide === "right" ? tagX + 18 : tagX + tagW - 18}
            cy={tagY + tagH / 2}
            r={6}
            fill="#FFFFFF"
            stroke="#0B1220"
            strokeWidth={3}
          />
          <text
            x={tagX + tagW / 2 + (tagSide === "right" ? 8 : -8)}
            y={tagY + 60}
            textAnchor="middle"
            fill="#0F172A"
            fontSize={44}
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
        </g>
      ) : null}

      {label ? (
        <OutlinedSvgLabel
          x={0}
          y={110}
          text={label}
          fontSize={36}
          fill="#FFFFFF"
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
