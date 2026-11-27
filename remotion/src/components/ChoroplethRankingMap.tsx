import React from "react";
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { MapData, ProjectedPrefecture, ProjectedSceneGeo } from "../types";
import { MAP_THEME, TOCHI_THEME } from "../theme";
import { polygonToSvgPath } from "../utils/geoPath";
import { estimateTextWidth } from "../utils/layout";

interface ChoroplethRankingMapProps {
  mapData: MapData;
  sceneGeo?: ProjectedSceneGeo;
  headline?: string;
  assetBase?: string;
  durationFrames: number;
}

interface PlacedCallout {
  pref: ProjectedPrefecture;
  x: number;
  y: number;
  w: number;
  h: number;
  side: "left" | "right";
  heading: string;
  subtext: string;
}

function getChoroplethColor(value: number | null, minVal: number, maxVal: number): string {
  if (value === null || Number.isNaN(value)) {
    return MAP_THEME.choroplethMissing;
  }
  const span = Math.max(1e-6, maxVal - minVal);
  const t = Math.max(0, Math.min(1, (value - minVal) / span));
  const ramp = MAP_THEME.choroplethRamp;
  const idx = Math.min(ramp.length - 1, Math.floor(t * ramp.length));
  return ramp[idx];
}

function layoutChoroplethCallouts(highlighted: ProjectedPrefecture[]): PlacedCallout[] {
  const leftList: ProjectedPrefecture[] = [];
  const rightList: ProjectedPrefecture[] = [];

  for (const pref of highlighted) {
    if (pref.side === "left") {
      leftList.push(pref);
    } else if (pref.side === "right") {
      rightList.push(pref);
    } else if (pref.centroid_x < 940 && !pref.is_okinawa) {
      // Keep bottom-left Okinawa inset clear: only put western Kyushu/Chugoku on left if above inset
      if (pref.centroid_y < 630 || leftList.length < 2) {
        leftList.push(pref);
      } else {
        rightList.push(pref);
      }
    } else {
      rightList.push(pref);
    }
  }

  // Sort top-to-bottom by centroid Y so leader lines never cross
  leftList.sort((a, b) => a.centroid_y - b.centroid_y);
  rightList.sort((a, b) => a.centroid_y - b.centroid_y);

  const placed: PlacedCallout[] = [];
  const layoutColumn = (items: ProjectedPrefecture[], side: "left" | "right") => {
    if (items.length === 0) return;
    const minY = side === "left" ? 210 : 190;
    const maxBottomY = side === "left" ? 600 : 840; // Reserve bottom-left for Okinawa inset
    const gap = 20;

    const prepared = items.map((pref) => {
      const heading = pref.rank ? `${pref.rank}位 ${pref.short_name}` : pref.short_name;
      const subtext = pref.note || (pref.value !== null ? `${pref.value.toLocaleString()}` : "");
      const hW = estimateTextWidth(heading, 29);
      const sW = subtext ? estimateTextWidth(subtext, 23) : 0;
      const w = Math.min(540, Math.max(250, Math.max(hW, sW) + 64));
      const h = subtext ? 96 : 64;
      return { pref, heading, subtext, w, h };
    });

    let cursorY = minY;
    const tempBoxes = prepared.map((item) => {
      const idealY = Math.max(cursorY, Math.min(maxBottomY - item.h, item.pref.centroid_y - item.h / 2));
      cursorY = idealY + item.h + gap;
      return { ...item, y: idealY };
    });

    // Pull upward if overflowing bottom limit
    if (tempBoxes.length > 0) {
      const last = tempBoxes[tempBoxes.length - 1];
      if (last.y + last.h > maxBottomY) {
        last.y = maxBottomY - last.h;
        for (let i = tempBoxes.length - 2; i >= 0; i--) {
          const next = tempBoxes[i + 1];
          const curr = tempBoxes[i];
          if (curr.y + curr.h + gap > next.y) {
            curr.y = Math.max(minY, next.y - curr.h - gap);
          }
        }
      }
    }

    for (const box of tempBoxes) {
      const x = side === "left" ? 106 : 1240;
      placed.push({
        pref: box.pref,
        x,
        y: box.y,
        w: box.w,
        h: box.h,
        side,
        heading: box.heading,
        subtext: box.subtext,
      });
    }
  };

  layoutColumn(leftList, "left");
  layoutColumn(rightList, "right");
  return placed;
}

