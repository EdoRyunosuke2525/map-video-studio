import React from "react";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { ChartAnnotation, ChartData } from "../types";
import { FONT_SIZES, SAFE_AREA, TOCHI_THEME } from "../theme";
import { fitTextToBox } from "../utils/textFit";
import {
  estimateTextWidth,
  solveBarAnnotations,
  solveLineChartLayout,
  wrapLabelText,
} from "../utils/layout";

interface MeshAndChartProps {
  chartData: ChartData;
  sourceCitation: string;
  highlightRegionName?: string;
}

/**
 * Bar thickness / type size for horizontal bar charts by item count: a 3-item
 * comparison used to leave ~70% of the plate empty with 42px bars.
 */
export function horizontalBarMetrics(count: number) {
  if (count <= 3) return { barPx: 88, fontPx: 40, valuePx: 52, gap: 44, labelWidth: 380, valueWidth: 300 };
  if (count === 4) return { barPx: 72, fontPx: 36, valuePx: 44, gap: 34, labelWidth: 360, valueWidth: 280 };
  if (count <= 6) return { barPx: 56, fontPx: 30, valuePx: 36, gap: 22, labelWidth: 320, valueWidth: 250 };
  return { barPx: 42, fontPx: 26, valuePx: 28, gap: 14, labelWidth: 280, valueWidth: 220 };
}

/** Count-up text that lands exactly on the source value (keeps its decimals). */
export function formatCountUp(value: number, progress: number): string {
  const decimals = Math.min(2, (String(value).split(".")[1] || "").length);
  const shown = progress >= 1 ? value : value * Math.max(0, progress);
  return shown.toLocaleString("ja-JP", { minimumFractionDigits: decimals, maximumFractionDigits: decimals });
}

function niceAxisMax(rawMax: number): number {
  if (rawMax <= 0) return 10;
  const exp = Math.floor(Math.log10(rawMax));
  const base = Math.pow(10, exp);
  const norm = rawMax / base;
  let step = 10;
  if (norm <= 1.2) step = 1.2;
  else if (norm <= 1.5) step = 1.5;
  else if (norm <= 2) step = 2;
  else if (norm <= 2.5) step = 2.5;
  else if (norm <= 3) step = 3;
  else if (norm <= 4) step = 4;
  else if (norm <= 5) step = 5;
  else if (norm <= 6) step = 6;
  else if (norm <= 8) step = 8;
  return step * base;
}

function formatAxisTick(val: number, unit: string): string {
  if (val === 0) return "0";
  if ((unit === "人" || unit === "万人") && unit === "人" && val >= 10000) {
    const man = val / 10000;
    return Number.isInteger(man) ? `${man}万` : `${man.toFixed(1)}万`;
  }
  return val.toLocaleString();
}

function annotationColorHex(color?: ChartAnnotation["color"]): string {
  if (color === "red") return TOCHI_THEME.highlightRed;
  if (color === "cyan") return TOCHI_THEME.accentCyan;
  return TOCHI_THEME.accentYellow;
}

