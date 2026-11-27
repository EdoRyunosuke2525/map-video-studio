import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { TimelineEvent } from "../types";
import { TOCHI_THEME } from "../theme";

interface TimelineBandProps {
  events: TimelineEvent[];
  title?: string;
  subtitle?: string;
  footnote?: string;
}

export const TimelineBand: React.FC<TimelineBandProps> = ({
  events,
  title,
  subtitle,
  footnote,
}) => {
  const frame = useCurrentFrame();
  if (!events || events.length === 0) return null;

  const visibleEvents = events.slice(0, 6);
  const count = visibleEvents.length;

  const axisProgress = interpolate(frame, [2, 32], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const svgW = 1920;
  const svgH = 1080;
  const axisY = 545;
  const startX = 140;
  const endX = 1780;
  const usableW = endX - startX;
  const activeAxisEnd = startX + usableW * axisProgress;

  const highlightEvents = visibleEvents.filter((e) => e.highlight);
  const topRightTopic =
    subtitle || highlightEvents[0]?.title || visibleEvents[0]?.title || "";

  return (
    <AbsoluteFill
      style={{
        background:
          "radial-gradient(circle at 50% 45%, #F8F8F4 0%, #EAE9E2 70%, #D9D8CF 100%)",
        fontFamily: TOCHI_THEME.fontFamily,
        zIndex: 17,
      }}
    >
      {/* Top-left compact title pill with yellow bar (Ref Image 1) */}
      {title ? (
        <div
          style={{
            position: "absolute",
            left: 52,
            top: 42,
            backgroundColor: "#262C33",
            borderRadius: 6,
            padding: "10px 24px 10px 20px",
            display: "flex",
            alignItems: "center",
            gap: 14,
            boxShadow: "0 8px 22px rgba(0, 0, 0, 0.22)",
          }}
        >
          <div
            style={{
              width: 6,
              height: 30,
              backgroundColor: TOCHI_THEME.accentYellow,
              borderRadius: 3,
            }}
          />
          <div style={{ fontSize: 28, fontWeight: 900, color: "#F8FAFC" }}>{title}</div>
        </div>
      ) : null}

      {/* Top-right white focus chip with yellow bar (Ref Image 1) */}
      {topRightTopic ? (
        <div
          style={{
            position: "absolute",
            right: 52,
            top: 108,
            backgroundColor: "#FFFFFF",
            border: "1px solid #CBD5E1",
            borderRadius: 8,
            padding: "10px 26px 10px 20px",
            display: "flex",
            alignItems: "center",
            gap: 12,
            boxShadow: "0 10px 24px rgba(0, 0, 0, 0.14)",
          }}
        >
          <div
            style={{
              width: 6,
              height: 30,
              backgroundColor: TOCHI_THEME.accentYellow,
              borderRadius: 3,
            }}
          />
          <div style={{ fontSize: 28, fontWeight: 900, color: "#1E293B" }}>
            {topRightTopic}
          </div>
        </div>
      ) : null}

      {/* Horizontal arrow axis + year ticks + callout cards */}
      <svg
        width={svgW}
        height={svgH}
        viewBox={`0 0 ${svgW} ${svgH}`}
        style={{ position: "absolute", inset: 0 }}
      >
        <line
          x1={startX}
          y1={axisY}
          x2={activeAxisEnd}
          y2={axisY}
          stroke="#1E293B"
          strokeWidth={5}
          strokeLinecap="round"
        />
        {axisProgress > 0.92 ? (
          <polygon
            points={`${endX + 18},${axisY} ${endX - 10},${axisY - 12} ${endX - 10},${axisY + 12}`}
            fill="#1E293B"
          />
        ) : null}

        {visibleEvents.map((ev, idx) => {
          const frac = count === 1 ? 0.5 : 0.08 + (idx / (count - 1)) * 0.84;
          const x = startX + usableW * frac;
          const cardDelay = idx * 6 + 8;
          const reveal = interpolate(frame, [cardDelay, cardDelay + 12], [0, 1], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
          });

          // Alternate two vertical tiers above axis so adjacent labels never collide
          const showCard = ev.highlight || count <= 4 || Boolean(ev.title);
          const tierOffset = idx % 2 === 0 ? 115 : 225;
          const cardY = axisY - tierOffset;
          const cardWidth = Math.min(280, Math.max(170, ev.title.length * 26 + 52));
          const cardH = ev.detail && count <= 4 ? 104 : 82;

          return (
            <g key={`${ev.year}-${idx}`} style={{ opacity: reveal }}>
              {/* Tick down from axis */}
              <line
                x1={x}
                y1={axisY}
                x2={x}
                y2={axisY + 24}
                stroke="#1E293B"
                strokeWidth={4}
              />

              {/* Highlight dot on axis */}
              <circle
                cx={x}
                cy={axisY}
                r={ev.highlight ? 10 : 6}
                fill={ev.highlight ? TOCHI_THEME.accentYellow : "#1E293B"}
                stroke="#1E293B"
                strokeWidth={3}
              />

              {/* Bold dark year below axis */}
              <text
                x={x}
                y={axisY + 78}
                textAnchor="middle"
                fill="#111827"
                fontSize={count >= 5 ? 36 : 44}
                fontWeight={900}
                fontFamily={TOCHI_THEME.fontFamily}
              >
                {ev.year}
              </text>

              {/* Event card above axis */}
              {showCard ? (
                <g>
                  <line
                    x1={x}
                    y1={axisY - 8}
                    x2={x}
                    y2={cardY + cardH / 2}
                    stroke={ev.highlight ? "#B45309" : "#64748B"}
                    strokeWidth={2.5}
                    strokeDasharray={ev.highlight ? undefined : "5 4"}
                  />
                  <rect
                    x={x - cardWidth / 2}
                    y={cardY - cardH / 2}
                    width={cardWidth}
                    height={cardH}
                    rx={12}
                    fill={ev.highlight ? "#FFFFFF" : "rgba(255, 255, 255, 0.92)"}
                    stroke={ev.highlight ? "#111827" : "#64748B"}
                    strokeWidth={ev.highlight ? 3.5 : 2}
                  />
                  <text
                    x={x}
                    y={cardY - (ev.detail && count <= 4 ? 20 : 12)}
                    textAnchor="middle"
                    fill="#475569"
                    fontSize={16}
                    fontWeight={800}
                    fontFamily={TOCHI_THEME.fontFamily}
                  >
                    {ev.year}
                  </text>
                  <text
                    x={x}
                    y={cardY + (ev.detail && count <= 4 ? 10 : 20)}
                    textAnchor="middle"
                    fill="#111827"
                    fontSize={26}
                    fontWeight={900}
                    fontFamily={TOCHI_THEME.fontFamily}
                  >
                    {ev.title}
                  </text>
                  {ev.detail && count <= 4 ? (
                    <text
                      x={x}
                      y={cardY + 38}
                      textAnchor="middle"
                      fill="#475569"
                      fontSize={15}
                      fontWeight={700}
                      fontFamily={TOCHI_THEME.fontFamily}
                    >
                      {ev.detail.slice(0, 18)}
                    </text>
                  ) : null}
                </g>
              ) : null}
            </g>
          );
        })}
      </svg>

      {/* Optional concise note at bottom-left above source pill */}
      {footnote ? (
        <div
          style={{
            position: "absolute",
            left: 52,
            bottom: 112,
            fontSize: 16,
            fontWeight: 700,
            color: "#475569",
          }}
        >
          {footnote}
        </div>
      ) : null}
    </AbsoluteFill>
  );
};
