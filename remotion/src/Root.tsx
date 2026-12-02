import React from "react";
import { Composition, Still } from "remotion";
import { EndCard } from "./components/EndCard";
import { useEnsureFontsLoaded } from "./fonts";
import { ThumbnailComposition } from "./components/ThumbnailComposition";
import { DEFAULT_DOCUMENTARY_PROPS, DEFAULT_SHORT_PROPS, DEFAULT_THUMBNAIL_PROPS } from "./defaultProps";
import { MainVideo } from "./MainVideo";
import { SHORT_H, SHORT_W, ShortCover, ShortVideo } from "./ShortVideo";
import { DocumentaryProps, EndCardAudio, EndCardConfig, ShortVideoProps } from "./types";

/** Stand-alone preview of the channel end card (`npx remotion still EndCardPreview --frame=120`). */
const EndCardPreview: React.FC<{ endCard?: Partial<EndCardConfig>; audio?: EndCardAudio }> = ({ endCard, audio }) => {
  useEnsureFontsLoaded();
  return <EndCard config={endCard} audio={audio} />;
};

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
      <Composition
        id="ShortVideo"
        component={ShortVideo as unknown as React.FC<Record<string, unknown>>}
        durationInFrames={60}
        fps={30}
        width={SHORT_W}
        height={SHORT_H}
        defaultProps={DEFAULT_SHORT_PROPS as unknown as Record<string, unknown>}
        calculateMetadata={({ props }) => {
          const typed = props as unknown as ShortVideoProps;
          const tl = typed?.timeline;
          return {
            durationInFrames: Math.max(1, tl?.total_frames ?? 60),
            fps: tl?.fps ?? 30,
            width: tl?.width ?? SHORT_W,
            height: tl?.height ?? SHORT_H,
          };
        }}
      />
      <Composition
        id="EndCardPreview"
        component={EndCardPreview as unknown as React.FC<Record<string, unknown>>}
        defaultProps={{} as Record<string, unknown>}
        calculateMetadata={({ props }) => {
          const sec = Number((props as { durationSec?: number }).durationSec ?? 10);
          return { durationInFrames: Math.max(30, Math.round(sec * 30)) };
        }}
        durationInFrames={300}
        fps={30}
        width={1920}
        height={1080}
      />
      <Still
        id="ShortCover"
        component={ShortCover as unknown as React.FC<Record<string, unknown>>}
        width={SHORT_W}
        height={SHORT_H}
        defaultProps={DEFAULT_SHORT_PROPS as unknown as Record<string, unknown>}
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
