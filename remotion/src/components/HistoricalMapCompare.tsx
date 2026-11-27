import React from "react";
import { AbsoluteFill, Img, interpolate, staticFile, useCurrentFrame } from "remotion";
import { MapData, ProjectedSceneGeo } from "../types";
import { SAFE_AREA, TOCHI_THEME } from "../theme";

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

  const mv = sceneGeo?.map_view;
  const effZoom = sceneGeo?.effective_zoom ?? mv?.zoom ?? mapData.map_center.zoom;
  const viewMatchesGlobal =
    !mv ||
    (Math.abs(mv.lat - mapData.map_center.lat) < 1e-3 &&
      Math.abs(mv.lon - mapData.map_center.lon) < 1e-3 &&
      effZoom === mapData.map_center.zoom);
  const safeFallback = viewMatchesGlobal ? mapData.gsi_backdrop : "";
  const beforePath = sceneGeo?.compare_before_path || sceneGeo?.backdrop_path || safeFallback;
  const afterPath = sceneGeo?.compare_after_path || sceneGeo?.backdrop_path || safeFallback;
  const beforeLabel = sceneGeo?.compare_before_label || "1960〜70年代";
  const afterLabel = sceneGeo?.compare_after_label || "現在（最新空中写真）";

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

        <div
          style={{
            position: "absolute",
            top: 0,
            bottom: 0,
            left: `${splitPct}%`,
            width: 5,
            marginLeft: -2.5,
            backgroundColor: TOCHI_THEME.accentYellow,
            boxShadow: "0 0 12px rgba(0, 0, 0, 0.55)",
          }}
        />
      </div>

      {/* Era badges cleanly below topHeaderCompact */}
      <div
        style={{
          position: "absolute",
          left: SAFE_AREA.marginX,
          top: SAFE_AREA.topHeaderCompact + 12,
          backgroundColor: TOCHI_THEME.pillDark,
          border: `2px solid ${TOCHI_THEME.textWhite}`,
          borderRadius: 10,
          padding: "10px 24px",
          fontFamily: TOCHI_THEME.displayFontFamily,
          fontSize: 28,
          fontWeight: TOCHI_THEME.weightBlack,
          color: TOCHI_THEME.textWhite,
          boxShadow: "0 8px 22px rgba(0, 0, 0, 0.45)",
          zIndex: 22,
        }}
      >
        昔：{beforeLabel}
      </div>
      <div
        style={{
          position: "absolute",
          right: SAFE_AREA.marginX,
          top: SAFE_AREA.topHeaderCompact + 12,
          backgroundColor: TOCHI_THEME.accentYellow,
          border: `2px solid ${TOCHI_THEME.inkPrimary}`,
          borderRadius: 10,
          padding: "10px 24px",
          fontFamily: TOCHI_THEME.displayFontFamily,
          fontSize: 28,
          fontWeight: TOCHI_THEME.weightBlack,
          color: TOCHI_THEME.inkPrimary,
          boxShadow: "0 8px 22px rgba(0, 0, 0, 0.40)",
          zIndex: 22,
        }}
      >
        いま：{afterLabel}
      </div>
    </AbsoluteFill>
  );
};
