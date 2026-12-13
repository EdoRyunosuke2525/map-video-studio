import React from "react";
import { AbsoluteFill, interpolate, useCurrentFrame } from "remotion";
import { TimelineEvent } from "../types";
import { FONT_SIZES, SAFE_AREA, TOCHI_THEME } from "../theme";
import { solveTimelineCards } from "../utils/layout";

interface TimelineBandProps {
  events: TimelineEvent[];
  title?: string;
  subtitle?: string;
  footnote?: string;
  durationFrames?: number;
}

export const TimelineBand: React.FC<TimelineBandProps> = ({
  events,
  title,
  subtitle,
  footnote,
  durationFrames = 240,
}) => {
  const frame = useCurrentFrame();
  if (!events || events.length === 0) return null;

  const visibleEvents = events.slice(0, 6);
  const count = visibleEvents.length;
  const safeDur = Math.max(60, durationFrames);

  const axisProgress = interpolate(frame, [2, Math.min(48, Math.round(safeDur * 0.2))], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const playheadFrac = interpolate(frame, [Math.min(48, Math.round(safeDur * 0.2)), Math.max(60, safeDur - 10)], [0.06, 0.94], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const svgW = 1920;
  const svgH = 1080;
  const axisY = 565;
  const startX = 130;
  const endX = 1790;
  const usableW = endX - startX;
  const activeAxisEnd = startX + usableW * axisProgress;

  const highlightEvents = visibleEvents.filter((e) => e.highlight);
  const topRightTopic =
    subtitle || highlightEvents[0]?.title || visibleEvents[0]?.title || "";

  const tickPositions = visibleEvents.map((_, idx) => {
    const frac = count === 1 ? 0.5 : 0.08 + (idx / (count - 1)) * 0.84;
    return startX + usableW * frac;
  });

  const titleFontSize = count >= 5 ? 25 : 28;
  const solvedCards = solveTimelineCards({
    events: visibleEvents.map((ev, idx) => ({
      year: ev.year,
      title: ev.title,
      detail: ev.detail,
      highlight: Boolean(ev.highlight),
      tickX: tickPositions[idx],
    })),
    axisY,
    bounds: { left: SAFE_AREA.marginX, right: SAFE_AREA.width - SAFE_AREA.marginX },
    titleFontSize,
    count,
  });

  return (
    <AbsoluteFill
      style={{
        backgroundColor: TOCHI_THEME.paperBg,
        fontFamily: TOCHI_THEME.displayFontFamily,
        zIndex: 17,
      }}
    >
      {/* Top-left compact title pill with yellow bar */}
      {title ? (
        <div
          style={{
            position: "absolute",
            left: SAFE_AREA.marginX,
            top: 32,
            maxWidth: 860,
            backgroundColor: TOCHI_THEME.inkPrimary,
            borderRadius: 8,
            padding: "12px 26px 12px 20px",
            display: "flex",
            alignItems: "center",
            gap: 14,
            boxShadow: "0 6px 18px rgba(0, 0, 0, 0.16)",
          }}
        >
          <div
            style={{
              width: 7,
              height: 36,
              backgroundColor: TOCHI_THEME.accentYellow,
              borderRadius: 3,
              flexShrink: 0,
            }}
          />
          <div style={{ fontSize: 34, fontWeight: TOCHI_THEME.weightBlack, color: TOCHI_THEME.textWhite }}>
            {title}
          </div>
        </div>
      ) : null}

      {/* Top-right paper focus chip cleared from watermark */}
      {topRightTopic ? (
        <div
          style={{
            position: "absolute",
            right: 132,
            top: 36,
            maxWidth: 740,
            backgroundColor: TOCHI_THEME.paperSurface,
            border: `2px solid ${TOCHI_THEME.paperBorder}`,
            borderRadius: 8,
            padding: "10px 24px 10px 18px",
            display: "flex",
            alignItems: "center",
            gap: 12,
            boxShadow: "0 6px 18px rgba(0, 0, 0, 0.10)",
          }}
        >
          <div
            style={{
              width: 7,
              height: 32,
              backgroundColor: TOCHI_THEME.highlightRed,
              borderRadius: 3,
              flexShrink: 0,
            }}
          />
          <div style={{ fontSize: 30, fontWeight: TOCHI_THEME.weightBlack, color: TOCHI_THEME.inkPrimary }}>
            {topRightTopic}
          </div>
        </div>
      ) : null}

      {/* Horizontal arrow axis + year ticks + collision-free callout cards */}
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
          stroke={TOCHI_THEME.inkPrimary}
          strokeWidth={5.5}
          strokeLinecap="round"
        />
        {axisProgress > 0.92 ? (
          <>
            <polygon
              points={`${endX + 20},${axisY} ${endX - 10},${axisY - 13} ${endX - 10},${axisY + 13}`}
              fill={TOCHI_THEME.inkPrimary}
            />
            <circle
              cx={startX + usableW * playheadFrac}
              cy={axisY}
              r={7}
              fill={TOCHI_THEME.accentYellow}
              stroke={TOCHI_THEME.inkPrimary}
              strokeWidth={3}
            />
          </>
        ) : null}

        {visibleEvents.map((ev, idx) => {
          const card = solvedCards[idx];
          const x = tickPositions[idx];
          const cardSpan = Math.min(Math.round(safeDur * 0.45), Math.max(36, count * 18));
          const cardStep = count > 1 ? Math.round(cardSpan / count) : 0;
          const cardDelay = idx * cardStep + 10;
          const reveal = interpolate(frame, [cardDelay, cardDelay + 14], [0, 1], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
          });
          const cardCenterX = card.box.x + card.box.w / 2;
          const cardBottomY = card.box.y + card.box.h;
          const lineH = Math.round(titleFontSize * 1.25);

          return (
            <g key={`${ev.year}-${idx}`} style={{ opacity: reveal }}>
              {/* Tick down from axis */}
              <line x1={x} y1={axisY} x2={x} y2={axisY + 28} stroke={TOCHI_THEME.inkPrimary} strokeWidth={4.5} />

              {/* Highlight dot on axis */}
              <circle
                cx={x}
                cy={axisY}
                r={ev.highlight ? 12 : 7}
                fill={ev.highlight ? TOCHI_THEME.highlightRed : TOCHI_THEME.inkPrimary}
                stroke={TOCHI_THEME.inkPrimary}
                strokeWidth={3.5}
              />

              {/* Bold dark year below axis */}
              <text
                x={x}
                y={axisY + 88}
                textAnchor="middle"
                fill={ev.highlight ? TOCHI_THEME.highlightRed : TOCHI_THEME.inkPrimary}
                fontSize={count >= 5 ? 44 : 52}
                fontWeight={TOCHI_THEME.weightBlack}
                fontFamily={TOCHI_THEME.displayFontFamily}
              >
                {ev.year}
              </text>

              {/* Connector line from exact axis tick to resolved card center */}
              <line
                x1={x}
                y1={axisY - 10}
                x2={cardCenterX}
                y2={cardBottomY}
                stroke={ev.highlight ? TOCHI_THEME.highlightRed : TOCHI_THEME.inkMuted}
                strokeWidth={3}
                strokeDasharray={ev.highlight ? undefined : "6 4"}
              />

              {/* Event card */}
              <rect
                x={card.box.x}
                y={card.box.y}
                width={card.box.w}
                height={card.box.h}
                rx={10}
                fill={TOCHI_THEME.paperSurface}
                stroke={ev.highlight ? TOCHI_THEME.highlightRed : TOCHI_THEME.paperBorder}
                strokeWidth={ev.highlight ? 3.5 : 2}
              />
              <text
                x={cardCenterX}
                y={card.box.y + 28}
                textAnchor="middle"
                fill={ev.highlight ? TOCHI_THEME.highlightRed : TOCHI_THEME.inkSecondary}
                fontSize={20}
                fontWeight={TOCHI_THEME.weightBold}
                fontFamily={TOCHI_THEME.displayFontFamily}
              >
                {ev.year}
              </text>
              {card.titleLines.map((ln, lIdx) => (
                <text
                  key={lIdx}
                  x={cardCenterX}
                  y={card.box.y + 36 + titleFontSize + lIdx * lineH}
                  textAnchor="middle"
                  fill={TOCHI_THEME.inkPrimary}
                  fontSize={titleFontSize}
                  fontWeight={TOCHI_THEME.weightBlack}
                  fontFamily={TOCHI_THEME.displayFontFamily}
                >
                  {ln}
                </text>
              ))}
              {card.detailText ? (
                <text
                  x={cardCenterX}
                  y={card.box.y + card.box.h - 14}
                  textAnchor="middle"
                  fill={TOCHI_THEME.inkSecondary}
                  fontSize={20}
                  fontWeight={TOCHI_THEME.weightMedium}
                  fontFamily={TOCHI_THEME.fontFamily}
                >
                  {card.detailText}
                </text>
              ) : null}
            </g>
          );
        })}
      </svg>

      {/* Optional concise note cleanly above subtitle/source safe area */}
      {footnote ? (
        <div
          style={{
            position: "absolute",
            left: SAFE_AREA.marginX,
            bottom: SAFE_AREA.bottomReserved,
            fontSize: FONT_SIZES.minCaption,
            fontWeight: TOCHI_THEME.weightMedium,
            color: TOCHI_THEME.inkSecondary,
            fontFamily: TOCHI_THEME.fontFamily,
          }}
        >
          {footnote}
        </div>
      ) : null}
    </AbsoluteFill>
  );
};
