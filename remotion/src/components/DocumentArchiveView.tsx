import React from "react";
import { Img, interpolate, staticFile, useCurrentFrame } from "remotion";
import { DocumentMeta, ImageCredit } from "../types";
import { FONT_SIZES, SAFE_AREA, TOCHI_THEME } from "../theme";
import { KeyPointCue } from "../utils/keyPoints";
import { fitTextToBox } from "../utils/textFit";

interface DocumentArchiveViewProps {
  credit?: ImageCredit;
  caption: string;
  documentMeta?: DocumentMeta;
  isDocumentMode: boolean;
  assetBase: string;
  durationFrames: number;
  /** Narration-synced key points shown in the bibliographic side card. */
  keyPoints?: KeyPointCue[];
  /** Seed (scene id) that picks the Ken Burns direction so consecutive photos differ. */
  motionSeed?: string;
}

const KEN_BURNS_PATHS: Array<{ from: [number, number]; to: [number, number] }> = [
  { from: [-2.2, 1.2], to: [2.2, -1.0] },
  { from: [2.2, -1.0], to: [-2.0, 1.2] },
  { from: [0, 1.6], to: [0, -1.6] },
  { from: [-1.6, -1.2], to: [1.8, 1.0] },
];

/**
 * Field photos (object-fit: cover) get a slow, visible Ken Burns (zoom 1.06 → 1.15 plus a
 * small pan, direction picked per scene); documents and text-bearing plates stay contained
 * with a gentle zoom so nothing is cropped.
 */
export const kenBurnsTransform = (progress: number, seed: string, contain: boolean): string => {
  const t = Math.min(1, Math.max(0, progress));
  const eased = t * t * (3 - 2 * t);
  if (contain) return `scale(${1 + 0.04 * eased})`;
  let hash = 0;
  for (const ch of seed || "") hash = (hash * 31 + ch.charCodeAt(0)) >>> 0;
  const path = KEN_BURNS_PATHS[hash % KEN_BURNS_PATHS.length];
  const zoomIn = hash % 2 === 0;
  const scale = zoomIn ? 1.06 + 0.09 * eased : 1.15 - 0.09 * eased;
  const x = path.from[0] + (path.to[0] - path.from[0]) * eased;
  const y = path.from[1] + (path.to[1] - path.from[1]) * eased;
  return `scale(${scale.toFixed(4)}) translate(${x.toFixed(3)}%, ${y.toFixed(3)}%)`;
};

const KeyPointList: React.FC<{ cues: KeyPointCue[]; frame: number }> = ({ cues, frame }) => {
  const activeIdx = cues.reduce((acc, cue, idx) => (frame >= cue.revealFrame ? idx : acc), -1);
  return (
    <div style={{ display: "flex", flexDirection: "column", gap: 12 }}>
      <div
        style={{
          fontSize: FONT_SIZES.minCaption,
          fontWeight: TOCHI_THEME.weightBold,
          color: TOCHI_THEME.accentCyan,
          letterSpacing: "0.06em",
        }}
      >
        この資料のポイント
      </div>
      {cues.map((cue, idx) => {
        const t = interpolate(frame, [cue.revealFrame, cue.revealFrame + 10], [0, 1], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
        });
        const active = idx === activeIdx;
        const fit = fitTextToBox(cue.text, { maxWidthPx: 400, maxLines: 2, maxFontPx: 30, minFontPx: 20 });
        return (
          <div
            key={`${cue.text}-${idx}`}
            style={{
              opacity: t,
              transform: `translateX(${(1 - t) * 24}px)`,
              display: "flex",
              alignItems: "center",
              gap: 12,
              padding: "10px 14px",
              borderRadius: 8,
              backgroundColor: active ? "rgba(229, 179, 36, 0.14)" : "rgba(255, 255, 255, 0.04)",
              borderLeft: `5px solid ${active ? TOCHI_THEME.accentYellow : TOCHI_THEME.surfaceBorder}`,
            }}
          >
            <div
              style={{
                fontSize: fit.fontSize,
                lineHeight: 1.25,
                fontFamily: TOCHI_THEME.displayFontFamily,
                fontWeight: TOCHI_THEME.weightBlack,
                color: active ? TOCHI_THEME.accentYellow : TOCHI_THEME.textWhite,
              }}
            >
              {fit.lines.map((line, li) => (
                <div key={li}>{line}</div>
              ))}
            </div>
          </div>
        );
      })}
    </div>
  );
};

