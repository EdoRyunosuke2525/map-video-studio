import React from "react";
import { interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { ChartData } from "../types";
import { TOCHI_THEME } from "../theme";

interface MeshAndChartProps {
  chartData: ChartData;
  sourceCitation: string;
}

export const MeshAndChart: React.FC<MeshAndChartProps> = ({ chartData, sourceCitation }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  if (!chartData || chartData.chart_type === "none" || chartData.items.length === 0) {
    return null;
  }

  const entrance = spring({ frame, fps, config: { damping: 18, stiffness: 100 } });
  const maxValue = Math.max(...chartData.items.map((item) => item.value), 1);

  return (
    <div
      style={{
        position: "absolute",
        left: 72,
        right: 72,
        top: 230,
        bottom: 195,
        backgroundColor: "rgba(11, 22, 34, 0.94)",
        border: "2px solid rgba(148, 163, 184, 0.28)",
        borderRadius: 18,
        padding: "28px 40px",
        fontFamily: TOCHI_THEME.fontFamily,
        display: "flex",
        flexDirection: "column",
        boxShadow: "0 20px 50px rgba(0, 0, 0, 0.5)",
      }}
    >
      {/* Header row */}
      <div
        style={{
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          marginBottom: 20,
        }}
      >
        <div>
          <div
            style={{
              width: 48,
              height: 5,
              backgroundColor: TOCHI_THEME.accentYellow,
              marginBottom: 10,
              borderRadius: 3,
            }}
          />
          <div style={{ fontSize: 30, fontWeight: 800, color: TOCHI_THEME.textWhite }}>
            {chartData.title}
          </div>
        </div>
        <div
          style={{
            backgroundColor: "rgba(30, 41, 59, 0.9)",
            border: "1px solid rgba(148, 163, 184, 0.3)",
            borderRadius: 999,
            padding: "8px 18px",
            fontSize: 18,
            color: TOCHI_THEME.textMuted,
          }}
        >
          単位: {chartData.unit || "指標"} {sourceCitation ? ` / ${sourceCitation}` : ""}
        </div>
      </div>

      {/* Mesh Heatmap Grid */}
      {chartData.chart_type === "mesh" ? (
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
            const ratio = item.value / maxValue;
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
                  padding: "18px 20px",
                  opacity: reveal,
                  transform: `scale(${0.92 + 0.08 * reveal})`,
                }}
              >
                <div style={{ fontSize: 19, color: TOCHI_THEME.textWhite, fontWeight: 700 }}>
                  {item.label}
                </div>
                <div
                  style={{
                    fontSize: 32,
                    fontWeight: 900,
                    color: item.highlight ? TOCHI_THEME.accentYellow : TOCHI_THEME.textWhite,
                    marginTop: 6,
                  }}
                >
                  {item.value.toLocaleString()} {chartData.unit}
                </div>
              </div>
            );
          })}
        </div>
      ) : null}

      {/* Bar Chart */}
      {chartData.chart_type === "bar" ? (
        <div
          style={{
            flex: 1,
            display: "flex",
            alignItems: "flex-end",
            justifyContent: "space-around",
            gap: 24,
            paddingTop: 32,
            borderBottom: "2px solid rgba(248, 250, 252, 0.4)",
            paddingBottom: 12,
          }}
        >
          {chartData.items.map((item, idx) => {
            const barPct = (item.value / maxValue) * 100 * entrance;
            const delayScale = interpolate(frame, [idx * 3, idx * 3 + 18], [0, 1], {
              extrapolateLeft: "clamp",
              extrapolateRight: "clamp",
            });
            const hPct = Math.max(4, barPct * delayScale);
            return (
              <div
                key={item.label}
                style={{
                  flex: 1,
                  height: "100%",
                  display: "flex",
                  flexDirection: "column",
                  justifyContent: "flex-end",
                  alignItems: "center",
                }}
              >
                <div
                  style={{
                    fontSize: 22,
                    fontWeight: 800,
                    color: item.highlight ? TOCHI_THEME.accentYellow : TOCHI_THEME.textWhite,
                    marginBottom: 8,
                  }}
                >
                  {item.value.toLocaleString()}
                </div>
                <div
                  style={{
                    width: "62%",
                    maxWidth: 110,
                    height: `${hPct * 0.72}%`,
                    background: item.highlight
                      ? `linear-gradient(180deg, ${TOCHI_THEME.accentYellow}, ${TOCHI_THEME.highlightTerracotta})`
                      : "linear-gradient(180deg, #38BDF8, #1D4ED8)",
                    borderRadius: "8px 8px 0 0",
                    border: item.highlight ? `2px solid ${TOCHI_THEME.textWhite}` : "none",
                  }}
                />
                <div
                  style={{
                    marginTop: 12,
                    fontSize: 20,
                    fontWeight: 700,
                    color: TOCHI_THEME.textMuted,
                    textAlign: "center",
                  }}
                >
                  {item.label}
                </div>
              </div>
            );
          })}
        </div>
      ) : null}

      {/* Line Chart */}
      {chartData.chart_type === "line" ? (
        <div style={{ flex: 1, position: "relative" }}>
          <svg width="100%" height="100%" viewBox="0 0 1640 460">
            {[90, 180, 270, 360].map((y) => (
              <line
                key={y}
                x1={80}
                y1={y}
                x2={1560}
                y2={y}
                stroke="rgba(148, 163, 184, 0.2)"
                strokeWidth={1.5}
              />
            ))}
            {(() => {
              const count = chartData.items.length;
              const pts = chartData.items.map((item, i) => {
                const x = count === 1 ? 820 : 120 + (i / (count - 1)) * 1400;
                const y = 380 - (item.value / maxValue) * 290;
                return { x, y, item };
              });
              const d = pts.map((p, i) => `${i === 0 ? "M" : "L"} ${p.x} ${p.y}`).join(" ");
              const drawProgress = interpolate(frame, [0, 35], [0, 1], { extrapolateRight: "clamp" });
              return (
                <g>
                  <path
                    d={d}
                    fill="none"
                    stroke={TOCHI_THEME.accentYellow}
                    strokeWidth={6}
                    strokeLinecap="round"
                    strokeLinejoin="round"
                    pathLength={1}
                    strokeDasharray={1}
                    strokeDashoffset={1 - drawProgress}
                  />
                  {pts.map(({ x, y, item }) => (
                    <g key={item.label}>
                      <circle
                        cx={x}
                        cy={y}
                        r={item.highlight ? 11 : 8}
                        fill={item.highlight ? TOCHI_THEME.highlightRed : TOCHI_THEME.accentYellow}
                        stroke={TOCHI_THEME.textWhite}
                        strokeWidth={3}
                      />
                      <text
                        x={x}
                        y={y - 20}
                        textAnchor="middle"
                        fill={item.highlight ? TOCHI_THEME.accentYellow : TOCHI_THEME.textWhite}
                        fontSize={21}
                        fontWeight={800}
                        fontFamily={TOCHI_THEME.fontFamily}
                      >
                        {item.value.toLocaleString()}
                      </text>
                      <text
                        x={x}
                        y={430}
                        textAnchor="middle"
                        fill={TOCHI_THEME.textMuted}
                        fontSize={20}
                        fontWeight={700}
                        fontFamily={TOCHI_THEME.fontFamily}
                      >
                        {item.label}
                      </text>
                    </g>
                  ))}
                </g>
              );
            })()}
          </svg>
        </div>
      ) : null}
    </div>
  );
};
