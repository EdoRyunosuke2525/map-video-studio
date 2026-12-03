import React from "react";
import { Img, interpolate, staticFile, useCurrentFrame } from "remotion";
import { ImageCredit } from "../types";
import { FONT_SIZES, TOCHI_THEME } from "../theme";

interface PhotoOverlayProps {
  credit?: ImageCredit;
  caption: string;
  assetBase: string;
  durationFrames: number;
}

export const PhotoOverlay: React.FC<PhotoOverlayProps> = ({
  credit,
  caption,
  assetBase,
  durationFrames,
}) => {
  const frame = useCurrentFrame();
  if (!credit || !credit.local_path) return null;

  const scale = interpolate(frame, [0, Math.max(durationFrames, 1)], [1.0, 1.07], {
    extrapolateRight: "clamp",
  });
  const opacity = interpolate(frame, [0, 12], [0, 1], { extrapolateRight: "clamp" });

  return (
    <div
      style={{
        position: "absolute",
        right: 64,
        top: 230,
        width: 820,
        height: 540,
        borderRadius: 16,
        overflow: "hidden",
        border: `3px solid ${TOCHI_THEME.textWhite}`,
        boxShadow: "0 20px 55px rgba(0, 0, 0, 0.65)",
        backgroundColor: TOCHI_THEME.bgDeep,
        opacity,
        zIndex: 15,
      }}
    >
      <Img
        src={staticFile(`${assetBase}/${credit.local_path}`)}
        style={{
          width: "100%",
          height: "100%",
          objectFit: "cover",
          transform: `scale(${scale})`,
        }}
      />
      <div
        style={{
          position: "absolute",
          left: 0,
          right: 0,
          bottom: 0,
          padding: "14px 20px",
          background: "linear-gradient(transparent, rgba(0, 0, 0, 0.88))",
          fontFamily: TOCHI_THEME.fontFamily,
          display: "flex",
          justifyContent: "space-between",
          alignItems: "flex-end",
          gap: 12,
        }}
      >
        <div style={{ fontSize: 24, fontWeight: TOCHI_THEME.weightBold, color: TOCHI_THEME.textWhite }}>
          {caption || credit.title}
        </div>
        <div style={{ fontSize: FONT_SIZES.minCaption, fontWeight: TOCHI_THEME.weightMedium, color: TOCHI_THEME.accentYellow, whiteSpace: "nowrap" }}>
          {credit.attribution_text}
        </div>
      </div>
    </div>
  );
};