const DOC_TYPE_LABELS: Record<string, string> = {
  old_map: "古地図・旧版地形図",
  official_record: "公文書・行政記録",
  statistics_table: "統計資料・調査書",
  historic_photo: "歴史的写真資料",
  architecture: "建築・土木遺産",
  monument: "史跡・記念碑",
  none: "参考資料",
};

export const DocumentArchiveView: React.FC<DocumentArchiveViewProps> = ({
  credit,
  caption,
  documentMeta,
  isDocumentMode,
  assetBase,
  durationFrames,
  keyPoints,
  motionSeed = "",
}) => {
  const frame = useCurrentFrame();
  const safeDur = Math.max(durationFrames, 1);
  const motionProgress = interpolate(frame, [0, safeDur], [0, 1], { extrapolateRight: "clamp" });
  const opacity = interpolate(frame, [0, 10], [0, 1], { extrapolateRight: "clamp" });

  if (!credit || !credit.local_path) return null;

  const docTitle = documentMeta?.title || caption || credit.title;
  const docPub = documentMeta?.publisher || credit.author;
  const docYear = documentMeta?.year || credit.year || "";
  const docTypeLabel = DOC_TYPE_LABELS[documentMeta?.document_type ?? "none"] ?? "一次資料";
  const showImageBadge = Boolean(credit.is_ai_generated || credit.media_kind === "illustration");
  const containImage =
    isDocumentMode ||
    credit.status === "fallback_generated" ||
    credit.media_kind === "illustration" ||
    /\.svg$/i.test(credit.local_path || "");

  return (
    <div
      style={{
        position: "absolute",
        left: SAFE_AREA.marginX,
        right: SAFE_AREA.marginX,
        top: SAFE_AREA.topHeaderCompact,
        bottom: SAFE_AREA.bottomReserved,
        display: "flex",
        gap: 24,
        alignItems: "stretch",
        opacity,
        zIndex: 16,
        fontFamily: TOCHI_THEME.fontFamily,
      }}
    >
      {/* Large visual archival / field photo frame */}
      <div
        style={{
          flex: isDocumentMode ? 1.6 : 1,
          borderRadius: 12,
          overflow: "hidden",
          border: isDocumentMode
            ? `2.5px solid ${TOCHI_THEME.accentYellow}`
            : `2px solid ${TOCHI_THEME.surfaceBorder}`,
          backgroundColor: isDocumentMode ? "#161D26" : TOCHI_THEME.bgDeep,
          boxShadow: "0 16px 40px rgba(0, 0, 0, 0.55)",
          position: "relative",
        }}
      >
        <Img
          src={staticFile(`${assetBase}/${credit.local_path}`)}
          style={{
            width: "100%",
            height: "100%",
            objectFit: containImage ? "contain" : "cover",
            transform: kenBurnsTransform(motionProgress, motionSeed, containImage),
          }}
        />

        {showImageBadge ? (
          <div
            style={{
              position: "absolute",
              top: 16,
              right: 16,
              backgroundColor: TOCHI_THEME.inkPrimary,
              color: TOCHI_THEME.textWhite,
              border: `1.5px solid ${TOCHI_THEME.textWhite}`,
              borderRadius: 8,
              padding: "6px 16px",
              fontFamily: TOCHI_THEME.displayFontFamily,
              fontSize: FONT_SIZES.minCaption,
              fontWeight: TOCHI_THEME.weightBlack,
            }}
          >
            イメージ
          </div>
        ) : null}

        <div
          style={{
            position: "absolute",
            left: 0,
            right: 0,
            bottom: 0,
            padding: "16px 24px",
            background: "linear-gradient(transparent, rgba(16, 24, 36, 0.94))",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "flex-end",
            gap: 14,
          }}
        >
          <div
            style={{
              fontSize: 26,
              fontFamily: TOCHI_THEME.displayFontFamily,
              fontWeight: TOCHI_THEME.weightBlack,
              color: TOCHI_THEME.textWhite,
              textShadow: TOCHI_THEME.textOutlineDark,
            }}
          >
            {caption || credit.title}
          </div>
          <div
            style={{
              fontSize: FONT_SIZES.minCaption,
              fontWeight: TOCHI_THEME.weightMedium,
              color: TOCHI_THEME.accentYellow,
              whiteSpace: "nowrap",
            }}
          >
            {credit.attribution_text}
          </div>
        </div>
      </div>

      {/* Bibliographic metadata sidebar for document_archive */}
      {isDocumentMode ? (
        <div
          style={{
            flex: 0.72,
            backgroundColor: TOCHI_THEME.surfaceCard,
            border: `1.5px solid ${TOCHI_THEME.surfaceBorder}`,
            borderRadius: 12,
            padding: "24px 26px",
            display: "flex",
            flexDirection: "column",
            justifyContent: "space-between",
          }}
        >
          <div>
            <div
              style={{
                display: "inline-block",
                backgroundColor: TOCHI_THEME.accentYellow,
                color: TOCHI_THEME.inkPrimary,
                fontSize: FONT_SIZES.minCaption,
                fontFamily: TOCHI_THEME.displayFontFamily,
                fontWeight: TOCHI_THEME.weightBlack,
                padding: "6px 16px",
                borderRadius: 6,
                marginBottom: 16,
              }}
            >
              {docTypeLabel}
            </div>
            <div
              style={{
                fontSize: 28,
                fontFamily: TOCHI_THEME.displayFontFamily,
                fontWeight: TOCHI_THEME.weightBlack,
                color: TOCHI_THEME.textWhite,
                lineHeight: 1.38,
                marginBottom: 18,
              }}
            >
              {docTitle}
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 12, fontSize: FONT_SIZES.minCaption, fontWeight: TOCHI_THEME.weightMedium }}>
              {docPub ? (
                <div style={{ color: TOCHI_THEME.textMuted }}>
                  <strong style={{ color: TOCHI_THEME.accentCyan, fontWeight: TOCHI_THEME.weightBold }}>機関・著者:</strong> {docPub}
                </div>
              ) : null}
              {docYear ? (
                <div style={{ color: TOCHI_THEME.textMuted }}>
                  <strong style={{ color: TOCHI_THEME.accentCyan, fontWeight: TOCHI_THEME.weightBold }}>時期・年次:</strong> {docYear}
                </div>
              ) : null}
              <div style={{ color: TOCHI_THEME.textMuted }}>
                <strong style={{ color: TOCHI_THEME.accentCyan, fontWeight: TOCHI_THEME.weightBold }}>取得元:</strong> {credit.source_platform}
              </div>
            </div>
          </div>

          {keyPoints && keyPoints.length ? (
            <div style={{ flex: 1, minHeight: 0, overflow: "hidden", display: "flex", alignItems: "center", padding: "18px 0" }}>
              <KeyPointList cues={keyPoints} frame={frame} />
            </div>
          ) : null}

          <div
            style={{
              borderTop: `1px solid ${TOCHI_THEME.surfaceBorder}`,
              paddingTop: 14,
              fontSize: FONT_SIZES.minCaption,
              fontWeight: TOCHI_THEME.weightMedium,
              color: TOCHI_THEME.textMuted,
              lineHeight: 1.45,
            }}
          >
            ライセンス: {credit.license}
          </div>
        </div>
      ) : null}
    </div>
  );
};
