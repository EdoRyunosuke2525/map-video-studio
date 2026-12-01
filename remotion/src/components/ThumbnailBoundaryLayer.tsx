import React from "react";
import { TOCHI_THEME } from "../theme";
import { BoundaryLineStyle, ThumbnailBoundaryLabel, ThumbnailBoundaryLine, ThumbnailBoundaryOverlay } from "../types";

/**
 * Administrative boundary layers for thumbnails (layer order: map → lines → red fill/arrows →
 * labels → headline). Lines use a wide white casing under a dark (or red) dashed core so they
 * stay visible on every colour of the GSI relief map; labels are opaque pills so the name is
 * readable at phone size without competing with the headline.
 */

const pointsToPath = (pts: [number, number][]): string =>
  pts.map((p, i) => `${i === 0 ? "M" : "L"}${p[0].toFixed(1)},${p[1].toFixed(1)}`).join(" ");

const STYLE_TOKENS: Record<BoundaryLineStyle, { core: string; dash: string | undefined }> = {
  white_casing_dark_dash: { core: "#14213D", dash: "26 14" },
  white_casing_dark_solid: { core: "#14213D", dash: undefined },
  white_casing_red_dash: { core: "#E0162B", dash: "26 14" },
};

const lineWidths = (line: ThumbnailBoundaryLine) => {
  if (line.level === "municipality") return { casing: 7, core: 3, opacity: 0.85, dashScale: 0.55 };
  return line.emphasized
    ? { casing: 15, core: 6.5, opacity: 1, dashScale: 1 }
    : { casing: 8, core: 3.2, opacity: 0.62, dashScale: 0.7 };
};

export const BoundaryLinesLayer: React.FC<{ overlay?: ThumbnailBoundaryOverlay; width: number; height: number }> = ({
  overlay,
  width,
  height,
}) => {
  if (!overlay || overlay.lines.length === 0) return null;
  const tokens = STYLE_TOKENS[overlay.line_style] ?? STYLE_TOKENS.white_casing_dark_dash;
  // municipality lines first so prefecture lines always sit on top
  const ordered = [...overlay.lines].sort(
    (a, b) => (a.level === b.level ? Number(a.emphasized) - Number(b.emphasized) : a.level === "municipality" ? -1 : 1),
  );
  return (
    <svg
      width={width}
      height={height}
      viewBox="0 0 1920 1080"
      style={{ position: "absolute", inset: 0, pointerEvents: "none" }}
    >
      <defs>
        <filter id="boundaryShadow" x="-5%" y="-5%" width="110%" height="110%">
          <feDropShadow dx="0" dy="2" stdDeviation="3" floodColor="#000" floodOpacity="0.35" />
        </filter>
      </defs>
      <g filter="url(#boundaryShadow)">
        {ordered.map((line, idx) => {
          const w = lineWidths(line);
          return (
            <path
              key={`casing-${idx}`}
              d={pointsToPath(line.points)}
              fill="none"
              stroke="#FFFFFF"
              strokeOpacity={0.95 * w.opacity}
              strokeWidth={w.casing}
              strokeLinejoin="round"
              strokeLinecap="round"
            />
          );
        })}
      </g>
      {ordered.map((line, idx) => {
        const w = lineWidths(line);
        const dash = tokens.dash
          ? tokens.dash
              .split(" ")
              .map((v) => (Number(v) * w.dashScale).toFixed(1))
              .join(" ")
          : undefined;
        return (
          <path
            key={`core-${idx}`}
            d={pointsToPath(line.points)}
            fill="none"
            stroke={tokens.core}
            strokeOpacity={w.opacity}
            strokeWidth={w.core}
            strokeDasharray={dash}
            strokeLinejoin="round"
            strokeLinecap="butt"
          />
        );
      })}
    </svg>
  );
};

const RegionLabelPill: React.FC<{ label: ThumbnailBoundaryLabel }> = ({ label }) => {
  const isPref = label.level === "prefecture";
  const fontSize = isPref ? 46 : 36;
  const text = label.label || label.name;
  const padX = isPref ? 22 : 16;
  const width = text.length * fontSize * 1.02 + padX * 2;
  const height = fontSize + (isPref ? 22 : 16);
  const x = label.x - width / 2;
  const y = label.y - height / 2;
  return (
    <g>
      <rect
        x={x + 3}
        y={y + 5}
        width={width}
        height={height}
        rx={height / 2}
        fill="rgba(0,0,0,0.35)"
      />
      <rect
        x={x}
        y={y}
        width={width}
        height={height}
        rx={height / 2}
        fill={label.emphasized ? "rgba(20, 33, 61, 0.92)" : "rgba(20, 33, 61, 0.78)"}
        stroke="#FFFFFF"
        strokeWidth={isPref ? 4 : 3}
      />
      <text
        x={label.x}
        y={label.y + fontSize * 0.36}
        textAnchor="middle"
        fontFamily={TOCHI_THEME.thumbnailFontFamily}
        fontWeight={900}
        fontSize={fontSize}
        fill={label.emphasized ? "#FFE14D" : "#FFFFFF"}
        letterSpacing={1}
      >
        {text}
      </text>
    </g>
  );
};

export const BoundaryLabelsLayer: React.FC<{ overlay?: ThumbnailBoundaryOverlay; width: number; height: number }> = ({
  overlay,
  width,
  height,
}) => {
  if (!overlay || overlay.labels.length === 0) return null;
  return (
    <svg
      width={width}
      height={height}
      viewBox="0 0 1920 1080"
      style={{ position: "absolute", inset: 0, pointerEvents: "none", zIndex: 8 }}
    >
      {overlay.labels.map((label) => (
        <RegionLabelPill key={`${label.level}-${label.name}`} label={label} />
      ))}
    </svg>
  );
};
