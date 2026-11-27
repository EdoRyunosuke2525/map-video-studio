import React from "react";
import { Img, interpolate, staticFile, useCurrentFrame } from "remotion";
import { DocumentMeta, ImageCredit } from "../types";
import { SAFE_AREA, TOCHI_THEME } from "../theme";

interface DocumentArchiveViewProps {
  credit?: ImageCredit;
  caption: string;
  documentMeta?: DocumentMeta;
  isDocumentMode: boolean;
  assetBase: string;
  durationFrames: number;
}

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
}) => {
  const frame = useCurrentFrame();
  const safeDur = Math.max(durationFrames, 1);
  const scale = interpolate(frame, [0, safeDur], [1.0, 1.07], { extrapolateRight: "clamp" });
  const opacity = interpolate(frame, [0, 12], [0, 1], { extrapolateRight: "clamp" });

  if (!credit || !credit.local_path) return null;

  const docTitle = documentMeta?.title || caption || credit.title;
  const docPub = documentMeta?.publisher || credit.author;
  const docYear = documentMeta?.year || credit.year || "";
  const docTypeLabel = DOC_TYPE_LABELS[documentMeta?.document_type ?? "none"] ?? "一次資料";

  return (
    <div
      style={{
        position: "absolute",
        left: SAFE_AREA.marginX,
        right: SAFE_AREA.marginX,
        top: SAFE_AREA.topHeaderFull,
        bottom: SAFE_AREA.bottomReserved,
        display: "flex",
        gap: 28,
        alignItems: "stretch",
        opacity,
        zIndex: 16,
        fontFamily: TOCHI_THEME.fontFamily,
      }}
    >
      {/* Large visual archival / field photo frame */}
      <div
        style={{
          flex: isDocumentMode ? 1.55 : 1.85,
          borderRadius: 16,
          overflow: "hidden",
          border: isDocumentMode
            ? `3px solid ${TOCHI_THEME.accentYellow}`
            : `3px solid ${TOCHI_THEME.textWhite}`,
          backgroundColor: isDocumentMode ? "#161B22" : TOCHI_THEME.bgDeep,
          boxShadow: "0 22px 60px rgba(0, 0, 0, 0.7)",
          position: "relative",
        }}
      >
        <Img
          src={staticFile(`${assetBase}/${credit.local_path}`)}
          style={{
            width: "100%",
            height: "100%",
            objectFit: isDocumentMode ? "contain" : "cover",
            transform: `scale(${scale})`,
          }}
        />
        <div
          style={{
            position: "absolute",
            left: 0,
            right: 0,
            bottom: 0,
            padding: "16px 24px",
            background: "linear-gradient(transparent, rgba(0, 0, 0, 0.92))",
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
              fontSize: 18,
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
            flex: 0.76,
            backgroundColor: "rgba(11, 22, 34, 0.94)",
            border: "2px solid rgba(148, 163, 184, 0.38)",
            borderRadius: 16,
            padding: "26px 28px",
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
                color: "#0F172A",
                fontSize: 20,
                fontFamily: TOCHI_THEME.displayFontFamily,
                fontWeight: TOCHI_THEME.weightBlack,
                padding: "6px 16px",
                borderRadius: 8,
                marginBottom: 18,
              }}
            >
              {docTypeLabel}
            </div>
            <div
              style={{
                fontSize: 30,
                fontFamily: TOCHI_THEME.displayFontFamily,
                fontWeight: TOCHI_THEME.weightBlack,
                color: TOCHI_THEME.textWhite,
                lineHeight: 1.38,
                marginBottom: 20,
              }}
            >
              {docTitle}
            </div>
            <div style={{ display: "flex", flexDirection: "column", gap: 12, fontSize: 21, fontWeight: TOCHI_THEME.weightMedium }}>
              {docPub ? (
                <div style={{ color: TOCHI_THEME.textMuted }}>
                  <strong style={{ color: TOCHI_THEME.accentCyan, fontWeight: 800 }}>機関・著者:</strong> {docPub}
                </div>
              ) : null}
              {docYear ? (
                <div style={{ color: TOCHI_THEME.textMuted }}>
                  <strong style={{ color: TOCHI_THEME.accentCyan, fontWeight: 800 }}>時期・年次:</strong> {docYear}
                </div>
              ) : null}
              <div style={{ color: TOCHI_THEME.textMuted }}>
                <strong style={{ color: TOCHI_THEME.accentCyan, fontWeight: 800 }}>取得元:</strong> {credit.source_platform}
              </div>
            </div>
          </div>

          <div
            style={{
              borderTop: "1px solid rgba(148, 163, 184, 0.28)",
              paddingTop: 14,
              fontSize: 18,
              fontWeight: TOCHI_THEME.weightMedium,
              color: TOCHI_THEME.textMuted,
              lineHeight: 1.5,
            }}
          >
            ライセンス: {credit.license}
          </div>
        </div>
      ) : null}
    </div>
  );
};
