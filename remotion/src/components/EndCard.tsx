import React from "react";
import { AbsoluteFill, Audio, interpolate, Sequence, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { TOCHI_THEME } from "../theme";
import { EndCardAudio, EndCardConfig } from "../types";

/**
 * Channel end card (last ~10 s of the long-form video).
 *
 * Layout is built around YouTube's end-screen elements (added in YouTube Studio, 5–20 s before the
 * end): two 16:9 video slots left/right and a round subscribe element in the middle. The card only
 * draws the frames/labels under those elements; keep EC_SLOTS in sync with the Studio placement.
 */
export const EC_SLOTS = {
  videoW: 704,
  videoH: 396,
  videoY: 236,
  leftX: 120,
  rightX: 1096,
  subscribeSize: 232,
  subscribeCx: 960,
  subscribeCy: 434,
} as const;

export const DEFAULT_END_CARD: EndCardConfig = {
  channelName: "見えてくる地理",
  headline: "ご視聴ありがとうございました",
  tagline: "地図と歴史を重ねると、街の姿が見えてくる。",
  subscribeLabel: "チャンネル登録",
  likeLabel: "高評価",
  subscribeHint: "新作を見逃さない",
  likeHint: "次の動画の励みになります",
  leftSlotLabel: "次に見る",
  rightSlotLabel: "あわせて見る",
};

const ThumbIcon: React.FC<{ size: number; color: string }> = ({ size, color }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill={color} aria-hidden>
    <path d="M2 10.5h4.2V21H2V10.5zm6.2 0 3.6-7.1c.5-.9 1.7-1.2 2.6-.7.7.4 1.1 1.2.9 2L14.6 9h5.4c1.3 0 2.2 1.2 1.9 2.4l-1.9 7.6c-.3 1.1-1.2 2-2.4 2H8.2V10.5z" />
  </svg>
);

const BellIcon: React.FC<{ size: number; color: string }> = ({ size, color }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill={color} aria-hidden>
    <path d="M12 22a2.5 2.5 0 0 0 2.4-1.8h-4.8A2.5 2.5 0 0 0 12 22zm7-5.6V11c0-3.1-1.7-5.7-4.6-6.4V4a2.4 2.4 0 0 0-4.8 0v.6C6.7 5.3 5 7.9 5 11v5.4l-1.7 1.7V19h17.4v-.9L19 16.4z" />
  </svg>
);

const PlayIcon: React.FC<{ size: number; color: string }> = ({ size, color }) => (
  <svg width={size} height={size} viewBox="0 0 24 24" fill={color} aria-hidden>
    <path d="M8 5.2v13.6L19.2 12 8 5.2z" />
  </svg>
);

const useEnter = (delay: number): number => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  return spring({ frame: frame - delay, fps, config: { damping: 16, stiffness: 120 } });
};

const VideoSlot: React.FC<{ x: number; label: string; delay: number }> = ({ x, label, delay }) => {
  const e = useEnter(delay);
  return (
    <div
      style={{
        position: "absolute",
        left: x,
        top: EC_SLOTS.videoY,
        width: EC_SLOTS.videoW,
        opacity: Math.min(1, e * 1.4),
        transform: `translateY(${(1 - e) * 36}px)`,
      }}
    >
      <div
        style={{
          display: "inline-flex",
          alignItems: "center",
          gap: 8,
          backgroundColor: TOCHI_THEME.accentYellow,
          color: TOCHI_THEME.inkPrimary,
          fontSize: 28,
          fontWeight: TOCHI_THEME.weightBlack,
          padding: "4px 20px 4px 12px",
          borderRadius: "10px 10px 0 0",
        }}
      >
        <PlayIcon size={28} color={TOCHI_THEME.inkPrimary} />
        {label}
      </div>
      <div
        style={{
          width: EC_SLOTS.videoW,
          height: EC_SLOTS.videoH,
          boxSizing: "border-box",
          border: `4px solid ${TOCHI_THEME.accentYellow}`,
          borderRadius: "0 12px 12px 12px",
          backgroundColor: "rgba(10, 16, 26, 0.55)",
          boxShadow: "0 16px 40px rgba(0, 0, 0, 0.45)",
        }}
      />
    </div>
  );
};