export const MeshAndChart: React.FC<MeshAndChartProps> = ({
  chartData,
  sourceCitation,
  highlightRegionName,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  if (!chartData || chartData.chart_type === "none" || chartData.items.length === 0) {
    return null;
  }

  const entrance = spring({ frame, fps, config: { damping: 18, stiffness: 100 } });
  const rawMax = Math.max(...chartData.items.map((item) => item.value), 1);
  const axisMax = niceAxisMax(rawMax * 1.1);
  const hBarItems = chartData.items.slice(0, 8);
  const hBar = horizontalBarMetrics(hBarItems.length);
  const unit = chartData.unit || "";
  const annotations = chartData.annotations ?? [];

  // 1. MAP + HORIZONTAL BAR COMPARISON (floating right-bottom panel, un-dimmed map on left)
  if (chartData.chart_type === "map_bar") {
    const items = chartData.items.slice(0, 6);
    const ticks = [0, 0.5, 1].map((f) => Math.round(axisMax * f));
    const rowStep = 68;
    const svgW = 790;
    const svgH = items.length * rowStep + 48;
    const labelW = 258;
    const plotW = 492;

    return (
      <div
        style={{
          position: "absolute",
          right: 48,
          bottom: SAFE_AREA.bottomReserved,
          width: 850,
          backgroundColor: TOCHI_THEME.surfaceCard,
          border: `2px solid ${TOCHI_THEME.surfaceBorder}`,
          borderRadius: 14,
          padding: "22px 28px 20px 28px",
          fontFamily: TOCHI_THEME.displayFontFamily,
          boxShadow: "0 16px 40px rgba(0, 0, 0, 0.52)",
          zIndex: 18,
          opacity: interpolate(frame, [0, 10], [0, 1], { extrapolateRight: "clamp" }),
        }}
      >
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            marginBottom: 14,
            gap: 12,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
            <span
              style={{
                width: 14,
                height: 14,
                borderRadius: "50%",
                backgroundColor: TOCHI_THEME.highlightRed,
                border: "2px solid #F6F7F9",
                display: "inline-block",
              }}
            />
            <span style={{ fontSize: 28, fontWeight: TOCHI_THEME.weightBlack, color: TOCHI_THEME.textWhite }}>
              {chartData.title || highlightRegionName || "比較"}
            </span>
          </div>
          {unit ? (
            <span style={{ fontSize: FONT_SIZES.minCaption, fontWeight: TOCHI_THEME.weightBold, color: TOCHI_THEME.textMuted }}>
              単位: {unit}
            </span>
          ) : null}
        </div>

        <svg width="100%" height={svgH} viewBox={`0 0 ${svgW} ${svgH}`}>
          {ticks.map((t, i) => {
            const x = labelW + (t / axisMax) * plotW;
            return (
              <g key={i}>
                <text
                  x={x}
                  y={24}
                  textAnchor={i === 0 ? "middle" : i === ticks.length - 1 ? "end" : "middle"}
                  fill={TOCHI_THEME.textWhite}
                  fontSize={21}
                  fontWeight={TOCHI_THEME.weightBold}
                  fontFamily={TOCHI_THEME.displayFontFamily}
                >
                  {formatAxisTick(t, unit)}
                  {i === ticks.length - 1 && unit ? unit : ""}
                </text>
                <line
                  x1={x}
                  y1={34}
                  x2={x}
                  y2={items.length * rowStep + 38}
                  stroke={i === 0 ? "rgba(246, 247, 249, 0.8)" : "rgba(148, 163, 184, 0.3)"}
                  strokeWidth={i === 0 ? 2.5 : 1.5}
                />
              </g>
            );
          })}

          {items.map((item, idx) => {
            const reveal = interpolate(frame, [idx * 4 + 4, idx * 4 + 22], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            });
            const barW = Math.max(10, (item.value / axisMax) * plotW * reveal);
            const rowY = 48 + idx * rowStep;
            const barFill = item.highlight ? TOCHI_THEME.highlightRed : TOCHI_THEME.accentBlue;
            const valueText = `${item.value.toLocaleString()}${unit}`;
            const valW = estimateTextWidth(valueText, 23);
            const fitsInside = barW > valW + 26;
            const textX = fitsInside
              ? labelW + 14
              : Math.min(svgW - valW - 10, labelW + barW + 10);

            return (
              <g key={`${item.label}-${idx}`}>
                <text
                  x={labelW - 16}
                  y={rowY + 32}
                  textAnchor="end"
                  fill={item.highlight ? TOCHI_THEME.accentYellow : TOCHI_THEME.textWhite}
                  fontSize={24}
                  fontWeight={TOCHI_THEME.weightBlack}
                  fontFamily={TOCHI_THEME.displayFontFamily}
                >
                  {item.label}
                </text>
                <rect x={labelW} y={rowY + 4} width={barW} height={42} rx={6} fill={barFill} />
                <text
                  x={textX}
                  y={rowY + 33}
                  fill={TOCHI_THEME.textWhite}
                  fontSize={23}
                  fontWeight={TOCHI_THEME.weightBlack}
                  fontFamily={TOCHI_THEME.displayFontFamily}
                >
                  {valueText}
                </text>
              </g>
            );
          })}
        </svg>

        {chartData.footnote ? (
          <div
            style={{
              marginTop: 6,
              fontSize: FONT_SIZES.minCaption,
              color: TOCHI_THEME.textMuted,
              fontWeight: TOCHI_THEME.weightMedium,
              fontFamily: TOCHI_THEME.fontFamily,
            }}
          >
            {chartData.footnote}
          </div>
        ) : null}
      </div>
    );
  }

  // 2. LIGHT EDITORIAL BOOK BAR CHART (warm paper card, 0 baseline, dashed bar & collision-free annotations)
  if (chartData.chart_type === "bar") {
    const items = chartData.items.slice(0, 12);
    const svgW = 1680;
    const svgH = 490;
    const zeroLabel = `0${unit}`;
    const padL = Math.max(120, estimateTextWidth(zeroLabel, 25) + 34);
    const padR = 54;
    const padT = annotations.length > 0 ? 112 : 54;
    const padB = 116;
    const plotW = svgW - padL - padR;
    const plotH = svgH - padT - padB;
    const baseY = padT + plotH;

    const barMeta = items.map((item, idx) => {
      const slotW = plotW / items.length;
      const barW = Math.min(136, slotW * 0.56);
      const cx = padL + slotW * (idx + 0.5);
      const delayScale = interpolate(frame, [idx * 3, idx * 3 + 18], [0, 1], {
        extrapolateLeft: "clamp",
        extrapolateRight: "clamp",
      });
      const h = Math.max(8, (item.value / axisMax) * plotH * entrance * delayScale);
      const y = baseY - h;
      const isDashed = Boolean(item.dashed);
      const ann = annotations.find((a) => a.label === item.label);
      const valueTopY = y - (isDashed ? 52 : 40);
      return { item, idx, slotW, barW, cx, h, y, isDashed, ann, valueTopY };
    });

    const solvedAnns = solveBarAnnotations({
      bars: barMeta
        .filter((b) => b.ann)
        .map((b) => ({
          barIndex: b.idx,
          cx: b.cx,
          targetY: b.valueTopY,
          text: b.ann!.text,
          color: b.ann!.color,
        })),
      bounds: { left: padL, right: svgW - padR, top: 8 },
      fontSize: FONT_SIZES.minCaption,
    });

    return (
      <div
        style={{
          position: "absolute",
          left: SAFE_AREA.marginX,
          right: SAFE_AREA.marginX,
          top: SAFE_AREA.topHeaderCompact,
          bottom: SAFE_AREA.bottomReserved,
          backgroundColor: TOCHI_THEME.paperBg,
          border: `2px solid ${TOCHI_THEME.paperBorder}`,
          borderRadius: 14,
          padding: "24px 40px 20px 40px",
          fontFamily: TOCHI_THEME.displayFontFamily,
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
          boxShadow: "0 18px 46px rgba(0, 0, 0, 0.38)",
          zIndex: 18,
        }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
          <div>
            <div style={{ fontSize: 36, fontWeight: TOCHI_THEME.weightBlack, color: TOCHI_THEME.inkPrimary }}>
              {chartData.title}
            </div>
            {chartData.subtitle ? (
              <div
                style={{
                  fontSize: FONT_SIZES.minCaption,
                  fontWeight: TOCHI_THEME.weightMedium,
                  color: TOCHI_THEME.inkSecondary,
                  marginTop: 4,
                  fontFamily: TOCHI_THEME.fontFamily,
                }}
              >
                {chartData.subtitle}
              </div>
            ) : null}
          </div>
          {unit ? (
            <div style={{ fontSize: FONT_SIZES.minCaption, fontWeight: TOCHI_THEME.weightBold, color: TOCHI_THEME.inkSecondary }}>
              {chartData.y_axis_label || `単位: ${unit}`}
            </div>
          ) : null}
        </div>

        <div style={{ flex: 1, display: "flex", alignItems: "center", minHeight: 0 }}>
          <svg width="100%" height="100%" viewBox={`0 0 ${svgW} ${svgH}`}>
            {[0.5, 1.0].map((frac) => {
              const gy = baseY - plotH * frac;
              return (
                <line
                  key={frac}
                  x1={padL}
                  y1={gy}
                  x2={svgW - padR}
                  y2={gy}
                  stroke="rgba(100, 116, 139, 0.2)"
                  strokeWidth={1.5}
                  strokeDasharray="6 6"
                />
              );
            })}

            <line x1={padL} y1={baseY} x2={svgW - padR} y2={baseY} stroke={TOCHI_THEME.inkSecondary} strokeWidth={3} />
            <text
              x={padL - 14}
              y={baseY + 8}
              textAnchor="end"
              fill={TOCHI_THEME.inkPrimary}
              fontSize={25}
              fontWeight={TOCHI_THEME.weightBlack}
              fontFamily={TOCHI_THEME.displayFontFamily}
            >
              0{unit}
            </text>

            {barMeta.map(({ item, idx, slotW, barW, cx, h, y, isDashed }) => {
              const barColor = item.highlight
                ? TOCHI_THEME.highlightRed
                : isDashed
                  ? "rgba(43, 95, 143, 0.35)"
                  : idx >= items.length - 2
                    ? TOCHI_THEME.accentBlue
                    : "#7FA1C3";

              const labelFont = items.length >= 8 ? 22 : 26;
              const valFont = items.length >= 8 ? 23 : 27;
              const wrappedLines = wrapLabelText(item.label, slotW * 0.9, labelFont, 2);
              const labelLineH = Math.round(labelFont * 1.2);
              const noteY = baseY + 34 + wrappedLines.length * labelLineH;

              return (
                <g key={`${item.label}-${idx}`}>
                  <rect
                    x={cx - barW / 2}
                    y={y}
                    width={barW}
                    height={h}
                    rx={3}
                    fill={barColor}
                    stroke={isDashed ? TOCHI_THEME.accentBlue : item.highlight ? "#992B25" : "none"}
                    strokeWidth={isDashed ? 2.5 : item.highlight ? 2 : 0}
                    strokeDasharray={isDashed ? "7 5" : undefined}
                  />
                  {isDashed ? (
                    <polyline
                      points={`${cx - 14},${y - 4} ${cx},${y - 16} ${cx + 14},${y - 4}`}
                      fill="none"
                      stroke={TOCHI_THEME.accentBlue}
                      strokeWidth={3.5}
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  ) : null}

                  <text
                    x={cx}
                    y={y - (isDashed ? 24 : 12)}
                    textAnchor="middle"
                    fill={TOCHI_THEME.inkPrimary}
                    fontSize={valFont}
                    fontWeight={TOCHI_THEME.weightBlack}
                    fontFamily={TOCHI_THEME.displayFontFamily}
                  >
                    {item.value.toLocaleString()}
                    {unit}
                  </text>

                  {wrappedLines.map((ln, lIdx) => (
                    <text
                      key={lIdx}
                      x={cx}
                      y={baseY + 36 + lIdx * labelLineH}
                      textAnchor="middle"
                      fill={TOCHI_THEME.inkPrimary}
                      fontSize={labelFont}
                      fontWeight={TOCHI_THEME.weightBlack}
                      fontFamily={TOCHI_THEME.displayFontFamily}
                    >
                      {ln}
                    </text>
                  ))}

                  {item.note ? (
                    <text
                      x={cx}
                      y={noteY}
                      textAnchor="middle"
                      fill={TOCHI_THEME.inkSecondary}
                      fontSize={20}
                      fontWeight={TOCHI_THEME.weightMedium}
                      fontFamily={TOCHI_THEME.fontFamily}
                    >
                      {item.note.startsWith("(") || item.note.startsWith("（")
                        ? item.note
                        : `(${item.note})`}
                    </text>
                  ) : null}
                </g>
              );
            })}

            {solvedAnns.map((ann) => (
              <g key={`bar-ann-${ann.barIndex}`}>
                <line
                  x1={ann.cx}
                  y1={ann.targetY}
                  x2={ann.box.x + ann.box.w / 2}
                  y2={ann.box.y + ann.box.h}
                  stroke={TOCHI_THEME.highlightTerracotta}
                  strokeWidth={2.5}
                  strokeDasharray="5 3"
                />
                <rect
                  x={ann.box.x}
                  y={ann.box.y}
                  width={ann.box.w}
                  height={ann.box.h}
                  rx={8}
                  fill="#FDF3D7"
                  stroke={TOCHI_THEME.accentYellow}
                  strokeWidth={2.5}
                />
                <text
                  x={ann.box.x + ann.box.w / 2}
                  y={ann.box.y + 25}
                  textAnchor="middle"
                  fill={TOCHI_THEME.inkPrimary}
                  fontSize={20}
                  fontWeight={TOCHI_THEME.weightBlack}
                  fontFamily={TOCHI_THEME.displayFontFamily}
                >
                  {ann.text}
                </text>
              </g>
            ))}
          </svg>
        </div>

        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <div
            style={{
              fontSize: FONT_SIZES.minCaption,
              fontWeight: TOCHI_THEME.weightMedium,
              color: TOCHI_THEME.inkSecondary,
              fontFamily: TOCHI_THEME.fontFamily,
            }}
          >
            {chartData.footnote || "※数値・年次出典は画面下部に記載"}
          </div>
          {chartData.x_axis_label ? (
            <div style={{ fontSize: FONT_SIZES.minCaption, fontWeight: TOCHI_THEME.weightBold, color: TOCHI_THEME.inkSecondary }}>
              {chartData.x_axis_label}
            </div>
          ) : null}
        </div>
      </div>
    );
  }

  // 3. LINE CHART WITH VERTICAL FLAG MARKERS (dedicated top flag lanes + collision-free values)
  if (chartData.chart_type === "line") {
    const items = chartData.items.slice(0, 12);
    const svgW = 1680;
    const svgH = 515;
    const padL = 128;
    const padR = 96;
    const flagZoneTop = 6;
    const padT = annotations.length > 2 ? 168 : annotations.length > 0 ? 132 : 48;
    const padB = 78;
    const plotW = svgW - padL - padR;
    const plotH = svgH - padT - padB;
    const baseY = padT + plotH;

    const pts = items.map((item, i) => {
      const x = items.length === 1 ? padL + plotW * 0.5 : padL + (i / (items.length - 1)) * plotW;
      const y = baseY - (item.value / axisMax) * plotH;
      return {
        x,
        y,
        label: item.label,
        valueText: `${item.value.toLocaleString()}${unit}`,
        highlight: Boolean(item.highlight),
        item,
        i,
      };
    });

    const solvedLine = solveLineChartLayout({
      points: pts.map((p) => ({
        x: p.x,
        y: p.y,
        label: p.label,
        valueText: p.valueText,
        highlight: p.highlight,
      })),
      annotations,
      plotBounds: { left: padL, right: svgW - padR, top: padT, bottom: baseY },
      flagZoneTop,
      valueFontSize: 25,
      highlightFontSize: 34,
      flagFontSize: 21,
    });

    const d = pts.map((p, i) => `${i === 0 ? "M" : "L"} ${p.x} ${p.y}`).join(" ");
    const drawProgress = interpolate(frame, [0, 32], [0, 1], { extrapolateRight: "clamp" });
    const xSlotW = items.length > 1 ? plotW / (items.length - 1) : plotW;

    return (
      <div
        style={{
          position: "absolute",
          left: SAFE_AREA.marginX,
          right: SAFE_AREA.marginX,
          top: SAFE_AREA.topHeaderCompact,
          bottom: SAFE_AREA.bottomReserved,
          backgroundColor: TOCHI_THEME.surfaceCard,
          border: `2px solid ${TOCHI_THEME.surfaceBorder}`,
          borderRadius: 14,
          padding: "22px 38px 18px 38px",
          fontFamily: TOCHI_THEME.displayFontFamily,
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
          boxShadow: "0 18px 46px rgba(0, 0, 0, 0.45)",
          zIndex: 18,
        }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <div>
            <div style={{ fontSize: 34, fontWeight: TOCHI_THEME.weightBlack, color: TOCHI_THEME.textWhite }}>
              {chartData.title}
            </div>
            {chartData.subtitle ? (
              <div
                style={{
                  fontSize: FONT_SIZES.minCaption,
                  color: TOCHI_THEME.textMuted,
                  fontWeight: TOCHI_THEME.weightMedium,
                  marginTop: 2,
                  fontFamily: TOCHI_THEME.fontFamily,
                }}
              >
                {chartData.subtitle}
              </div>
            ) : null}
          </div>
          <div style={{ fontSize: FONT_SIZES.minCaption, fontWeight: TOCHI_THEME.weightBold, color: TOCHI_THEME.textMuted }}>
            {chartData.y_axis_label || (unit ? `単位: ${unit}` : "")}
          </div>
        </div>

        <div style={{ flex: 1, minHeight: 0 }}>
          <svg width="100%" height="100%" viewBox={`0 0 ${svgW} ${svgH}`}>
            {[0, 0.25, 0.5, 0.75, 1.0].map((frac) => {
              const gy = baseY - plotH * frac;
              const tickVal = Math.round(axisMax * frac);
              return (
                <g key={frac}>
                  <line
                    x1={padL}
                    y1={gy}
                    x2={svgW - padR}
                    y2={gy}
                    stroke={frac === 0 ? "rgba(246,247,249,0.85)" : "rgba(148, 163, 184, 0.22)"}
                    strokeWidth={frac === 0 ? 2.5 : 1.5}
                  />
                  <text
                    x={padL - 16}
                    y={gy + 8}
                    textAnchor="end"
                    fill={TOCHI_THEME.textWhite}
                    fontSize={23}
                    fontWeight={TOCHI_THEME.weightBold}
                    fontFamily={TOCHI_THEME.displayFontFamily}
                  >
                    {formatAxisTick(tickVal, unit)}
                  </text>
                </g>
              );
            })}

            <line x1={padL} y1={padT} x2={padL} y2={baseY} stroke="rgba(246,247,249,0.85)" strokeWidth={2.5} />
            {chartData.x_axis_label ? (
              <text
                x={svgW - padR + 14}
                y={baseY + 8}
                fill={TOCHI_THEME.textWhite}
                fontSize={22}
                fontWeight={TOCHI_THEME.weightBold}
                fontFamily={TOCHI_THEME.displayFontFamily}
              >
                {chartData.x_axis_label}
              </text>
            ) : null}

            {/* Vertical stems from baseline up to dots */}
            {pts.map(({ x, y, item, i }) => (
              <line
                key={`stem-${item.label}-${i}`}
                x1={x}
                y1={baseY}
                x2={x}
                y2={y}
                stroke="rgba(203, 213, 225, 0.36)"
                strokeWidth={3}
              />
            ))}

            {/* Animated trend line */}
            <path
              d={d}
              fill="none"
              stroke={TOCHI_THEME.textWhite}
              strokeWidth={4.5}
              strokeLinecap="round"
              strokeLinejoin="round"
              pathLength={1}
              strokeDasharray={1}
              strokeDashoffset={1 - drawProgress}
            />

            {/* Turning-point flag poles & cards in dedicated top lanes */}
            {solvedLine.flags.map((flag) => {
              const flagColor = annotationColorHex(flag.color);
              const poleBottomY = flag.pointY - 14;
              const laneBottomY = flag.box.y + flag.box.h;
              const boxMidY = flag.box.y + flag.box.h / 2;
              const connectX =
                flag.pointX < flag.box.x
                  ? flag.box.x
                  : flag.pointX > flag.box.x + flag.box.w
                    ? flag.box.x + flag.box.w
                    : flag.pointX;
              const elbowPath =
                Math.abs(flag.pointX - connectX) > 4
                  ? `M ${flag.pointX} ${poleBottomY} L ${flag.pointX} ${boxMidY} L ${connectX} ${boxMidY}`
                  : `M ${flag.pointX} ${poleBottomY} L ${flag.pointX} ${laneBottomY}`;

              return (
                <g key={`flag-${flag.pointIndex}`}>
                  <path
                    d={elbowPath}
                    fill="none"
                    stroke={flagColor}
                    strokeWidth={3.5}
                    strokeDasharray="6 4"
                  />
                  <rect
                    x={flag.box.x}
                    y={flag.box.y}
                    width={flag.box.w}
                    height={flag.box.h}
                    rx={8}
                    fill={TOCHI_THEME.paperSurface}
                    stroke={flagColor}
                    strokeWidth={3}
                  />
                  <text
                    x={flag.box.x + flag.box.w / 2}
                    y={flag.box.y + 30}
                    textAnchor="middle"
                    fill={TOCHI_THEME.inkPrimary}
                    fontSize={21}
                    fontWeight={TOCHI_THEME.weightBlack}
                    fontFamily={TOCHI_THEME.displayFontFamily}
                  >
                    {flag.text}
                  </text>
                </g>
              );
            })}

            {/* Data point circles & X-axis label pills */}
            {pts.map(({ x, y, item, i }) => {
              const xFont = items.length >= 10 ? 20 : 23;
              const rawPillW = estimateTextWidth(item.label, xFont) + 22;
              const pillW = Math.min(Math.max(84, rawPillW), Math.max(88, xSlotW - 8));
              return (
                <g key={`pt-${item.label}-${i}`}>
                  <circle
                    cx={x}
                    cy={y}
                    r={item.highlight ? 13 : 10}
                    fill={item.highlight ? TOCHI_THEME.highlightRed : TOCHI_THEME.accentBlue}
                    stroke={TOCHI_THEME.textWhite}
                    strokeWidth={3.5}
                  />
                  <rect
                    x={x - pillW / 2}
                    y={baseY + 16}
                    width={pillW}
                    height={40}
                    rx={8}
                    fill="rgba(43, 95, 143, 0.78)"
                  />
                  <text
                    x={x}
                    y={baseY + 43}
                    textAnchor="middle"
                    fill={TOCHI_THEME.textWhite}
                    fontSize={xFont}
                    fontWeight={TOCHI_THEME.weightBlack}
                    fontFamily={TOCHI_THEME.displayFontFamily}
                  >
                    {item.label}
                  </text>
                </g>
              );
            })}

            {/* Collision-free data point value labels */}
            {solvedLine.values.map((val) => (
              <g key={`val-${val.pointIndex}`}>
                <rect
                  x={val.box.x}
                  y={val.box.y}
                  width={val.box.w}
                  height={val.box.h}
                  rx={7}
                  fill="rgba(16, 24, 36, 0.88)"
                  stroke={val.highlight ? TOCHI_THEME.accentYellow : "rgba(148, 163, 184, 0.32)"}
                  strokeWidth={val.highlight ? 2 : 1}
                />
                <text
                  x={val.box.x + val.box.w / 2}
                  y={val.box.y + val.fontSize + 4}
                  textAnchor="middle"
                  fill={val.highlight ? TOCHI_THEME.accentYellow : TOCHI_THEME.textWhite}
                  fontSize={val.fontSize}
                  fontWeight={TOCHI_THEME.weightBlack}
                  fontFamily={TOCHI_THEME.displayFontFamily}
                >
                  {val.text}
                </text>
              </g>
            ))}
          </svg>
        </div>

        {chartData.footnote ? (
          <div
            style={{
              fontSize: FONT_SIZES.minCaption,
              fontWeight: TOCHI_THEME.weightMedium,
              color: TOCHI_THEME.textMuted,
              fontFamily: TOCHI_THEME.fontFamily,
            }}
          >
            {chartData.footnote}
          </div>
        ) : null}
      </div>
    );
  }

  // 4. HORIZONTAL BAR / MESH (warm editorial book plate)
  return (
    <div
      style={{
        position: "absolute",
        left: SAFE_AREA.marginX,
        right: SAFE_AREA.marginX,
        top: SAFE_AREA.topHeaderCompact,
        bottom: SAFE_AREA.bottomReserved,
        backgroundColor: TOCHI_THEME.paperBg,
        border: `2px solid ${TOCHI_THEME.paperBorder}`,
        borderRadius: 14,
        padding: "24px 40px",
        fontFamily: TOCHI_THEME.displayFontFamily,
        display: "flex",
        flexDirection: "column",
        justifyContent: "space-between",
        boxShadow: "0 18px 44px rgba(0, 0, 0, 0.35)",
        zIndex: 18,
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
        <div>
          <div
            style={{
              width: 56,
              height: 6,
              backgroundColor: TOCHI_THEME.highlightRed,
              marginBottom: 8,
              borderRadius: 3,
            }}
          />
          <div style={{ fontSize: 34, fontWeight: TOCHI_THEME.weightBlack, color: TOCHI_THEME.inkPrimary }}>
            {chartData.title}
          </div>
        </div>
        <div
          style={{
            backgroundColor: TOCHI_THEME.paperSurface,
            border: `1.5px solid ${TOCHI_THEME.paperBorder}`,
            borderRadius: 8,
            padding: "8px 18px",
            fontSize: FONT_SIZES.minCaption,
            fontWeight: TOCHI_THEME.weightBold,
            color: TOCHI_THEME.inkSecondary,
          }}
        >
          単位: {unit || "指標"} {sourceCitation ? ` / ${sourceCitation}` : ""}
        </div>
      </div>

      {chartData.chart_type === "horizontal_bar" ? (
        <div
          style={{
            flex: 1,
            display: "flex",
            flexDirection: "column",
            justifyContent: "center",
            gap: hBar.gap,
            padding: "0 12px",
          }}
        >
          {hBarItems.map((item, idx) => {
            const start = 6 + idx * 7;
            const reveal = interpolate(frame, [start, start + 26], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
              easing: (t) => 1 - Math.pow(1 - t, 3),
            });
            const pct = Math.max(2, (item.value / axisMax) * 100 * reveal);
            const color = item.highlight ? TOCHI_THEME.highlightRed : TOCHI_THEME.accentBlue;
            const labelFit = fitTextToBox(item.label, {
              maxWidthPx: hBar.labelWidth,
              maxLines: 2,
              maxFontPx: hBar.fontPx,
              minFontPx: 20,
            });
            const shownValue = formatCountUp(item.value, reveal);
            return (
              <div key={`${item.label}-${idx}`} style={{ display: "flex", alignItems: "center", gap: 22 }}>
                <div
                  style={{
                    width: hBar.labelWidth,
                    textAlign: "right",
                    fontSize: labelFit.fontSize,
                    lineHeight: 1.18,
                    fontWeight: TOCHI_THEME.weightBold,
                    color: item.highlight ? TOCHI_THEME.highlightRed : TOCHI_THEME.inkPrimary,
                  }}
                >
                  {labelFit.lines.map((line, li) => (
                    <div key={li}>{line}</div>
                  ))}
                </div>
                <div
                  style={{
                    flex: 1,
                    height: hBar.barPx,
                    backgroundColor: "#E4E1D8",
                    borderRadius: 8,
                    overflow: "hidden",
                    position: "relative",
                    display: "flex",
                    alignItems: "center",
                  }}
                >
                  <div
                    style={{
                      width: `${pct}%`,
                      height: "100%",
                      backgroundColor: color,
                      borderRadius: 8,
                      boxShadow: item.highlight ? "0 0 0 3px rgba(200, 62, 55, 0.22)" : undefined,
                    }}
                  />
                </div>
                <div
                  style={{
                    width: hBar.valueWidth,
                    fontSize: hBar.valuePx,
                    fontWeight: TOCHI_THEME.weightBlack,
                    color: item.highlight ? TOCHI_THEME.highlightRed : TOCHI_THEME.inkPrimary,
                    fontVariantNumeric: "tabular-nums",
                    whiteSpace: "nowrap",
                  }}
                >
                  {shownValue}
                  <span style={{ fontSize: Math.round(hBar.valuePx * 0.62), marginLeft: 6 }}>{unit}</span>
                </div>
              </div>
            );
          })}
        </div>
      ) : (
        <div
          style={{
            flex: 1,
            display: "grid",
            gridTemplateColumns: "repeat(4, 1fr)",
            gap: 16,
            alignContent: "center",
          }}
        >
          {chartData.items.map((item, idx) => {
            const ratio = item.value / axisMax;
            const reveal = interpolate(frame, [idx * 4, idx * 4 + 16], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            });
            const cellBg = item.highlight
              ? `rgba(200, 62, 55, ${0.14 + 0.18 * ratio})`
              : `rgba(43, 95, 143, ${0.08 + 0.16 * ratio})`;
            return (
              <div
                key={item.label}
                style={{
                  backgroundColor: cellBg,
                  border: item.highlight
                    ? `2.5px solid ${TOCHI_THEME.highlightRed}`
                    : `1.5px solid ${TOCHI_THEME.paperBorder}`,
                  borderRadius: 10,
                  padding: "18px 20px",
                  opacity: reveal,
                  transform: `scale(${0.92 + 0.08 * reveal})`,
                }}
              >
                <div style={{ fontSize: 22, color: TOCHI_THEME.inkPrimary, fontWeight: TOCHI_THEME.weightBold }}>
                  {item.label}
                </div>
                <div
                  style={{
                    fontSize: 36,
                    fontWeight: TOCHI_THEME.weightBlack,
                    color: item.highlight ? TOCHI_THEME.highlightRed : TOCHI_THEME.accentBlue,
                    marginTop: 6,
                  }}
                >
                  {item.value.toLocaleString()} {unit}
                </div>
              </div>
            );
          })}
        </div>
      )}

      {chartData.footnote ? (
        <div
          style={{
            marginTop: 10,
            fontSize: FONT_SIZES.minCaption,
            fontWeight: TOCHI_THEME.weightMedium,
            color: TOCHI_THEME.inkSecondary,
            fontFamily: TOCHI_THEME.fontFamily,
          }}
        >
          {chartData.footnote}
        </div>
      ) : null}
    </div>
  );
};
