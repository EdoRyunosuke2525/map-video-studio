import React from "react";
import {
  AbsoluteFill,
  Audio,
  Easing,
  Img,
  interpolate,
  Sequence,
  spring,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { useEnsureFontsLoaded } from "./fonts";
import { SceneView } from "./MainVideo";
import { FONT_SIZES, TOCHI_THEME } from "./theme";
import {
  ImageCredit,
  ScriptScene,
  SceneTiming,
  ShortSegmentTiming,
  ShortVideoProps,
  SubtitleChunk,
} from "./types";
import { fitTextToBox } from "./utils/textFit";

/**
 * Vertical 9:16 YouTube Short (1080x1920) built from the long-form run's own scenes.
 *
 * Safe area: YouTube's Shorts UI covers roughly the top ~140px (search / menu), the bottom
 * ~420px (title, channel, subscribe, music) and a ~150px column on the right (like / comment /
 * share). Everything that must be read stays inside x 60–930, y 170–1480:
 *   hook headline (y 190–470) → 16:9 scene panel (y 500–1108) → on-screen fact pill →
 *   large captions (y 1220–1470) → nothing below 1480 except the background.
 */

export const SHORT_W = 1080;
export const SHORT_H = 1920;
const PANEL_TOP = 500;
const PANEL_SCALE = SHORT_W / 1920; // 16:9 scene rendered at 1920x1080 and scaled to full width
const PANEL_H = Math.round(1080 * PANEL_SCALE);
const SAFE_X0 = 60;
const SAFE_X1 = 930;
const CAPTION_TOP = 1215;
/** Story-progress bar between the hook headline and the scene panel. */
const PROGRESS_TOP = 478;
const PROGRESS_H = 10;
/** Segment change punch-in (frames). */
const PUNCH_FRAMES = 9;

const OUTLINE_SHADOW =
  "0 0 2px #000, 3px 3px 0 #000, -3px -3px 0 #000, 3px -3px 0 #000, -3px 3px 0 #000, 0 3px 0 #000, 0 -3px 0 #000, 3px 0 0 #000, -3px 0 0 #000, 0 8px 18px rgba(0,0,0,0.55)";

const sceneTimingFor = (seg: ShortSegmentTiming, fps: number): SceneTiming => ({
  scene_id: seg.visual_scene_id,
  chapter_no: 0,
  show_chapter_card: false,
  chapter_card_frames: 0,
  audio_file: "",
  audio_duration_sec: seg.audio_duration_sec,
  scene_duration_sec: seg.duration_frames / fps,
  start_frame: 0,
  duration_frames: seg.duration_frames,
  narration_offset_frames: 0,
  subtitle_chunks: [],
});

const sceneBackdrop = (props: ShortVideoProps, sceneId: string, credit?: ImageCredit): string => {
  const geo = props.mapData.scenes?.[sceneId];
  return geo?.backdrop_path || geo?.earth_texture_path || credit?.local_path || props.mapData.gsi_backdrop || "";
};

const HighlightedLine: React.FC<{ text: string; tokens: string[]; hitColor?: string; baseColor?: string }> = ({
  text,
  tokens,
  hitColor = "#FFE14D",
  baseColor = "#FFFFFF",
}) => {
  const valid = tokens.filter((t) => t && t.trim().length > 0 && text.includes(t));
  if (valid.length === 0) return <>{text}</>;
  const escaped = valid.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const parts = text.split(new RegExp(`(${escaped.join("|")})`, "g"));
  return (
    <>
      {parts.map((part, idx) => (
        <span key={`${part}-${idx}`} style={{ color: valid.includes(part) ? hitColor : baseColor }}>
          {part}
        </span>
      ))}
    </>
  );
};

const CaptionBlock: React.FC<{ chunks: SubtitleChunk[]; emphasis: string[] }> = ({ chunks, emphasis }) => {
  const frame = useCurrentFrame();
  const active = chunks.find((c) => frame >= c.start_frame && frame < c.end_frame) ?? null;
  if (!active) return null;
  const fit = fitTextToBox(active.text, { maxWidthPx: SAFE_X1 - SAFE_X0, maxLines: 2, maxFontPx: 74, minFontPx: 54 });
  const pop = interpolate(frame - active.start_frame, [0, 5], [0.92, 1], { extrapolateRight: "clamp" });
  return (
    <div
      style={{
        position: "absolute",
        left: SAFE_X0,
        width: SAFE_X1 - SAFE_X0,
        top: CAPTION_TOP,
        textAlign: "center",
        fontFamily: TOCHI_THEME.thumbnailFontFamily,
        fontWeight: 900,
        fontSize: fit.fontSize,
        lineHeight: 1.22,
        color: "#FFFFFF",
        textShadow: OUTLINE_SHADOW,
        transform: `scale(${pop})`,
        transformOrigin: "50% 0%",
      }}
    >
      {fit.lines.map((line, i) => (
        <div key={i}>
          <HighlightedLine text={line} tokens={[...(active.highlight_tokens || []), ...emphasis]} />
        </div>
      ))}
    </div>
  );
};

const HookHeadline: React.FC<{ text: string; small?: boolean }> = ({ text, small }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const fit = fitTextToBox(text, {
    maxWidthPx: SAFE_X1 - SAFE_X0,
    maxLines: 2,
    maxFontPx: small ? 84 : 104,
    minFontPx: 64,
  });
  const s = spring({ frame, fps, config: { damping: 14, stiffness: 160 } });
  return (
    <div
      style={{
        position: "absolute",
        left: SAFE_X0,
        width: SAFE_X1 - SAFE_X0,
        top: 190,
        height: 280,
        display: "flex",
        flexDirection: "column",
        justifyContent: "center",
        alignItems: "center",
        textAlign: "center",
        fontFamily: TOCHI_THEME.thumbnailFontFamily,
        fontWeight: 900,
        fontSize: fit.fontSize,
        lineHeight: 1.16,
        color: "#FFFFFF",
        textShadow: OUTLINE_SHADOW,
        transform: `scale(${0.85 + 0.15 * s})`,
      }}
    >
      {fit.lines.map((line, i) => (
        <div key={i} style={{ color: i === fit.lines.length - 1 && fit.lines.length > 1 ? "#FFE14D" : "#FFFFFF" }}>
          {line}
        </div>
      ))}
    </div>
  );
};

const FACT_PILL_MAX_W = SAFE_X1 - SAFE_X0;

const FactPill: React.FC<{ text?: string }> = ({ text }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  if (!text) return null;
  // Long on-screen facts used to overflow (nowrap at a fixed 50px, ~15 chars max) under the
  // right-hand Shorts buttons; fit inside the safe column instead (≤2 lines).
  const fit = fitTextToBox(text, { maxWidthPx: FACT_PILL_MAX_W - 2 * 34 - 8, maxLines: 2, maxFontPx: 50, minFontPx: 36 });
  const s = spring({ frame: frame - 4, fps, config: { damping: 12, stiffness: 190 } });
  return (
    <div
      style={{
        position: "absolute",
        top: PANEL_TOP + PANEL_H + 22,
        left: SAFE_X0,
        width: FACT_PILL_MAX_W,
        display: "flex",
        justifyContent: "center",
        opacity: Math.min(1, Math.max(0, s) * 1.5),
        transform: `scale(${0.7 + 0.3 * Math.max(0, s)})`,
      }}
    >
      <div
        style={{
          background: "#E0162B",
          color: "#FFFFFF",
          border: "4px solid #FFFFFF",
          borderRadius: fit.lines.length > 1 ? 32 : 999,
          padding: "8px 34px",
          fontFamily: TOCHI_THEME.thumbnailFontFamily,
          fontWeight: 900,
          fontSize: fit.fontSize,
          lineHeight: 1.18,
          textAlign: "center",
          boxShadow: "0 8px 18px rgba(0,0,0,0.45)",
          maxWidth: FACT_PILL_MAX_W,
          boxSizing: "border-box",
        }}
      >
        {fit.lines.map((ln, i) => (
          <div key={i}>{ln}</div>
        ))}
      </div>
    </div>
  );
};

/** Segmented story-progress bar: one block per narration segment, current one filling up. */
const StoryProgress: React.FC<{ segments: ShortSegmentTiming[]; endFrame: number }> = ({ segments, endFrame }) => {
  const frame = useCurrentFrame();
  if (segments.length < 2 || frame >= endFrame) return null;
  const gap = 10;
  const total = SAFE_X1 - SAFE_X0;
  return (
    <div style={{ position: "absolute", left: SAFE_X0, top: PROGRESS_TOP, width: total, height: PROGRESS_H, display: "flex", gap }}>
      {segments.map((seg) => {
        const fill = Math.max(0, Math.min(1, (frame - seg.start_frame) / Math.max(1, seg.duration_frames)));
        return (
          <div
            key={seg.index}
            style={{
              flex: 1,
              height: "100%",
              borderRadius: 999,
              background: "rgba(255,255,255,0.28)",
              overflow: "hidden",
              boxShadow: "0 2px 6px rgba(0,0,0,0.35)",
            }}
          >
            <div style={{ width: `${fill * 100}%`, height: "100%", background: "#FFE14D", borderRadius: 999 }} />
          </div>
        );
      })}
    </div>
  );
};

const ScenePanel: React.FC<{ props: ShortVideoProps; seg: ShortSegmentTiming; scene: ScriptScene }> = ({ props, seg, scene }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const primary = props.credits.images.find((c) => c.scene_id === scene.scene_id && c.role !== "secondary");
  const secondary = props.credits.images.find((c) => c.scene_id === scene.scene_id && c.role === "secondary");
  // Punch-in on every segment change (scale overshoot settling into the slow push), plus a
  // brief white flash on cuts after the first — gives the vertical edit a visible beat.
  const drift = interpolate(frame, [0, seg.duration_frames], [1.0, 1.06], {
    extrapolateRight: "clamp",
    easing: Easing.inOut(Easing.quad),
  });
  const punch = interpolate(frame, [0, PUNCH_FRAMES], [1.09, 1.0], {
    extrapolateRight: "clamp",
    easing: Easing.out(Easing.cubic),
  });
  const zoom = drift * punch;
  // Only the first segment fades in; later cuts stay opaque (a fade dipped the panel to the
  // blurred background and read as a muddy flicker) and get the punch + flash instead.
  const enter = seg.index > 0 ? 1 : interpolate(frame, [0, 6], [0, 1], { extrapolateRight: "clamp" });
  const flash = seg.index > 0 ? interpolate(frame, [0, 1, 8], [0, 0.42, 0], { extrapolateRight: "clamp" }) : 0;
  return (
    <div
      style={{
        position: "absolute",
        top: PANEL_TOP,
        left: 0,
        width: SHORT_W,
        height: PANEL_H,
        overflow: "hidden",
        borderTop: "6px solid #FFE14D",
        borderBottom: "6px solid #FFE14D",
        boxShadow: "0 18px 40px rgba(0,0,0,0.55)",
        opacity: enter,
      }}
    >
      <div
        style={{
          width: 1920,
          height: 1080,
          transform: `scale(${PANEL_SCALE * zoom})`,
          transformOrigin: "50% 50%",
          position: "absolute",
          left: (SHORT_W - 1920) / 2,
          top: (PANEL_H - 1080) / 2,
        }}
      >
        <SceneView
          scene={scene}
          timing={sceneTimingFor(seg, fps)}
          mapData={props.mapData}
          sceneGeo={props.mapData.scenes?.[scene.scene_id]}
          imageCredit={primary}
          secondaryImageCredit={secondary}
          isLastScene={false}
          narrationVolume={0}
          assetBase={props.assetBase}
          visualOnly
        />
      </div>
      {flash > 0 ? <AbsoluteFill style={{ backgroundColor: "#FFFFFF", opacity: flash }} /> : null}
      {seg.credit_line ? (
        /* Left-aligned inside the safe column: the old right-aligned 17px credit sat under the
           Shorts like/comment buttons and below the legibility floor. */
        <div
          style={{
            position: "absolute",
            left: SAFE_X0,
            bottom: 8,
            fontFamily: TOCHI_THEME.fontFamily,
            fontSize: FONT_SIZES.minCaption,
            color: "rgba(255,255,255,0.92)",
            textShadow: "0 1px 3px #000, 0 0 6px rgba(0,0,0,0.8)",
            maxWidth: SAFE_X1 - SAFE_X0,
            whiteSpace: "nowrap",
            overflow: "hidden",
            textOverflow: "ellipsis",
          }}
        >
          {seg.credit_line}
        </div>
      ) : null}
    </div>
  );
};

const Background: React.FC<{ src: string; assetBase: string }> = ({ src, assetBase }) => (
  <AbsoluteFill style={{ background: "linear-gradient(180deg, #0B1B33 0%, #10284A 55%, #0A1426 100%)" }}>
    {src ? (
      <Img
        src={staticFile(`${assetBase}/${src}`)}
        style={{
          position: "absolute",
          inset: -60,
          width: SHORT_W + 120,
          height: SHORT_H + 120,
          objectFit: "cover",
          filter: "blur(28px) brightness(0.55) saturate(1.2)",
        }}
      />
    ) : null}
    <AbsoluteFill style={{ background: "linear-gradient(180deg, rgba(4,10,22,0.55) 0%, rgba(4,10,22,0.15) 40%, rgba(4,10,22,0.6) 100%)" }} />
  </AbsoluteFill>
);

const EndCard: React.FC<{ cta: string; mainTitle: string; channelName: string }> = ({ cta, mainTitle, channelName }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const s = spring({ frame, fps, config: { damping: 15 } });
  const titleFit = fitTextToBox(mainTitle, { maxWidthPx: SAFE_X1 - SAFE_X0 - 60, maxLines: 3, maxFontPx: 54, minFontPx: 40 });
  return (
    <AbsoluteFill style={{ background: "rgba(5, 12, 26, 0.82)", opacity: Math.min(1, s * 1.4) }}>
      <div
        style={{
          position: "absolute",
          left: SAFE_X0,
          width: SAFE_X1 - SAFE_X0,
          top: 560,
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          gap: 34,
          transform: `translateY(${(1 - s) * 40}px)`,
          fontFamily: TOCHI_THEME.thumbnailFontFamily,
          textAlign: "center",
        }}
      >
        <div style={{ fontSize: 96, fontWeight: 900, color: "#FFE14D", textShadow: OUTLINE_SHADOW }}>{cta || "続きは本編で"}</div>
        <div
          style={{
            background: "#FFFFFF",
            color: "#14213D",
            borderRadius: 28,
            padding: "26px 34px",
            fontSize: titleFit.fontSize,
            fontWeight: 900,
            lineHeight: 1.25,
            border: "6px solid #E0162B",
            boxShadow: "0 14px 30px rgba(0,0,0,0.5)",
          }}
        >
          {titleFit.lines.map((l, i) => (
            <div key={i}>{l}</div>
          ))}
        </div>
        <div style={{ fontSize: 44, fontWeight: 800, color: "#FFFFFF", textShadow: OUTLINE_SHADOW }}>
          ▶ 本編は {channelName} のチャンネルで
        </div>
      </div>
    </AbsoluteFill>
  );
};

export const ShortVideo: React.FC<ShortVideoProps> = (props) => {
  useEnsureFontsLoaded();
  const { short, timeline, script, assetBase } = props;
  const scenes = new Map<string, ScriptScene>(script.scenes.map((s) => [s.scene_id, s]));
  const firstScene = timeline.segments[0]?.visual_scene_id ?? "";
  const bg = sceneBackdrop(props, firstScene, props.credits.images.find((c) => c.scene_id === firstScene));
  return (
    <AbsoluteFill style={{ width: SHORT_W, height: SHORT_H, overflow: "hidden" }}>
      <Background src={bg} assetBase={assetBase} />
      {props.bgmPath ? (
        <Audio src={staticFile(`${assetBase}/${props.bgmPath}`)} volume={props.bgmVolume ?? 0.1} loop />
      ) : null}
      {timeline.segments.map((seg) => {
        const scene = scenes.get(seg.visual_scene_id);
        const emph = short.segments[seg.index]?.emphasis ?? [];
        return (
          <Sequence key={`seg-${seg.index}`} from={seg.start_frame} durationInFrames={seg.duration_frames}>
            {seg.audio_file ? <Audio src={staticFile(`${assetBase}/${seg.audio_file}`)} /> : null}
            {scene ? <ScenePanel props={props} seg={seg} scene={scene} /> : null}
            <FactPill text={seg.on_screen_text} />
            <CaptionBlock chunks={seg.subtitle_chunks} emphasis={emph} />
          </Sequence>
        );
      })}
      <Sequence from={0} durationInFrames={Math.max(1, timeline.end_card_start_frame)}>
        <HookHeadline text={short.hook_text} />
      </Sequence>
      <StoryProgress segments={timeline.segments} endFrame={Math.max(1, timeline.end_card_start_frame)} />
      {timeline.end_card_frames > 0 ? (
        <Sequence from={timeline.end_card_start_frame} durationInFrames={timeline.end_card_frames}>
          <EndCard cta={short.cta_text} mainTitle={props.mainTitle} channelName={props.channelName} />
        </Sequence>
      ) : null}
    </AbsoluteFill>
  );
};

/** Vertical cover image (YouTube Shorts thumbnail) — same backdrop family as the Short. */
export const ShortCover: React.FC<ShortVideoProps> = (props) => {
  useEnsureFontsLoaded();
  const { short, assetBase } = props;
  const sceneId = props.coverSceneId || props.timeline.segments[0]?.visual_scene_id || "";
  const bg =
    props.coverBackdrop ||
    sceneBackdrop(props, sceneId, props.credits.images.find((c) => c.scene_id === sceneId));
  const topFit = fitTextToBox(short.cover_top, { maxWidthPx: 940, maxLines: 2, maxFontPx: 120, minFontPx: 80 });
  const bottomFit = fitTextToBox(short.cover_bottom, { maxWidthPx: 940, maxLines: 2, maxFontPx: 150, minFontPx: 80 });
  const emph = short.cover_emphasis || "";
  return (
    <AbsoluteFill style={{ width: SHORT_W, height: SHORT_H, background: "#0B1B33", overflow: "hidden" }}>
      {bg ? (
        <Img
          src={staticFile(`${assetBase}/${bg}`)}
          style={{ position: "absolute", inset: 0, width: "100%", height: "100%", objectFit: "cover", filter: "saturate(1.25) contrast(1.08)" }}
        />
      ) : null}
      <AbsoluteFill
        style={{
          background:
            "linear-gradient(180deg, rgba(4,10,22,0.72) 0%, rgba(4,10,22,0.25) 38%, rgba(4,10,22,0.1) 60%, rgba(4,10,22,0.55) 100%)",
        }}
      />
      <div
        style={{
          position: "absolute",
          left: 70,
          width: 940,
          top: 300,
          fontFamily: TOCHI_THEME.thumbnailFontFamily,
          fontWeight: 900,
          textAlign: "center",
          lineHeight: 1.12,
        }}
      >
        <div style={{ fontSize: topFit.fontSize, color: "#FFFFFF", textShadow: OUTLINE_SHADOW }}>
          {topFit.lines.map((l, i) => (
            <div key={i}>{l}</div>
          ))}
        </div>
        <div style={{ fontSize: bottomFit.fontSize, color: "#FFE14D", textShadow: OUTLINE_SHADOW, marginTop: 24 }}>
          {bottomFit.lines.map((l, i) => (
            <div key={i}>
              <HighlightedLine text={l} tokens={emph ? [emph] : []} hitColor="#FF3B30" baseColor="#FFE14D" />
            </div>
          ))}
        </div>
      </div>
      <div
        style={{
          position: "absolute",
          left: 0,
          width: SHORT_W,
          top: 1330,
          display: "flex",
          justifyContent: "center",
        }}
      >
        <div
          style={{
            background: "#E0162B",
            color: "#FFFFFF",
            borderRadius: 999,
            padding: "12px 40px",
            border: "5px solid #FFFFFF",
            fontFamily: TOCHI_THEME.thumbnailFontFamily,
            fontWeight: 900,
            fontSize: 52,
          }}
        >
          {props.channelName}
        </div>
      </div>
    </AbsoluteFill>
  );
};