const SubscribeSlot: React.FC<{ cfg: EndCardConfig }> = ({ cfg }) => {
  const frame = useCurrentFrame();
  const e = useEnter(14);
  const pulse = 1 + 0.035 * Math.sin(Math.max(0, frame - 30) * 0.16);
  const s = EC_SLOTS.subscribeSize;
  return (
    <>
      <div
        style={{
          position: "absolute",
          left: EC_SLOTS.subscribeCx - s / 2,
          top: EC_SLOTS.subscribeCy - s / 2,
          width: s,
          height: s,
          boxSizing: "border-box",
          borderRadius: "50%",
          border: `5px solid ${TOCHI_THEME.textWhite}`,
          backgroundColor: "rgba(10, 16, 26, 0.55)",
          boxShadow: `0 0 ${Math.round(34 * pulse)}px rgba(229, 179, 36, 0.45)`,
          opacity: Math.min(1, e * 1.4),
          transform: `scale(${(0.5 + 0.5 * e) * pulse})`,
        }}
      />
      <div
        style={{
          position: "absolute",
          left: EC_SLOTS.subscribeCx - 220,
          width: 440,
          top: EC_SLOTS.subscribeCy + s / 2 + 18,
          textAlign: "center",
          fontSize: 28,
          fontWeight: TOCHI_THEME.weightBlack,
          color: TOCHI_THEME.textMuted,
          opacity: Math.min(1, e * 1.4),
        }}
      >
        {cfg.channelName}
      </div>
    </>
  );
};

