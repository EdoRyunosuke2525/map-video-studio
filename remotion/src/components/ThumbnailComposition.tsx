import React from "react";
import { AbsoluteFill, Img, staticFile } from "remotion";
import { useEnsureFontsLoaded } from "../fonts";
import { MAP_THEME, TOCHI_THEME } from "../theme";
import { ThumbnailProps } from "../types";
import { curvedArrowPath, pointsToSmoothSvgPath, polygonToSvgPath } from "../utils/geoPath";

function renderEmphasisLine(
  text: string,
  emphasisWord: string,
  baseColor: string,
  emphasisColor: string
): React.ReactNode {
  const target = (emphasisWord || "").trim();
  if (!target || !text.includes(target)) {
    return text;
  }
  const idx = text.indexOf(target);
  const before = text.slice(0, idx);
  const after = text.slice(idx + target.length);
  return (
    <>
      {before ? <span>{before}</span> : null}
      <span style={{ color: emphasisColor }}>{target}</span>
      {after ? <span>{after}</span> : null}
    </>
  );
}

export const ThumbnailComposition: React.FC<ThumbnailProps> = ({
  spec,
  scene,
  sceneGeo,
  backdropFallback,
  targetPlace,
  assetBase,
}) => {
  useEnsureFontsLoaded();

  const backdropFile =
    sceneGeo?.backdrop_path || sceneGeo?.earth_texture_path || backdropFallback;
  const routes = sceneGeo?.routes ?? [];
  const regions = sceneGeo?.regions ?? [];
  const markers = sceneGeo?.markers ?? [];
  const primaryMarker = markers[0];

  const isCyanScheme = spec.color_scheme === "cyan_yellow";
  const isGoldScheme = spec.color_scheme === "gold_white";
  const bottomMainColor = isCyanScheme ? "#FACC15" : isGoldScheme ? "#FFFFFF" : "#FFE119";
  const emphasisColor = isCyanScheme ? "#38BDF8" : isGoldScheme ? "#FDE047" : "#FF473A";

  const topChars = (spec.top_hook || "").length;
  const bottomChars = (spec.bottom_impact || "").length;
  const topFontSize = topChars > 11 ? 54 : 64;
  const bottomFontSize = bottomChars > 10 ? 84 : bottomChars > 8 ? 96 : 108;

  const focusX = primaryMarker ? Math.max(760, Math.min(1680, primaryMarker.x)) : 1320;
  const focusY = primaryMarker ? Math.max(260, Math.min(820, primaryMarker.y)) : 560;
  const calloutText = spec.map_callout || primaryMarker?.name || targetPlace;

  return (
    <AbsoluteFill
      style={{
        width: 1280,
        height: 720,
        background: `radial-gradient(circle at 68% 52%, #17365D 0%, #0A1628 75%)`,
        overflow: "hidden",
      }}
    >
      {/* High-contrast map backdrop */}
      {backdropFile ? (
        <Img
          src={staticFile(`${assetBase}/${backdropFile}`)}
          style={{
            position: "absolute",
            inset: 0,
            width: "100%",
            height: "100%",
            objectFit: "cover",
            filter: "brightness(0.84) contrast(1.22) saturate(1.20)",
          }}
        />
      ) : null}

      {/* Left/top dark readability scrim (placed BEFORE SVG vectors/callouts so map markers stay bright) */}
      <div
        style={{
          position: "absolute",
          inset: 0,
          background:
            "linear-gradient(108deg, rgba(6, 12, 24, 0.86) 0%, rgba(6, 12, 24, 0.56) 46%, rgba(6, 12, 24, 0.14) 100%)",
          pointerEvents: "none",
        }}
      />

      {/* Scaled 1920x1080 GIS vector overlay */}
      <svg
        width={1280}
        height={720}
        viewBox="0 0 1920 1080"
        style={{ position: "absolute", inset: 0 }}
      >
        <defs>
          <filter id="thumbGlow" x="-30%" y="-30%" width="160%" height="160%">
            <feGaussianBlur stdDeviation="10" result="blur" />
          </filter>
        </defs>

        {/* Subtle documentary focus rays */}
        {Array.from({ length: 18 }, (_, i) => {
          const angle = (i / 18) * Math.PI * 2;
          const r1 = 220;
          const r2 = 1500;
          return (
            <line
              key={`ray-${i}`}
              x1={focusX + Math.cos(angle) * r1}
              y1={focusY + Math.sin(angle) * r1}
              x2={focusX + Math.cos(angle) * r2}
              y2={focusY + Math.sin(angle) * r2}
              stroke="rgba(255, 255, 255, 0.08)"
              strokeWidth={i % 2 === 0 ? 4 : 2}
            />
          );
        })}

        {/* Highlight regions (crimson/coral/amber depending on style) */}
        {regions.map((reg, rIdx) => (
          <g key={`th-reg-${rIdx}`}>
            {reg.polygons.map((ring, pIdx) => {
              const d = polygonToSvgPath(ring);
              if (!d) return null;
              return (
                <g key={pIdx}>
                  <path
                    d={d}
                    fill="none"
                    stroke={
                      spec.visual_style === "vector_arrow"
                        ? MAP_THEME.coralGlow
                        : "rgba(250, 204, 21, 0.45)"
                    }
                    strokeWidth={16}
                    strokeLinejoin="round"
                  />
                  <path
                    d={d}
                    fill={
                      spec.visual_style === "vector_arrow"
                        ? "rgba(220, 59, 36, 0.22)"
                        : "rgba(245, 158, 11, 0.16)"
                    }
                    stroke="#FFFFFF"
                    strokeWidth={4}
                    strokeLinejoin="round"
                  />
                </g>
              );
            })}
          </g>
        ))}

        {/* Routes (glowing coastline / crimson vector arrow / blue river + orange band) */}
        {routes.map((rt, idx) => {
          const pts = rt.points ?? [];
          if (pts.length < 2) return null;
          if (rt.kind === "vector_arrow" || spec.visual_style === "vector_arrow") {
            const arr = curvedArrowPath(pts[0], pts[pts.length - 1], Boolean(rt.curved));
            return (
              <g key={`th-rt-${idx}`}>
                <path d={arr.d} fill="none" stroke="#FFFFFF" strokeWidth={18} strokeLinecap="round" />
                <path d={arr.d} fill="none" stroke="#DC2626" strokeWidth={11} strokeLinecap="round" />
                <g transform={`translate(${arr.tip.x}, ${arr.tip.y}) rotate(${arr.tipAngleDeg})`}>
                  <polygon
                    points="6,0 -34,-20 -24,0 -34,20"
                    fill="#DC2626"
                    stroke="#FFFFFF"
                    strokeWidth={4}
                    strokeLinejoin="round"
                  />
                </g>
              </g>
            );
          }

          const d = pointsToSmoothSvgPath(pts);
          if (rt.kind === "river" || rt.kind === "diversion" || spec.visual_style === "hydrology") {
            return (
              <g key={`th-rt-${idx}`}>
                {rt.kind === "diversion" || rt.highlight_band ? (
                  <path d={d} fill="none" stroke={MAP_THEME.diversionFill} strokeWidth={34} strokeLinecap="round" />
                ) : null}
                <path d={d} fill="none" stroke={MAP_THEME.riverOuterBlue} strokeWidth={20} strokeLinecap="round" />
                <path d={d} fill="none" stroke={MAP_THEME.riverCoreBlue} strokeWidth={12} strokeLinecap="round" />
              </g>
            );
          }

          return (
            <g key={`th-rt-${idx}`}>
              <path
                d={d}
                fill="none"
                stroke={MAP_THEME.coastGlowOuter}
                strokeWidth={30}
                strokeLinecap="round"
                opacity={0.7}
                filter="url(#thumbGlow)"
              />
              <path
                d={d}
                fill="none"
                stroke={MAP_THEME.coastGlowCore}
                strokeWidth={9}
                strokeLinecap="round"
              />
            </g>
          );
        })}

        {/* Target focal ring & callout pill on right/bottom map quadrant */}
        <circle
          cx={focusX}
          cy={focusY}
          r={68}
          fill="rgba(220, 38, 38, 0.24)"
          stroke="#FFE119"
          strokeWidth={5}
          strokeDasharray="16 10"
        />
        <circle cx={focusX} cy={focusY} r={18} fill="#DC2626" stroke="#FFFFFF" strokeWidth={5} />

        {calloutText ? (
          <g transform={`translate(${Math.min(1440, focusX - 60)}, ${Math.max(580, Math.min(920, focusY + 95))})`}>
            <rect
              x={0}
              y={0}
              width={Math.max(250, calloutText.length * 42 + 76)}
              height={76}
              rx={12}
              fill="rgba(16, 24, 38, 0.94)"
              stroke="#FFFFFF"
              strokeWidth={3}
            />
            <rect x={0} y={0} width={12} height={76} rx={4} fill={MAP_THEME.accentOrange} />
            <text
              x={34}
              y={52}
              fill="#FFFFFF"
              fontSize={38}
              fontWeight={TOCHI_THEME.weightBlack}
              fontFamily={TOCHI_THEME.displayFontFamily}
            >
              {calloutText}
            </text>
          </g>
        ) : null}
      </svg>

      {/* Top-right contour channel emblem */}
      <div
        style={{
          position: "absolute",
          top: 26,
          right: 28,
          width: 58,
          height: 58,
          borderRadius: "50%",
          backgroundColor: "rgba(16, 24, 36, 0.80)",
          border: "2px solid rgba(255, 255, 255, 0.45)",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
        }}
      >
        <svg width={40} height={40} viewBox="0 0 44 44">
          <circle cx={22} cy={22} r={18} fill="none" stroke="rgba(255,255,255,0.65)" strokeWidth={2} />
          <circle cx={22} cy={22} r={11} fill="none" stroke="rgba(255,255,255,0.85)" strokeWidth={2} />
          <circle cx={22} cy={22} r={5} fill="#FFE119" />
        </svg>
      </div>

      {/* Main High-CTR Thumbnail Typography Stack (top-left to center-left) */}
      <div
        style={{
          position: "absolute",
          left: 44,
          top: 38,
          maxWidth: 1120,
          display: "flex",
          flexDirection: "column",
          alignItems: "flex-start",
          gap: 14,
          zIndex: 10,
        }}
      >
        {spec.badge_text ? (
          <div
            style={{
              backgroundColor: "#DC2626",
              color: "#FFFFFF",
              border: "3px solid #FFFFFF",
              borderRadius: 10,
              padding: "6px 24px",
              fontFamily: TOCHI_THEME.displayFontFamily,
              fontSize: 34,
              fontWeight: TOCHI_THEME.weightBlack,
              letterSpacing: "0.04em",
              boxShadow: "0 8px 20px rgba(0, 0, 0, 0.65)",
            }}
          >
            {spec.badge_text}
          </div>
        ) : null}

        {/* Upper premise hook */}
        <div
          style={{
            fontFamily: TOCHI_THEME.displayFontFamily,
            fontSize: topFontSize,
            fontWeight: TOCHI_THEME.weightBlack,
            color: "#FFFFFF",
            lineHeight: 1.18,
            letterSpacing: "0.02em",
            WebkitTextStroke: "10px #080E18",
            paintOrder: "stroke fill",
            textShadow: "0 6px 18px rgba(0, 0, 0, 0.92), 0 0 8px rgba(255, 255, 255, 0.30)",
          }}
        >
          {spec.top_hook}
        </div>

        {/* Lower impact punchline with giant Dela Gothic One + optional crimson '?' */}
        <div style={{ display: "flex", alignItems: "center", gap: 10, flexWrap: "nowrap" }}>
          <div
            style={{
              fontFamily: TOCHI_THEME.thumbnailFontFamily,
              fontSize: bottomFontSize,
              fontWeight: TOCHI_THEME.weightBlack,
              color: bottomMainColor,
              lineHeight: 1.12,
              letterSpacing: "0.02em",
              WebkitTextStroke: "12px #080E18",
              paintOrder: "stroke fill",
              textShadow: "0 8px 22px rgba(0, 0, 0, 0.95), 0 0 8px rgba(255, 255, 255, 0.35)",
            }}
          >
            {renderEmphasisLine(spec.bottom_impact, spec.emphasis_word, bottomMainColor, emphasisColor)}
          </div>
          {spec.question_mark_accent ? (
            <div
              style={{
                fontFamily: TOCHI_THEME.thumbnailFontFamily,
                fontSize: Math.round(bottomFontSize * 1.2),
                fontWeight: TOCHI_THEME.weightBlack,
                color: "#EF4444",
                lineHeight: 1.0,
                WebkitTextStroke: "16px #FFFFFF",
                paintOrder: "stroke fill",
                textShadow: "0 10px 26px rgba(0, 0, 0, 0.92)",
                transform: "rotate(7deg)",
              }}
            >
              ？
            </div>
          ) : null}
        </div>
      </div>

      {/* Subtle bottom-left attribution */}
      {scene?.visual_spec?.map_credit ? (
        <div
          style={{
            position: "absolute",
            left: 28,
            bottom: 16,
            fontFamily: TOCHI_THEME.fontFamily,
            fontSize: 18,
            fontWeight: TOCHI_THEME.weightMedium,
            color: "rgba(241, 245, 249, 0.78)",
            textShadow: "0 2px 6px rgba(0, 0, 0, 0.9)",
          }}
        >
          {scene.visual_spec.map_credit}
        </div>
      ) : null}
    </AbsoluteFill>
  );
};
