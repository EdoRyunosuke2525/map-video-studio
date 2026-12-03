import React from "react";
import { Img, staticFile } from "remotion";
import { TOCHI_THEME } from "../theme";
import { ThumbnailSplitPanel } from "../types";
import { polygonToSvgPath } from "../utils/geoPath";
import { estimateTextWidth } from "../utils/layout";

// Geometry mirrors src/assets/thumbnail_framing.py (SPLIT_PANEL_*, SPLIT_DIVIDER, SPLIT_SUBJECT_BOX).
const DIVIDER_TOP_X = 1000;
const DIVIDER_BOTTOM_X = 920;
const VS_Y = 690;
const TAG_BASELINE_Y = 984;
const OUT_SCALE = 1280 / 1920;

const dividerXAt = (y: number) => DIVIDER_TOP_X + (DIVIDER_BOTTOM_X - DIVIDER_TOP_X) * (y / 1080);

/** CSS clip-path (in the panel's own output px) that cuts each panel along the slanted divider. */
function panelClip(panel: ThumbnailSplitPanel, k: number): string {
  const top = (DIVIDER_TOP_X - panel.x) * k;
  const bottom = (DIVIDER_BOTTOM_X - panel.x) * k;
  const w = panel.w * k;
  const h = panel.h * k;
  if (panel.side === "left") {
    return `polygon(0px 0px, ${top}px 0px, ${bottom}px ${h}px, 0px ${h}px)`;
  }
  return `polygon(${top}px 0px, ${w}px 0px, ${w}px ${h}px, ${bottom}px ${h}px)`;
}

/** Backdrop images of both panels (drawn where the shared map backdrop would be). */
export const SplitCompareBackdrops: React.FC<{ panels: ThumbnailSplitPanel[]; assetBase: string }> = ({
  panels,
  assetBase,
}) => (
  <>
    {panels.map((pn) => (
      <div
        key={`split-bg-${pn.side}`}
        style={{
          position: "absolute",
          left: pn.x * OUT_SCALE,
          top: 0,
          width: pn.w * OUT_SCALE,
          height: pn.h * OUT_SCALE,
          overflow: "hidden",
          clipPath: panelClip(pn, OUT_SCALE),
        }}
      >
        <Img
          src={staticFile(`${assetBase}/${pn.imagePath}`)}
          style={{
            width: "100%",
            height: "100%",
            objectFit: "fill",
            filter: pn.winner
              ? "brightness(1.04) contrast(1.10) saturate(1.18)"
              : "brightness(0.92) contrast(1.06) saturate(0.95)",
          }}
        />
      </div>
    ))}
  </>
);

/** Outlines, divider, VS badge and the big "city + number" tags (1920x1080 SVG space). */
export const SplitCompareOverlay: React.FC<{ panels: ThumbnailSplitPanel[] }> = ({ panels }) => {
  const vsX = dividerXAt(VS_Y);
  return (
    <svg width={1280} height={720} viewBox="0 0 1920 1080" style={{ position: "absolute", inset: 0, zIndex: 4 }}>
      {/* Subject outlines: winner crimson, the other cobalt (same colours as the shared-map mode) */}
      {panels.map((pn) =>
        pn.polygons.map((ring, i) => {
          const d = polygonToSvgPath(ring);
          const fill = pn.winner ? "rgba(235, 24, 48, 0.80)" : "rgba(37, 99, 235, 0.74)";
          return (
            <g key={`split-poly-${pn.side}-${i}`}>
              <path d={d} fill="none" stroke="#080E18" strokeWidth={16} strokeLinejoin="round" opacity={0.75} />
              <path d={d} fill={fill} stroke="#FFFFFF" strokeWidth={7} strokeLinejoin="round" />
            </g>
          );
        })
      )}
      {/* City pin when no outline could be resolved */}
      {panels
        .filter((pn) => pn.polygons.length === 0)
        .map((pn) => (
          <g key={`split-pin-${pn.side}`}>
            <circle cx={pn.centroid.x} cy={pn.centroid.y} r={34} fill={pn.winner ? "#EB1830" : "#2563EB"} stroke="#FFFFFF" strokeWidth={8} />
          </g>
        ))}

      {/* Slanted divider */}
      <line x1={DIVIDER_TOP_X} y1={-10} x2={DIVIDER_BOTTOM_X} y2={1090} stroke="#080E18" strokeWidth={26} opacity={0.55} />
      <line x1={DIVIDER_TOP_X} y1={-10} x2={DIVIDER_BOTTOM_X} y2={1090} stroke="#FFFFFF" strokeWidth={12} />

      {/* VS badge on the divider */}
      <circle cx={vsX} cy={VS_Y} r={96} fill="#080E18" opacity={0.45} transform="translate(0, 8)" />
      <circle cx={vsX} cy={VS_Y} r={90} fill="#FFD600" stroke="#0F172A" strokeWidth={9} />
      <text
        x={vsX}
        y={VS_Y + 31}
        textAnchor="middle"
        fontFamily={TOCHI_THEME.thumbnailFontFamily}
        fontSize={88}
        fontWeight={900}
        fontStyle="italic"
        fill="#0F172A"
      >
        VS
      </text>

      {/* "大阪市 275万人" tags at the bottom of each panel */}
      {panels.map((pn) => {
        const labelFs = 62;
        const valueFs = pn.winner ? 112 : 96;
        const gap = 18;
        const labelW = estimateTextWidth(pn.label, labelFs);
        const valueW = pn.tagText ? estimateTextWidth(pn.tagText, valueFs) : 0;
        const total = labelW + (valueW ? gap + valueW : 0);
        const panelLeft = pn.side === "left" ? 40 : DIVIDER_TOP_X + 30;
        const panelRight = pn.side === "left" ? DIVIDER_BOTTOM_X - 30 : 1880;
        const cx = Math.min(panelRight - total / 2, Math.max(panelLeft + total / 2, (panelLeft + panelRight) / 2));
        const x0 = cx - total / 2;
        return (
          <g key={`split-tag-${pn.side}`}>
            <rect
              x={x0 - 28}
              y={TAG_BASELINE_Y - valueFs - 6}
              width={total + 56}
              height={valueFs + 34}
              rx={20}
              fill="rgba(8, 14, 24, 0.78)"
              stroke={pn.winner ? "#FFD600" : "#FFFFFF"}
              strokeWidth={5}
            />
            <text
              x={x0}
              y={TAG_BASELINE_Y - 8}
              fontFamily={TOCHI_THEME.thumbnailFontFamily}
              fontSize={labelFs}
              fontWeight={900}
              fill="#FFFFFF"
            >
              {pn.label}
            </text>
            {pn.tagText ? (
              <text
                x={x0 + labelW + gap}
                y={TAG_BASELINE_Y}
                fontFamily={TOCHI_THEME.thumbnailFontFamily}
                fontSize={valueFs}
                fontWeight={900}
                fill={pn.winner ? "#FFD600" : "#FFFFFF"}
              >
                {pn.tagText}
              </text>
            ) : null}
          </g>
        );
      })}
    </svg>
  );
};