/** Big pill button; `active` flips it to the "done" look to mimic a viewer tapping it. */
const ActionPill: React.FC<{
  kind: "subscribe" | "like";
  label: string;
  hint: string;
  delay: number;
  tapFrame: number;
}> = ({ kind, label, hint, delay, tapFrame }) => {
  const frame = useCurrentFrame();
  const e = useEnter(delay);
  const tapped = frame >= tapFrame;
  const tapScale = interpolate(frame, [tapFrame, tapFrame + 4, tapFrame + 10], [1, 0.93, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const isSub = kind === "subscribe";
  const bg = isSub ? (tapped ? "#3B4656" : "#E0162B") : tapped ? TOCHI_THEME.accentYellow : "#F6F7F9";
  const fg = isSub ? "#FFFFFF" : TOCHI_THEME.inkPrimary;
  const bell = interpolate(frame, [tapFrame + 4, tapFrame + 10, tapFrame + 16, tapFrame + 22, tapFrame + 28], [0, 18, -16, 10, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        gap: 10,
        opacity: Math.min(1, e * 1.4),
        transform: `translateY(${(1 - e) * 40}px)`,
      }}
    >
      <div
        style={{
          display: "flex",
          alignItems: "center",
          gap: 18,
          backgroundColor: bg,
          color: fg,
          borderRadius: 999,
          padding: "18px 46px 18px 36px",
          fontSize: 50,
          fontWeight: TOCHI_THEME.weightBlack,
          boxShadow: "0 12px 30px rgba(0, 0, 0, 0.5)",
          transform: `scale(${tapScale})`,
        }}
      >
        {isSub ? (
          <div style={{ transform: `rotate(${bell}deg)`, transformOrigin: "50% 10%", display: "flex" }}>
            <BellIcon size={56} color={fg} />
          </div>
        ) : (
          <ThumbIcon size={54} color={fg} />
        )}
        {label}
      </div>
      <div style={{ fontSize: 26, fontWeight: TOCHI_THEME.weightBold, color: TOCHI_THEME.textMuted }}>{hint}</div>
    </div>
  );
};

/** Narration / BGM / tap SE of the end card (standalone render; staticFile paths under remotion/public). */
const EndCardSound: React.FC<{ audio: EndCardAudio }> = ({ audio }) => {
  const { durationInFrames } = useVideoConfig();
  const bgmVol = (f: number): number =>
    (audio.bgmVolume ?? 0.16) *
    interpolate(f, [0, 20, durationInFrames - 45, durationInFrames], [0, 1, 1, 0], {
      extrapolateLeft: "clamp",
      extrapolateRight: "clamp",
    });
  return (
    <>
      {audio.bgmSrc ? <Audio src={staticFile(audio.bgmSrc)} volume={bgmVol} loop /> : null}
      {audio.narrationSrc ? (
        <Sequence from={audio.narrationStartFrame ?? 12}>
          <Audio src={staticFile(audio.narrationSrc)} volume={audio.narrationVolume ?? 1} />
        </Sequence>
      ) : null}
      {audio.tapSeSrc
        ? [audio.likeTapFrame, audio.subscribeTapFrame].map((f, i) => (
            <Sequence key={i} from={f}>
              <Audio src={staticFile(audio.tapSeSrc as string)} volume={audio.seVolume ?? 0.5} />
            </Sequence>
          ))
        : null}
    </>
  );
};

export const EndCard: React.FC<{ config?: Partial<EndCardConfig>; audio?: EndCardAudio }> = ({ config, audio }) => {
  const cfg: EndCardConfig = { ...DEFAULT_END_CARD, ...(config ?? {}) };
  const likeTap = audio?.likeTapFrame ?? 78;
  const subTap = audio?.subscribeTapFrame ?? 96;
  const frame = useCurrentFrame();
  const fade = interpolate(frame, [0, 12], [0, 1], { extrapolateRight: "clamp" });
  const head = useEnter(0);
  return (
    <AbsoluteFill
      style={{
        zIndex: 50,
        opacity: fade,
        fontFamily: TOCHI_THEME.displayFontFamily,
        background: `radial-gradient(120% 90% at 50% 38%, ${TOCHI_THEME.oceanGlow} 0%, ${TOCHI_THEME.bgSlate} 45%, ${TOCHI_THEME.bgDeep} 100%)`,
      }}
    >
      {audio ? <EndCardSound audio={audio} /> : null}
      <div
        style={{
          position: "absolute",
          left: 0,
          right: 0,
          top: 54,
          textAlign: "center",
          opacity: Math.min(1, head * 1.4),
          transform: `translateY(${(1 - head) * -24}px)`,
        }}
      >
        <div
          style={{
            width: 72,
            height: 6,
            backgroundColor: TOCHI_THEME.accentYellow,
            borderRadius: 3,
            margin: "0 auto 14px",
          }}
        />
        <div style={{ fontSize: 66, fontWeight: TOCHI_THEME.weightBlack, color: TOCHI_THEME.textWhite, textShadow: TOCHI_THEME.textOutlineDark }}>
          {cfg.headline}
        </div>
      </div>

      <VideoSlot x={EC_SLOTS.leftX} label={cfg.leftSlotLabel} delay={8} />
      <VideoSlot x={EC_SLOTS.rightX} label={cfg.rightSlotLabel} delay={12} />
      <SubscribeSlot cfg={cfg} />

      <div
        style={{
          position: "absolute",
          left: 0,
          right: 0,
          top: 760,
          display: "flex",
          justifyContent: "center",
          gap: 84,
        }}
      >
        <ActionPill kind="like" label={cfg.likeLabel} hint={cfg.likeHint} delay={26} tapFrame={likeTap} />
        <ActionPill kind="subscribe" label={cfg.subscribeLabel} hint={cfg.subscribeHint} delay={34} tapFrame={subTap} />
      </div>

      <div
        style={{
          position: "absolute",
          left: 0,
          right: 0,
          bottom: 52,
          textAlign: "center",
          fontSize: 34,
          fontWeight: TOCHI_THEME.weightBlack,
          color: TOCHI_THEME.accentYellow,
          opacity: interpolate(frame, [44, 60], [0, 1], { extrapolateLeft: "clamp", extrapolateRight: "clamp" }),
        }}
      >
        {cfg.tagline}
      </div>
    </AbsoluteFill>
  );
};
