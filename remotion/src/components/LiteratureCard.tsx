import React from "react";
import { AbsoluteFill, Img, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { ImageCredit, LiteratureCardData, SourceEntry } from "../types";
import { FONT_SIZES, SAFE_AREA, TOCHI_THEME } from "../theme";

export interface LiteratureCardProps {
  card?: LiteratureCardData;
  imageCredit?: ImageCredit;
  linkedSource?: SourceEntry;
  assetBase: string;
  durationFrames: number;
}

const CATEGORY_LABELS: Record<string, string> = {
  primary_document: "一次史料",
  local_history: "郷土資料・自治体史",
  statistics: "公的統計資料",
  academic_paper: "研究論文・調査報告",
  historical_map: "古地図・絵図",
  official_record: "公文書・行政記録",
  other: "参考文献",
};

function renderHighlightedQuote(
  text: string,
  phrases: string[] | undefined,
  revealRatio: number
): React.ReactNode {
  const valid = (phrases ?? []).map((p) => p.trim()).filter((p) => p.length > 0);
  if (valid.length === 0) {
    return text;
  }
  const escaped = valid.map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, "\\$&"));
  const regex = new RegExp(`(${escaped.join("|")})`, "g");
  const parts = text.split(regex);
  return parts.map((part, idx) => {
    const isHit = valid.includes(part);
    if (!isHit) return <React.Fragment key={idx}>{part}</React.Fragment>;
    return (
      <span
        key={idx}
        style={{
          backgroundColor: `rgba(229, 179, 36, ${0.38 * revealRatio})`,
          padding: "2px 8px",
          borderRadius: 4,
          fontFamily: TOCHI_THEME.displayFontFamily,
          fontWeight: TOCHI_THEME.weightBlack,
          boxDecorationBreak: "clone",
          WebkitBoxDecorationBreak: "clone",
        }}
      >
        {part}
      </span>
    );
  });
}

function resolveDisplayStyle(
  card: LiteratureCardData,
  imageCredit?: ImageCredit
): "highlight_strip" | "paper_excerpt" | "quote_card" {
  if (card.display_style) return card.display_style;
  if (imageCredit?.local_path) return "quote_card";
  if (
    card.excerpt_quote.includes("\n") ||
    card.excerpt_quote.includes("---") ||
    card.excerpt_quote.includes("……")
  ) {
    return "paper_excerpt";
  }
  return "highlight_strip";
}

