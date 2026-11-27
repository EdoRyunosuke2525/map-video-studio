import React from "react";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { ChartAnnotation, ChartData } from "../types";
import { TOCHI_THEME } from "../theme";

interface MeshAndChartProps {
  chartData: ChartData;
  sourceCitation: string;
  highlightRegionName?: string;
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
  const unit = chartData.unit || "";
  const annotations = chartData.annotations ?? [];

  // 1. MAP + HORIZONTAL BAR COMPARISON (Ref Image 7: floating right-bottom panel, un-dimmed map on left)
  if (chartData.chart_type === "map_bar") {
    const items = chartData.items.slice(0, 6);
    const ticks = [0, 0.5, 1].map((f) => Math.round(axisMax * f));

    return (
      <div
        style={{
          position: "absolute",
          right: 52,
          bottom: 178,
          width: 780,
          backgroundColor: "rgba(12, 26, 48, 0.90)",
          border: "2px solid rgba(248, 250, 252, 0.34)",
          borderRadius: 18,
          padding: "22px 28px 20px 28px",
          fontFamily: TOCHI_THEME.fontFamily,
          boxShadow: "0 20px 54px rgba(0, 0, 0, 0.65)",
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
          <div style={{ display: "flex", alignItems: "center", gap: 10 }}>
            <span
              style={{
                width: 14,
                height: 14,
                borderRadius: "50%",
                backgroundColor: TOCHI_THEME.highlightRed,
                border: "2px solid #FFFFFF",
                display: "inline-block",
              }}
            />
            <span style={{ fontSize: 22, fontWeight: 900, color: TOCHI_THEME.textWhite }}>
              {chartData.title || highlightRegionName || "比較"}
            </span>
          </div>
          {unit ? (
            <span style={{ fontSize: 15, fontWeight: 700, color: TOCHI_THEME.textMuted }}>
              単位: {unit}
            </span>
          ) : null}
        </div>

        <svg width="100%" height={items.length * 64 + 44} viewBox={`0 0 724 ${items.length * 64 + 44}`}>
          {(() => {
            const labelW = 248;
            const plotW = 452;
            return (
              <g>
                {ticks.map((t, i) => {
                  const x = labelW + (t / axisMax) * plotW;
                  return (
                    <g key={i}>
                      <text
                        x={x}
                        y={20}
                        textAnchor={i === 0 ? "middle" : i === ticks.length - 1 ? "end" : "middle"}
                        fill={TOCHI_THEME.textWhite}
                        fontSize={19}
                        fontWeight={800}
                        fontFamily={TOCHI_THEME.fontFamily}
                      >
                        {formatAxisTick(t, unit)}
                        {i === ticks.length - 1 && unit ? unit : ""}
                      </text>
                      <line
                        x1={x}
                        y1={30}
                        x2={x}
                        y2={items.length * 64 + 34}
                        stroke={i === 0 ? "rgba(248, 250, 252, 0.8)" : "rgba(148, 163, 184, 0.35)"}
                        strokeWidth={i === 0 ? 2 : 1.5}
                      />
                    </g>
                  );
                })}

                {items.map((item, idx) => {
                  const reveal = interpolate(frame, [idx * 4 + 4, idx * 4 + 22], [0, 1], {
                    extrapolateLeft: "clamp",
                    extrapolateRight: "clamp",
                  });
                  const barW = Math.max(8, (item.value / axisMax) * plotW * reveal);
                  const rowY = 44 + idx * 64;
                  const barFill = item.highlight ? "#EF4444" : "#3B82F6";
                  const valueText = `${item.value.toLocaleString()}${unit}`;
                  const fitsInside = barW > 145;

                  return (
                    <g key={`${item.label}-${idx}`}>
                      <text
                        x={labelW - 14}
                        y={rowY + 30}
                        textAnchor="end"
                        fill={TOCHI_THEME.textWhite}
                        fontSize={22}
                        fontWeight={800}
                        fontFamily={TOCHI_THEME.fontFamily}
                      >
                        {item.label}
                      </text>
                      <rect
                        x={labelW}
                        y={rowY + 4}
                        width={barW}
                        height={38}
                        rx={8}
                        fill={barFill}
                      />
                      <text
                        x={fitsInside ? labelW + 14 : labelW + barW + 10}
                        y={rowY + 30}
                        fill={TOCHI_THEME.textWhite}
                        fontSize={21}
                        fontWeight={900}
                        fontFamily={TOCHI_THEME.fontFamily}
                      >
                        {valueText}
                      </text>
                    </g>
                  );
                })}
              </g>
            );
          })()}
        </svg>

        {chartData.footnote ? (
          <div style={{ marginTop: 6, fontSize: 15, color: TOCHI_THEME.textMuted, fontWeight: 600 }}>
            {chartData.footnote}
          </div>
        ) : null}
      </div>
    );
  }

  // 2. LIGHT DOCUMENTARY BAR CHART (Ref Image 2: off-white rounded card, 0 baseline, dashed bar & footnote)
  if (chartData.chart_type === "bar") {
    const items = chartData.items.slice(0, 12);
    const svgW = 1640;
    const svgH = 440;
    const padL = 96;
    const padR = 54;
    const padT = annotations.length > 0 ? 74 : 46;
    const padB = 92;
    const plotW = svgW - padL - padR;
    const plotH = svgH - padT - padB;
    const baseY = padT + plotH;

    return (
      <div
        style={{
          position: "absolute",
          left: 72,
          right: 72,
          top: 175,
          bottom: 175,
          background: "linear-gradient(180deg, #F3F4F1 0%, #E5E7E3 100%)",
          borderRadius: 18,
          padding: "26px 40px 22px 40px",
          fontFamily: TOCHI_THEME.fontFamily,
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
          boxShadow: "0 24px 60px rgba(0, 0, 0, 0.52)",
          zIndex: 18,
        }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "baseline" }}>
          <div>
            <div style={{ fontSize: 30, fontWeight: 900, color: "#111827" }}>
              {chartData.title}
            </div>
            {chartData.subtitle ? (
              <div style={{ fontSize: 18, fontWeight: 700, color: "#475569", marginTop: 4 }}>
                {chartData.subtitle}
              </div>
            ) : null}
          </div>
          {unit ? (
            <div style={{ fontSize: 17, fontWeight: 800, color: "#334155" }}>
              {chartData.y_axis_label || `単位: ${unit}`}
            </div>
          ) : null}
        </div>

        <div style={{ flex: 1, display: "flex", alignItems: "center" }}>
          <svg width="100%" height="100%" viewBox={`0 0 ${svgW} ${svgH}`}>
            {/* Subtle horizontal gridlines */}
            {[0.5, 1.0].map((frac) => {
              const gy = baseY - plotH * frac;
              return (
                <line
                  key={frac}
                  x1={padL}
                  y1={gy}
                  x2={svgW - padR}
                  y2={gy}
                  stroke="rgba(100, 116, 139, 0.16)"
                  strokeWidth={1.5}
                  strokeDasharray="6 6"
                />
              );
            })}

            {/* Baseline + 0 unit label */}
            <line x1={padL} y1={baseY} x2={svgW - padR} y2={baseY} stroke="#64748B" strokeWidth={2.5} />
            <text
              x={padL - 12}
              y={baseY + 6}
              textAnchor="end"
              fill="#334155"
              fontSize={22}
              fontWeight={800}
              fontFamily={TOCHI_THEME.fontFamily}
            >
              0{unit}
            </text>

            {items.map((item, idx) => {
              const slotW = plotW / items.length;
              const barW = Math.min(130, slotW * 0.56);
              const cx = padL + slotW * (idx + 0.5);
              const delayScale = interpolate(frame, [idx * 3, idx * 3 + 18], [0, 1], {
                extrapolateLeft: "clamp",
                extrapolateRight: "clamp",
              });
              const h = Math.max(8, (item.value / axisMax) * plotH * entrance * delayScale);
              const y = baseY - h;
              const isDashed = Boolean(item.dashed);
              const barColor = item.highlight
                ? "#F59E0B"
                : isDashed
                  ? "rgba(147, 197, 253, 0.45)"
                  : idx >= items.length - 2
                    ? "#2563EB"
                    : "#93C5FD";

              const ann = annotations.find((a) => a.label === item.label);
              const labelFont = items.length >= 8 ? 20 : 25;
              const valFont = items.length >= 8 ? 19 : 23;

              return (
                <g key={`${item.label}-${idx}`}>
                  <rect
                    x={cx - barW / 2}
                    y={y}
                    width={barW}
                    height={h}
                    rx={2}
                    fill={barColor}
                    stroke={isDashed ? "#2563EB" : item.highlight ? "#D97706" : "none"}
                    strokeWidth={isDashed ? 2.5 : item.highlight ? 2 : 0}
                    strokeDasharray={isDashed ? "7 5" : undefined}
                  />
                  {isDashed ? (
                    <polyline
                      points={`${cx - 14},${y - 4} ${cx},${y - 16} ${cx + 14},${y - 4}`}
                      fill="none"
                      stroke="#1E3A8A"
                      strokeWidth={3.5}
                      strokeLinecap="round"
                      strokeLinejoin="round"
                    />
                  ) : null}

                  <text
                    x={cx}
                    y={y - (isDashed ? 24 : 12)}
                    textAnchor="middle"
                    fill="#111827"
                    fontSize={valFont}
                    fontWeight={900}
                    fontFamily={TOCHI_THEME.fontFamily}
                  >
                    {item.value.toLocaleString()}
                    {unit}
                  </text>

                  <text
                    x={cx}
                    y={baseY + 34}
                    textAnchor="middle"
                    fill="#111827"
                    fontSize={labelFont}
                    fontWeight={900}
                    fontFamily={TOCHI_THEME.fontFamily}
                  >
                    {item.label}
                  </text>
                  {item.note ? (
                    <text
                      x={cx}
                      y={baseY + 64}
                      textAnchor="middle"
                      fill="#334155"
                      fontSize={items.length >= 8 ? 16 : 19}
                      fontWeight={700}
                      fontFamily={TOCHI_THEME.fontFamily}
                    >
                      {item.note.startsWith("(") || item.note.startsWith("（")
                        ? item.note
                        : `(${item.note})`}
                    </text>
                  ) : null}

                  {ann ? (
                    <g>
                      <line
                        x1={cx}
                        y1={y - 36}
                        x2={cx}
                        y2={padT - 18}
                        stroke="#B45309"
                        strokeWidth={2}
                        strokeDasharray="4 3"
                      />
                      <rect
                        x={cx - 86}
                        y={padT - 48}
                        width={172}
                        height={30}
                        rx={8}
                        fill="#FEF3C7"
                        stroke="#D97706"
                        strokeWidth={2}
                      />
                      <text
                        x={cx}
                        y={padT - 27}
                        textAnchor="middle"
                        fill="#78350F"
                        fontSize={16}
                        fontWeight={900}
                        fontFamily={TOCHI_THEME.fontFamily}
                      >
                        {ann.text}
                      </text>
                    </g>
                  ) : null}
                </g>
              );
            })}
          </svg>
        </div>

        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <div style={{ fontSize: 19, fontWeight: 800, color: "#334155" }}>
            {chartData.footnote || "※数値・年次出典は画面下部に記載"}
          </div>
          {chartData.x_axis_label ? (
            <div style={{ fontSize: 16, fontWeight: 700, color: "#475569" }}>
              {chartData.x_axis_label}
            </div>
          ) : null}
        </div>
      </div>
    );
  }

  // 3. LINE CHART WITH VERTICAL FLAG MARKERS (Ref Image 4: dark navy glass + yellow flags)
  if (chartData.chart_type === "line") {
    const items = chartData.items.slice(0, 12);
    const svgW = 1640;
    const svgH = 470;
    const padL = 110;
    const padR = 70;
    const padT = 50;
    const padB = 72;
    const plotW = svgW - padL - padR;
    const plotH = svgH - padT - padB;
    const baseY = padT + plotH;

    const pts = items.map((item, i) => {
      const x = items.length === 1 ? padL + plotW * 0.5 : padL + (i / (items.length - 1)) * plotW;
      const y = baseY - (item.value / axisMax) * plotH;
      return { x, y, item, i };
    });
    const d = pts.map((p, i) => `${i === 0 ? "M" : "L"} ${p.x} ${p.y}`).join(" ");
    const drawProgress = interpolate(frame, [0, 32], [0, 1], { extrapolateRight: "clamp" });

    return (
      <div
        style={{
          position: "absolute",
          left: 72,
          right: 72,
          top: 175,
          bottom: 175,
          backgroundColor: "rgba(13, 27, 50, 0.90)",
          border: "2px solid rgba(148, 163, 184, 0.34)",
          borderRadius: 20,
          padding: "24px 38px 20px 38px",
          fontFamily: TOCHI_THEME.fontFamily,
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
          boxShadow: "0 22px 58px rgba(0, 0, 0, 0.55)",
          zIndex: 18,
        }}
      >
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
          <div>
            <div style={{ fontSize: 28, fontWeight: 900, color: TOCHI_THEME.textWhite }}>
              {chartData.title}
            </div>
            {chartData.subtitle ? (
              <div style={{ fontSize: 17, color: TOCHI_THEME.textMuted, marginTop: 2 }}>
                {chartData.subtitle}
              </div>
            ) : null}
          </div>
          <div style={{ fontSize: 18, fontWeight: 700, color: TOCHI_THEME.textMuted }}>
            {chartData.y_axis_label || (unit ? `単位: ${unit}` : "")}
          </div>
        </div>

        <div style={{ flex: 1 }}>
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
                    stroke={frac === 0 ? "rgba(248,250,252,0.85)" : "rgba(148, 163, 184, 0.22)"}
                    strokeWidth={frac === 0 ? 2.5 : 1.5}
                  />
                  <text
                    x={padL - 14}
                    y={gy + 7}
                    textAnchor="end"
                    fill={TOCHI_THEME.textWhite}
                    fontSize={20}
                    fontWeight={800}
                    fontFamily={TOCHI_THEME.fontFamily}
                  >
                    {formatAxisTick(tickVal, unit)}
                  </text>
                </g>
              );
            })}

            {/* Y and X axis lines */}
            <line x1={padL} y1={padT} x2={padL} y2={baseY} stroke="rgba(248,250,252,0.85)" strokeWidth={2.5} />
            {chartData.x_axis_label ? (
              <text
                x={svgW - padR + 12}
                y={baseY + 8}
                fill={TOCHI_THEME.textWhite}
                fontSize={20}
                fontWeight={800}
                fontFamily={TOCHI_THEME.fontFamily}
              >
                {chartData.x_axis_label}
              </text>
            ) : null}

            {/* Animated trend line */}
            <path
              d={d}
              fill="none"
              stroke="rgba(248, 250, 252, 0.88)"
              strokeWidth={4}
              strokeLinecap="round"
              strokeLinejoin="round"
              pathLength={1}
              strokeDasharray={1}
              strokeDashoffset={1 - drawProgress}
            />

            {/* Vertical stems, dots, values, and staggered turning-point flags */}
            {pts.map(({ x, y, item, i }) => {
              const ann = annotations.find((a) => a.label === item.label);
              const annIdx = ann ? annotations.indexOf(ann) : -1;
              const flagY = padT + 20 + (annIdx % 3) * 86;
              const flagColor = annotationColorHex(ann?.color);
              const valStr = `${item.value.toLocaleString()}${unit}`;
              const placeLeft = i > 0 && x > svgW - padR - 140;

              return (
                <g key={`${item.label}-${i}`}>
                  <line
                    x1={x}
                    y1={baseY}
                    x2={x}
                    y2={y}
                    stroke="rgba(203, 213, 225, 0.5)"
                    strokeWidth={3}
                  />
                  <circle
                    cx={x}
                    cy={y}
                    r={item.highlight ? 12 : 9}
                    fill={item.highlight ? TOCHI_THEME.highlightRed : "#1E3A8A"}
                    stroke={TOCHI_THEME.textWhite}
                    strokeWidth={4}
                  />

                  <text
                    x={item.highlight ? x - 20 : placeLeft ? x - 18 : x + 18}
                    y={item.highlight ? y - 18 : y + 8}
                    textAnchor={item.highlight ? "end" : placeLeft ? "end" : "start"}
                    fill={item.highlight ? TOCHI_THEME.accentYellow : TOCHI_THEME.textWhite}
                    fontSize={item.highlight ? 36 : 24}
                    fontWeight={900}
                    fontFamily={TOCHI_THEME.fontFamily}
                  >
                    {valStr}
                  </text>

                  {/* X-axis label pill */}
                  <rect
                    x={x - 52}
                    y={baseY + 14}
                    width={104}
                    height={36}
                    rx={12}
                    fill="rgba(30, 58, 138, 0.72)"
                  />
                  <text
                    x={x}
                    y={baseY + 39}
                    textAnchor="middle"
                    fill={TOCHI_THEME.textWhite}
                    fontSize={21}
                    fontWeight={800}
                    fontFamily={TOCHI_THEME.fontFamily}
                  >
                    {item.label}
                  </text>

                  {/* Vertical turning-point flag pole + white card */}
                  {ann ? (
                    <g>
                      <line
                        x1={x + 22}
                        y1={baseY}
                        x2={x + 22}
                        y2={flagY}
                        stroke={flagColor}
                        strokeWidth={3.5}
                      />
                      <polygon
                        points={`${x + 22},${flagY} ${x + 48},${flagY + 11} ${x + 22},${flagY + 22}`}
                        fill={flagColor}
                      />
                      <rect
                        x={x + 56}
                        y={flagY - 4}
                        width={Math.max(150, ann.text.length * 22 + 34)}
                        height={44}
                        rx={10}
                        fill="#F8FAFC"
                      />
                      <text
                        x={x + 73}
                        y={flagY + 25}
                        fill="#0F172A"
                        fontSize={21}
                        fontWeight={900}
                        fontFamily={TOCHI_THEME.fontFamily}
                      >
                        {ann.text}
                      </text>
                    </g>
                  ) : null}
                </g>
              );
            })}
          </svg>
        </div>

        {chartData.footnote ? (
          <div style={{ fontSize: 16, fontWeight: 700, color: TOCHI_THEME.textMuted }}>
            {chartData.footnote}
          </div>
        ) : null}
      </div>
    );
  }

  // 4. HORIZONTAL BAR / MESH
  return (
    <div
      style={{
        position: "absolute",
        left: 72,
        right: 72,
        top: 175,
        bottom: 175,
        backgroundColor: "rgba(11, 22, 34, 0.94)",
        border: "2px solid rgba(148, 163, 184, 0.28)",
        borderRadius: 18,
        padding: "26px 40px",
        fontFamily: TOCHI_THEME.fontFamily,
        display: "flex",
        flexDirection: "column",
        justifyContent: "space-between",
        boxShadow: "0 20px 50px rgba(0, 0, 0, 0.5)",
        zIndex: 18,
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: 14 }}>
        <div>
          <div
            style={{
              width: 48,
              height: 5,
              backgroundColor: TOCHI_THEME.accentYellow,
              marginBottom: 8,
              borderRadius: 3,
            }}
          />
          <div style={{ fontSize: 28, fontWeight: 900, color: TOCHI_THEME.textWhite }}>
            {chartData.title}
          </div>
        </div>
        <div
          style={{
            backgroundColor: "rgba(30, 41, 59, 0.9)",
            border: "1px solid rgba(148, 163, 184, 0.3)",
            borderRadius: 999,
            padding: "7px 18px",
            fontSize: 17,
            color: TOCHI_THEME.textMuted,
          }}
        >
          単位: {unit || "指標"} {sourceCitation ? ` / ${sourceCitation}` : ""}
        </div>
      </div>

      {chartData.chart_type === "horizontal_bar" ? (
        <div style={{ flex: 1, display: "flex", flexDirection: "column", justifyContent: "center", gap: 16 }}>
          {chartData.items.slice(0, 8).map((item, idx) => {
            const reveal = interpolate(frame, [idx * 4, idx * 4 + 18], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            });
            const pct = Math.max(3, (item.value / axisMax) * 100 * reveal);
            return (
              <div key={`${item.label}-${idx}`} style={{ display: "flex", alignItems: "center", gap: 20 }}>
                <div
                  style={{
                    width: 240,
                    textAlign: "right",
                    fontSize: 22,
                    fontWeight: 800,
                    color: item.highlight ? TOCHI_THEME.accentYellow : TOCHI_THEME.textWhite,
                  }}
                >
                  {item.label}
                </div>
                <div
                  style={{
                    flex: 1,
                    height: 38,
                    backgroundColor: "rgba(30, 41, 59, 0.7)",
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
                      backgroundColor: item.highlight ? TOCHI_THEME.highlightRed : "#3B82F6",
                      borderRadius: 8,
                    }}
                  />
                </div>
                <div
                  style={{
                    width: 190,
                    fontSize: 22,
                    fontWeight: 900,
                    color: item.highlight ? TOCHI_THEME.accentYellow : TOCHI_THEME.textWhite,
                  }}
                >
                  {item.value.toLocaleString()} {unit}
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
              ? `rgba(239, 68, 68, ${0.4 + 0.5 * ratio})`
              : `rgba(250, 204, 21, ${0.18 + 0.55 * ratio})`;
            return (
              <div
                key={item.label}
                style={{
                  backgroundColor: cellBg,
                  border: item.highlight
                    ? `2px solid ${TOCHI_THEME.accentYellow}`
                    : "1px solid rgba(148, 163, 184, 0.3)",
                  borderRadius: 12,
                  padding: "16px 18px",
                  opacity: reveal,
                  transform: `scale(${0.92 + 0.08 * reveal})`,
                }}
              >
                <div style={{ fontSize: 18, color: TOCHI_THEME.textWhite, fontWeight: 700 }}>
                  {item.label}
                </div>
                <div
                  style={{
                    fontSize: 30,
                    fontWeight: 900,
                    color: item.highlight ? TOCHI_THEME.accentYellow : TOCHI_THEME.textWhite,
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
        <div style={{ marginTop: 10, fontSize: 16, fontWeight: 700, color: TOCHI_THEME.textMuted }}>
          {chartData.footnote}
        </div>
      ) : null}
    </div>
  );
};