export const ChoroplethRankingMap: React.FC<ChoroplethRankingMapProps> = ({
  sceneGeo,
  headline = "",
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();

  const choro = sceneGeo?.choropleth;
  const prefs = choro?.prefectures ?? [];
  const minVal = choro?.min_value ?? 0;
  const maxVal = choro?.max_value ?? 100;
  const eyebrow = sceneGeo?.eyebrow || "PREFECTURE RANKING";

  const highlighted = prefs.filter((p) => p.highlight);
  const callouts = layoutChoroplethCallouts(highlighted);
  const okinawa = prefs.find((p) => p.is_okinawa);
  const inset = okinawa?.inset_box ?? { x: 106, y: 664, w: 276, h: 152 };

  return (
    <AbsoluteFill
      style={{
        background: `linear-gradient(180deg, ${MAP_THEME.choroplethBgTop} 0%, ${MAP_THEME.choroplethBgBottom} 100%)`,
        overflow: "hidden",
      }}
    >
      <svg width={1920} height={1080} viewBox="0 0 1920 1080" style={{ position: "absolute", inset: 0 }}>
        {/* Architectural grid lines */}
        {Array.from({ length: 18 }, (_, i) => (i + 1) * 60).map((y) => (
          <line
            key={`cg-h-${y}`}
            x1={0}
            y1={y}
            x2={1920}
            y2={y}
            stroke={MAP_THEME.choroplethGrid}
            strokeWidth={1}
          />
        ))}
        {Array.from({ length: 31 }, (_, i) => (i + 1) * 60).map((x) => (
          <line
            key={`cg-v-${x}`}
            x1={x}
            y1={0}
            x2={x}
            y2={1080}
            stroke={MAP_THEME.choroplethGrid}
            strokeWidth={1}
          />
        ))}

        {/* 46 Mainland Prefectures */}
        {prefs
          .filter((p) => !p.is_okinawa)
          .map((pref) => {
            const fill = getChoroplethColor(pref.value, minVal, maxVal);
            return (
              <g key={pref.code}>
                {pref.polygons.map((ring, idx) => {
                  const d = polygonToSvgPath(ring);
                  if (!d) return null;
                  return (
                    <path
                      key={idx}
                      d={d}
                      fill={fill}
                      stroke={MAP_THEME.choroplethBorder}
                      strokeWidth={1.15}
                      strokeLinejoin="round"
                    />
                  );
                })}
              </g>
            );
          })}

        {/* Bottom-left Okinawa inset frame */}
        <g>
          <text
            x={inset.x}
            y={inset.y - 12}
            fill="#FFFFFF"
            fontSize={26}
            fontWeight={TOCHI_THEME.weightBlack}
            fontFamily={TOCHI_THEME.displayFontFamily}
            stroke="rgba(16, 28, 46, 0.72)"
            strokeWidth={4}
            paintOrder="stroke fill"
          >
            沖縄
          </text>
          <rect
            x={inset.x}
            y={inset.y}
            width={inset.w}
            height={inset.h}
            fill="rgba(116, 166, 212, 0.42)"
            stroke="#FFFFFF"
            strokeWidth={2}
          />
          {okinawa?.polygons.map((ring, idx) => {
            const d = polygonToSvgPath(ring);
            if (!d) return null;
            return (
              <path
                key={`ok-${idx}`}
                d={d}
                fill={getChoroplethColor(okinawa.value, minVal, maxVal)}
                stroke={MAP_THEME.choroplethBorder}
                strokeWidth={1.15}
                strokeLinejoin="round"
              />
            );
          })}
        </g>

        {/* Leader lines & double-ring markers */}
        {callouts.map((c, idx) => {
          const reveal = spring({
            frame: Math.max(0, frame - idx * 4),
            fps,
            config: { damping: 18, stiffness: 120 },
          });
          const cardEdgeX = c.side === "left" ? c.x + c.w : c.x;
          const cardCenterY = c.y + c.h / 2;
          return (
            <g key={`ch-ld-${c.pref.code}`} style={{ opacity: reveal }}>
              <line
                x1={c.pref.centroid_x}
                y1={c.pref.centroid_y}
                x2={cardEdgeX}
                y2={cardCenterY}
                stroke={MAP_THEME.leaderLineCasing}
                strokeWidth={5}
                strokeLinecap="round"
              />
              <line
                x1={c.pref.centroid_x}
                y1={c.pref.centroid_y}
                x2={cardEdgeX}
                y2={cardCenterY}
                stroke={MAP_THEME.leaderLineStroke}
                strokeWidth={2.4}
                strokeLinecap="round"
              />
              {/* Double-ring marker on prefecture */}
              <circle
                cx={c.pref.centroid_x}
                cy={c.pref.centroid_y}
                r={10.5}
                fill="#FFFFFF"
                stroke={MAP_THEME.markerPinOuter}
                strokeWidth={3.5}
              />
              <circle
                cx={c.pref.centroid_x}
                cy={c.pref.centroid_y}
                r={5}
                fill={MAP_THEME.markerPinAccent}
              />
            </g>
          );
        })}
      </svg>

      {/* Top-left dark navy title card */}
      <div
        style={{
          position: "absolute",
          left: 48,
          top: 32,
          backgroundColor: MAP_THEME.cardTitleBg,
          border: `1px solid ${MAP_THEME.cardBorder}`,
          borderRadius: MAP_THEME.cardRadius,
          padding: "12px 26px",
          boxShadow: MAP_THEME.cardShadow,
          zIndex: 22,
        }}
      >
        <div
          style={{
            fontFamily: TOCHI_THEME.fontFamily,
            fontSize: 20,
            fontWeight: TOCHI_THEME.weightBold,
            color: MAP_THEME.eyebrowGold,
            letterSpacing: "0.12em",
            marginBottom: 2,
          }}
        >
          {eyebrow}
        </div>
        <div
          style={{
            fontFamily: TOCHI_THEME.displayFontFamily,
            fontSize: 34,
            fontWeight: TOCHI_THEME.weightBlack,
            color: "#FFFFFF",
            lineHeight: 1.24,
          }}
        >
          {headline || "都道府県別ランキング"}
        </div>
      </div>

      {/* Aligned dark navy callout cards with left orange accent bar */}
      {callouts.map((c, idx) => {
        const reveal = spring({
          frame: Math.max(0, frame - idx * 4),
          fps,
          config: { damping: 18, stiffness: 120 },
        });
        return (
          <div
            key={`ch-card-${c.pref.code}`}
            style={{
              position: "absolute",
              left: c.x,
              top: c.y,
              width: c.w,
              minHeight: c.h,
              backgroundColor: MAP_THEME.cardDarkBg,
              border: `1px solid ${MAP_THEME.cardBorder}`,
              borderLeft: `7px solid ${MAP_THEME.accentOrange}`,
              borderRadius: MAP_THEME.cardRadius,
              padding: "12px 22px",
              boxShadow: MAP_THEME.cardShadow,
              display: "flex",
              flexDirection: "column",
              justifyContent: "center",
              opacity: reveal,
              transform: `translateX(${interpolate(
                reveal,
                [0, 1],
                [c.side === "left" ? -16 : 16, 0]
              )}px)`,
              zIndex: 21,
            }}
          >
            <div
              style={{
                fontFamily: TOCHI_THEME.displayFontFamily,
                fontSize: 29,
                fontWeight: TOCHI_THEME.weightBlack,
                color: "#FFFFFF",
                lineHeight: 1.24,
              }}
            >
              {c.heading}
            </div>
            {c.subtext ? (
              <div
                style={{
                  fontFamily: TOCHI_THEME.displayFontFamily,
                  fontSize: 23,
                  fontWeight: TOCHI_THEME.weightBold,
                  color: MAP_THEME.accentGoldText,
                  lineHeight: 1.28,
                  marginTop: 4,
                }}
              >
                {c.subtext}
              </div>
            ) : null}
          </div>
        );
      })}
    </AbsoluteFill>
  );
};