export const LiteratureCard: React.FC<LiteratureCardProps> = ({
  card,
  imageCredit,
  linkedSource,
  assetBase,
  durationFrames,
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  if (!card || !card.excerpt_quote) return null;

  const safeDur = Math.max(durationFrames, 1);
  const entrance = spring({ frame, fps, config: { damping: 18, stiffness: 100 } });
  const opacity = interpolate(frame, [0, 10], [0, 1], { extrapolateRight: "clamp" });
  // Spread highlight emphasis across the first 60% of the scene + subtle continuous drift so the card never feels frozen.
  const highlightReveal = interpolate(frame, [12, Math.min(Math.max(48, safeDur * 0.55), safeDur)], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  const cardDriftScale = interpolate(frame, [0, safeDur], [1.0, 1.018], { extrapolateRight: "clamp" });
  const isVerbatim = Boolean(card.is_verbatim);
  const excerptBadgeLabel = isVerbatim ? "資料抜粋" : "資料の要点";

  const mode = resolveDisplayStyle(card, imageCredit);
  const categoryLabel = CATEGORY_LABELS[card.source_category ?? "primary_document"] ?? "参考文献";
  const keyPoints = (card.key_points ?? []).filter((k) => k.trim().length > 0).slice(0, 2);
  const subBib = [
    card.author_or_institution,
    card.publication_year ? `（${card.publication_year}）` : "",
    card.page_or_section || "",
  ]
    .filter(Boolean)
    .join(" ");

  if (mode === "quote_card") {
    const bgZoom = interpolate(frame, [0, safeDur], [1.0, 1.06], { extrapolateRight: "clamp" });
    return (
      <AbsoluteFill
        style={{
          opacity,
          fontFamily: TOCHI_THEME.fontFamily,
          zIndex: 18,
          display: "flex",
          flexDirection: "column",
          justifyContent: "space-between",
          padding: `40px 72px ${SAFE_AREA.bottomReserved + 4}px 72px`,
          gap: 24,
        }}
      >
        {imageCredit?.local_path ? (
          <AbsoluteFill style={{ overflow: "hidden", zIndex: -1 }}>
            <Img
              src={staticFile(`${assetBase}/${imageCredit.local_path}`)}
              style={{
                width: "100%",
                height: "100%",
                objectFit: "cover",
                transform: `scale(${bgZoom})`,
                filter: "brightness(0.42) saturate(0.78)",
              }}
            />
          </AbsoluteFill>
        ) : (
          <AbsoluteFill
            style={{
              zIndex: -1,
              background: "radial-gradient(circle at 50% 45%, #1E293B 0%, #0F172A 70%, #09101C 100%)",
            }}
          />
        )}

        {/* Top-left masthead card inside flex flow so it never overlaps quote card */}
        <div
          style={{
            alignSelf: "flex-start",
            backgroundColor: "rgba(248, 250, 252, 0.96)",
            borderRadius: 14,
            padding: "18px 28px",
            boxShadow: "0 12px 32px rgba(0, 0, 0, 0.45)",
            maxWidth: 960,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 6 }}>
            <span
              style={{
                backgroundColor: TOCHI_THEME.bgDeep,
                color: TOCHI_THEME.accentYellow,
                fontSize: FONT_SIZES.minCaption,
                fontFamily: TOCHI_THEME.displayFontFamily,
                fontWeight: TOCHI_THEME.weightBlack,
                padding: "4px 14px",
                borderRadius: 6,
              }}
            >
              {categoryLabel}
            </span>
            <span
              style={{
                backgroundColor: isVerbatim ? "#DBEAFE" : "#FEF3C7",
                color: TOCHI_THEME.inkPrimary,
                fontSize: FONT_SIZES.minCaption,
                fontFamily: TOCHI_THEME.displayFontFamily,
                fontWeight: TOCHI_THEME.weightBold,
                padding: "4px 12px",
                borderRadius: 6,
              }}
            >
              {excerptBadgeLabel}
            </span>
            {linkedSource?.source_id ? (
              <span style={{ fontSize: FONT_SIZES.minCaption, fontWeight: TOCHI_THEME.weightBold, color: TOCHI_THEME.inkSecondary }}>
                {linkedSource.source_id}
              </span>
            ) : null}
          </div>
          <div
            style={{
              fontSize: 32,
              fontFamily: TOCHI_THEME.displayFontFamily,
              fontWeight: TOCHI_THEME.weightBlack,
              color: "#0F172A",
              lineHeight: 1.3,
            }}
          >
            {card.commentary_focus || card.source_title}
          </div>
          <div
            style={{
              fontSize: FONT_SIZES.minCaption,
              fontWeight: TOCHI_THEME.weightMedium,
              color: "#475569",
              marginTop: 4,
            }}
          >
            {card.source_title} {card.publication_year ? `（${card.publication_year}）` : ""}
          </div>
        </div>

        {/* Center crisp white quote / summary card */}
        <div
          style={{
            margin: "auto 0",
            alignSelf: "center",
            transform: `scale(${(0.95 + 0.05 * entrance) * cardDriftScale})`,
            width: 1340,
            maxWidth: "92%",
            backgroundColor: "rgba(255, 255, 255, 0.97)",
            borderRadius: 18,
            padding: "36px 54px",
            boxShadow: "0 24px 64px rgba(0, 0, 0, 0.55)",
          }}
        >
          <div
            style={{
              fontFamily: TOCHI_THEME.serifFontFamily,
              fontSize: 42,
              fontWeight: TOCHI_THEME.weightMedium,
              color: "#0F172A",
              lineHeight: 1.58,
              letterSpacing: "0.01em",
            }}
          >
            {isVerbatim ? "「" : ""}
            {renderHighlightedQuote(card.excerpt_quote, card.highlight_phrases, highlightReveal)}
            {isVerbatim ? "」" : ""}
          </div>
          <div
            style={{
              marginTop: 22,
              fontSize: 22,
              fontWeight: TOCHI_THEME.weightMedium,
              color: "#475569",
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              gap: 16,
              flexWrap: "wrap",
            }}
          >
            <span>
              {card.source_title}（{subBib}）
            </span>
            {keyPoints.length > 0 ? (
              <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
                {keyPoints.map((kp, idx) => (
                  <span
                    key={idx}
                    style={{
                      backgroundColor: "#FDF3D7",
                      border: `1.5px solid ${TOCHI_THEME.accentYellow}`,
                      color: TOCHI_THEME.inkPrimary,
                      fontSize: FONT_SIZES.minCaption,
                      fontFamily: TOCHI_THEME.displayFontFamily,
                      fontWeight: TOCHI_THEME.weightBlack,
                      padding: "5px 14px",
                      borderRadius: 8,
                    }}
                  >
                    {kp}
                  </span>
                ))}
              </div>
            ) : null}
          </div>
        </div>
      </AbsoluteFill>
    );
  }

  if (mode === "paper_excerpt") {
    const rawSegments = card.excerpt_quote
      .split(/\n+|---/)
      .map((s) => s.trim())
      .filter(Boolean);
    const segments = rawSegments.length > 0 ? rawSegments : [card.excerpt_quote];

    return (
      <AbsoluteFill
        style={{
          backgroundColor: "#14181D",
          padding: `44px 80px ${SAFE_AREA.bottomReserved}px 80px`,
          opacity,
          zIndex: 18,
          display: "flex",
          flexDirection: "column",
        }}
      >
        <div
          style={{
            flex: 1,
            background: "radial-gradient(circle at 50% 45%, #FFFFFF 0%, #F1F2F4 76%, #E2E4E8 100%)",
            borderRadius: 14,
            boxShadow: "0 24px 70px rgba(0, 0, 0, 0.7)",
            padding: "32px 68px",
            display: "flex",
            flexDirection: "column",
            justifyContent: "space-between",
            position: "relative",
          }}
        >
          {/* Subtle top bibliographic bar */}
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              borderBottom: "1.5px solid #CBD5E1",
              paddingBottom: 14,
              fontFamily: TOCHI_THEME.fontFamily,
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 14, flexWrap: "wrap" }}>
              <span
                style={{
                  backgroundColor: TOCHI_THEME.inkPrimary,
                  color: TOCHI_THEME.accentYellow,
                  fontSize: FONT_SIZES.minCaption,
                  fontFamily: TOCHI_THEME.displayFontFamily,
                  fontWeight: TOCHI_THEME.weightBlack,
                  padding: "5px 14px",
                  borderRadius: 6,
                }}
              >
                {categoryLabel}
              </span>
              <span
                style={{
                  fontSize: 26,
                  fontFamily: TOCHI_THEME.displayFontFamily,
                  fontWeight: TOCHI_THEME.weightBlack,
                  color: TOCHI_THEME.inkPrimary,
                }}
              >
                {card.source_title}
              </span>
              <span style={{ fontSize: FONT_SIZES.minCaption, fontWeight: TOCHI_THEME.weightMedium, color: TOCHI_THEME.inkSecondary }}>
                {subBib}
              </span>
            </div>
            {linkedSource?.source_id ? (
              <span style={{ fontSize: FONT_SIZES.minCaption, fontWeight: TOCHI_THEME.weightBold, color: TOCHI_THEME.inkMuted }}>
                {linkedSource.source_id}
              </span>
            ) : null}
          </div>

          {/* Archival serif excerpt with dashed omission strips between segments */}
          <div
            style={{
              margin: "auto 0",
              padding: "18px 28px",
              fontFamily: TOCHI_THEME.serifFontFamily,
              fontSize: segments.length > 2 ? 36 : 40,
              fontWeight: TOCHI_THEME.weightMedium,
              lineHeight: 1.7,
              color: "#111827",
              textAlign: "center",
            }}
          >
            {segments.map((seg, i) => (
              <React.Fragment key={i}>
                <div>{renderHighlightedQuote(seg, card.highlight_phrases, highlightReveal)}</div>
                {i < segments.length - 1 ? (
                  <div
                    style={{
                      margin: "16px auto",
                      width: "82%",
                      backgroundColor: "#E5E7EB",
                      padding: "9px 0",
                      borderRadius: 4,
                    }}
                  >
                    <div
                      style={{
                        borderTop: "3px dashed #6B7280",
                        width: "96%",
                        margin: "0 auto",
                      }}
                    />
                  </div>
                ) : null}
              </React.Fragment>
            ))}
          </div>

          {/* Bottom commentary focus & key points */}
          <div
            style={{
              borderTop: "1.5px solid #CBD5E1",
              paddingTop: 14,
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              gap: 14,
              fontFamily: TOCHI_THEME.displayFontFamily,
              flexWrap: "wrap",
            }}
          >
            <div style={{ fontSize: 24, fontWeight: TOCHI_THEME.weightBlack, color: "#0F172A" }}>
              解説の焦点：{card.commentary_focus}
            </div>
            <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
              {keyPoints.map((kp, idx) => (
                <span
                  key={idx}
                  style={{
                    backgroundColor: "#FDF3D7",
                    border: `1.5px solid ${TOCHI_THEME.accentYellow}`,
                    color: TOCHI_THEME.inkPrimary,
                    fontSize: FONT_SIZES.minCaption,
                    fontWeight: TOCHI_THEME.weightBlack,
                    padding: "5px 14px",
                    borderRadius: 8,
                  }}
                >
                  {kp}
                </span>
              ))}
            </div>
          </div>
        </div>
      </AbsoluteFill>
    );
  }

  // Default: "highlight_strip"
  return (
    <AbsoluteFill
      style={{
        backgroundColor: TOCHI_THEME.paperBg,
        opacity,
        zIndex: 18,
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        padding: `52px 80px ${SAFE_AREA.bottomReserved + 4}px 80px`,
      }}
    >
      {/* Top document tag */}
      <div
        style={{
          marginBottom: 24,
          display: "flex",
          alignItems: "center",
          gap: 14,
          flexWrap: "wrap",
          justifyContent: "center",
          fontFamily: TOCHI_THEME.fontFamily,
        }}
      >
        <span
          style={{
            backgroundColor: TOCHI_THEME.inkPrimary,
            color: TOCHI_THEME.accentYellow,
            fontSize: FONT_SIZES.minCaption,
            fontFamily: TOCHI_THEME.displayFontFamily,
            fontWeight: TOCHI_THEME.weightBlack,
            padding: "6px 16px",
            borderRadius: 8,
          }}
        >
          {categoryLabel}・{excerptBadgeLabel}
        </span>
        <span
          style={{
            color: TOCHI_THEME.inkPrimary,
            fontSize: 28,
            fontFamily: TOCHI_THEME.displayFontFamily,
            fontWeight: TOCHI_THEME.weightBlack,
          }}
        >
          {card.source_title}
        </span>
        {subBib ? (
          <span style={{ color: TOCHI_THEME.inkSecondary, fontSize: FONT_SIZES.minCaption, fontWeight: TOCHI_THEME.weightMedium }}>
            {subBib}
          </span>
        ) : null}
      </div>

      {/* Editorial cream excerpt strip */}
      <div
        style={{
          width: "100%",
          maxWidth: 1620,
          backgroundColor: TOCHI_THEME.paperSurface,
          border: `2px solid ${TOCHI_THEME.paperBorder}`,
          borderLeft: `10px solid ${TOCHI_THEME.accentYellow}`,
          borderRadius: 10,
          padding: "34px 48px",
          boxShadow: "0 14px 36px rgba(22, 32, 44, 0.12)",
          transform: `scale(${(0.96 + 0.04 * entrance) * cardDriftScale})`,
        }}
      >
        <div
          style={{
            fontFamily: TOCHI_THEME.serifFontFamily,
            fontSize: 40,
            lineHeight: 1.72,
            color: TOCHI_THEME.inkPrimary,
            fontWeight: TOCHI_THEME.weightMedium,
          }}
        >
          {renderHighlightedQuote(card.excerpt_quote, card.highlight_phrases, highlightReveal)}
        </div>
      </div>

      {/* Commentary focus & key points chips */}
      {(card.commentary_focus || keyPoints.length > 0) ? (
        <div
          style={{
            marginTop: 24,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            gap: 14,
            flexWrap: "wrap",
            fontFamily: TOCHI_THEME.displayFontFamily,
          }}
        >
          {card.commentary_focus ? (
            <div
              style={{
                backgroundColor: TOCHI_THEME.inkPrimary,
                color: TOCHI_THEME.textWhite,
                fontSize: 23,
                fontWeight: TOCHI_THEME.weightBlack,
                padding: "8px 22px",
                borderRadius: 8,
              }}
            >
              焦点：{card.commentary_focus}
            </div>
          ) : null}
          {keyPoints.map((kp, idx) => (
            <div
              key={idx}
              style={{
                backgroundColor: "#FDF3D7",
                border: `1.5px solid ${TOCHI_THEME.accentYellow}`,
                color: TOCHI_THEME.inkPrimary,
                fontSize: FONT_SIZES.minCaption,
                fontWeight: TOCHI_THEME.weightBlack,
                padding: "7px 18px",
                borderRadius: 8,
              }}
            >
              {kp}
            </div>
          ))}
        </div>
      ) : null}
    </AbsoluteFill>
  );
};

export const SourceQuoteView = LiteratureCard;
