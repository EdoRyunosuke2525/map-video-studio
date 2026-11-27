import React from "react";
import { Composition, Still } from "remotion";
import { ThumbnailComposition } from "./components/ThumbnailComposition";
import { DEFAULT_DOCUMENTARY_PROPS, DEFAULT_THUMBNAIL_PROPS } from "./defaultProps";
import { MainVideo } from "./MainVideo";
import { DocumentaryProps } from "./types";

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <Composition
        id="TochiDocumentary"
        component={MainVideo as unknown as React.FC<Record<string, unknown>>}
        durationInFrames={120}
        fps={30}
        width={1920}
        height={1080}
        defaultProps={DEFAULT_DOCUMENTARY_PROPS as unknown as Record<string, unknown>}
        calculateMetadata={({ props }) => {
          const typed = props as unknown as DocumentaryProps;
          const timings = typed?.timings;
          return {
            durationInFrames: Math.max(1, timings?.total_frames ?? 120),
            fps: timings?.fps ?? 30,
            width: timings?.width ?? 1920,
            height: timings?.height ?? 1080,
          };
        }}
      />
      <Still
        id="ThumbnailComposition"
        component={ThumbnailComposition as unknown as React.FC<Record<string, unknown>>}
        width={1280}
        height={720}
        defaultProps={DEFAULT_THUMBNAIL_PROPS as unknown as Record<string, unknown>}
      />
    </>
  );
};
