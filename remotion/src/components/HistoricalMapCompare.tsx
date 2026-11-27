import React from "react";
import { AbsoluteFill, Img, interpolate, staticFile, useCurrentFrame } from "remotion";
import { MapData, ProjectedSceneGeo } from "../types";
import { TOCHI_THEME } from "../theme";

interface HistoricalMapCompareProps {
  mapData: MapData;
  sceneGeo?: ProjectedSceneGeo;
  assetBase: string;
  durationFrames: number;
}

export const HistoricalMapCompare: React.FC<HistoricalMapCompareProps> = ({
  mapData,
  sceneGeo,
  assetBase,
  durationFrames,
}) => {
  const frame = useCurrentFrame();
  const safeDur = Math.max(durationFrames, 1);

  const beforePath = sceneGeo?.compare_before_path || sceneGeo?.backdrop_path || mapData.gsi_backdrop;
  const afterPath = sceneGeo?.compare_after_path || sceneGeo?.backdrop_path || mapData.gsi_backdrop;
  const beforeLabel = sceneGeo?.compare_before_label || "1960〜70年代";
  const afterLabel = sceneGeo?.compare_after_label || "現在（最新空中写真）";

  // Smoothly sweep divider from left to right and settle near 50%
  const splitPct = interpolate(
    frame,
    [0, safeDur * 0.25, safeDur * 0.72, safeDur],
    [18, 78, 32, 52],
    { extrapolateRight: "clamp" }
  );
  const zoom = interpolate(frame, [0, safeDur], [1.0, 1.05], { extrapolateRight: "clamp" });

  return (
    <AbsoluteFill style={{ backgroundColor: TOCHI_THEME.bgDeep, overflow: "hidden" }}>
      <div
        style={{
          width: 1920,
          height: 1080,
          position: "relative",
          transform: `scale(${zoom})`,
          transformOrigin: "center center",
        }}
      >
        {/* Right/base layer: Modern aerial */}
        {afterPath ? (
          <Img
            src={staticFile(`${assetBase}/${afterPath}`)}
            style={{
              position: "absolute",
              inset: 0,
              width: "100%",
              height: "100%",
              objectFit: "cover",
            }}
          />
        ) : null}

        {/* Left/clipped layer: Historical aerial */}
        {beforePath ? (
          <div
            style={{
              position: "absolute",
              inset: 0,
              clipPath: `inset(0 ${100 - splitPct}% 0 0)`,
            }}
          >
            <Img
              src={staticFile(`${assetBase}/${beforePath}`)}
              style={{
                width: "100%",
                height: "100%",
                objectFit: "cover",
                filter: "sepia(0.18) contrast(1.06)",
              }}
            />
          </div>
        ) : null}

        {/* Vertical divider line */}
        <div
          style={{
            position: "absolute",
            top: 0,
            bottom: 0,
            left: `${splitPct}%`,
            width: 6,
            marginLeft: -3,
            backgroundColor: TOCHI_THEME.accentYellow,
            boxShadow: "0 0 24px rgba(250, 204, 21, 0.9)",
          }}
        />
      </div>

      {/* Era badges matching @tochinoriyuu comparison style */}
      <div
        style={{
          position: "absolute",
          left: 56,
          top: 230,
          backgroundColor: "rgba(9, 16, 28, 0.9)",
          border: `2px solid ${TOCHI_THEME.textWhite}`,
          borderRadius: 10,
          padding: "8px 20px",
          fontFamily: TOCHI_THEME.fontFamily,
          fontSize: 24,
          fontWeight: 900,
          color: TOCHI_THEME.textWhite,
          zIndex: 22,
        }}
      >
        昔：{beforeLabel}
      </div>
      <div
        style={{
          position: "absolute",
          right: 56,
          top: 230,
          backgroundColor: TOCHI_THEME.accentYellow,
          border: "2px solid #0F172A",
          borderRadius: 10,
          padding: "8px 20px",
          fontFamily: TOCHI_THEME.fontFamily,
          fontSize: 24,
          fontWeight: 900,
          color: "#0F172A",
          zIndex: 22,
        }}
      >
        いま：{afterLabel}
      </div>
    </AbsoluteFill>
  );
};
