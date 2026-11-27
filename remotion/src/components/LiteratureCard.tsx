import React from "react";
import { AbsoluteFill, Img, interpolate, spring, staticFile, useCurrentFrame, useVideoConfig } from "remotion";
import { ImageCredit, LiteratureCardData, SourceEntry } from "../types";
import { TOCHI_THEME } from "../theme";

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
          backgroundColor: `rgba(250, 204, 21, ${0.42 * revealRatio})`,
          padding: "2px 6px",
          borderRadius: 4,
          fontWeight: 900,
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
  const highlightReveal = interpolate(frame, [10, Math.min(36, safeDur * 0.5)], [0, 1], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const mode = resolveDisplayStyle(card, imageCredit);
  const categoryLabel = CATEGORY_LABELS[card.source_category ?? "primary_document"] ?? "参考文献";
  const keyPoints = (card.key_points ?? []).filter((k) => k.trim().length > 0).slice(0, 3);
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
      <AbsoluteFill style={{ opacity, fontFamily: TOCHI_THEME.fontFamily, zIndex: 18 }}>
        {imageCredit?.local_path ? (
          <AbsoluteFill style={{ overflow: "hidden" }}>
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
              background: "radial-gradient(circle at 50% 45%, #1E293B 0%, #0F172A 70%, #09101C 100%)",
            }}
          />
        )}

        {/* Top-left masthead card */}
        <div
          style={{
            position: "absolute",
            left: 72,
            top: 56,
            backgroundColor: "rgba(248, 250, 252, 0.94)",
            borderRadius: 14,
            padding: "16px 26px",
            boxShadow: "0 12px 32px rgba(0, 0, 0, 0.45)",
            maxWidth: 680,
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: 10, marginBottom: 4 }}>
            <span
              style={{
                backgroundColor: TOCHI_THEME.bgDeep,
                color: TOCHI_THEME.accentYellow,
                fontSize: 14,
                fontWeight: 900,
                padding: "3px 10px",
                borderRadius: 6,
              }}
            >
              {categoryLabel}
            </span>
            {linkedSource?.source_id ? (
              <span style={{ fontSize: 13, fontWeight: 800, color: "#475569" }}>
                {linkedSource.source_id}
              </span>
            ) : null}
          </div>
          <div style={{ fontSize: 28, fontWeight: 900, color: "#0F172A", lineHeight: 1.3 }}>
            {card.commentary_focus || card.source_title}
          </div>
          <div style={{ fontSize: 17, fontWeight: 600, color: "#475569", marginTop: 4 }}>
            {card.source_title} {card.publication_year ? `（${card.publication_year}）` : ""}
          </div>
        </div>

        {/* Center crisp white quote card */}
        <div
          style={{
            position: "absolute",
            left: "50%",
            top: "50%",
            transform: `translate(-50%, -54%) scale(${0.95 + 0.05 * entrance})`,
            width: 1060,
            maxWidth: "82%",
            backgroundColor: "rgba(255, 255, 255, 0.96)",
            borderRadius: 16,
            padding: "42px 54px",
            boxShadow: "0 24px 64px rgba(0, 0, 0, 0.55)",
          }}
        >
          <div
            style={{
              fontSize: 40,
              fontWeight: 900,
              color: "#0F172A",
              lineHeight: 1.55,
              letterSpacing: "0.01em",
            }}
          >
            「{renderHighlightedQuote(card.excerpt_quote, card.highlight_phrases, highlightReveal)}」
          </div>
          <div
            style={{
              marginTop: 22,
              fontSize: 20,
              fontWeight: 700,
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
              <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
                {keyPoints.map((kp, idx) => (
                  <span
                    key={idx}
                    style={{
                      backgroundColor: "#FEF3C7",
                      border: "1px solid #F59E0B",
                      color: "#78350F",
                      fontSize: 15,
                      fontWeight: 800,
                      padding: "4px 12px",
                      borderRadius: 999,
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
          padding: "56px 96px 140px 96px",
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
            borderRadius: 12,
            boxShadow: "0 24px 70px rgba(0, 0, 0, 0.7)",
            padding: "36px 80px",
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
              borderBottom: "1px solid #CBD5E1",
              paddingBottom: 14,
              fontFamily: TOCHI_THEME.fontFamily,
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: 12 }}>
              <span
                style={{
                  backgroundColor: "#1E293B",
                  color: TOCHI_THEME.accentYellow,
                  fontSize: 14,
                  fontWeight: 800,
                  padding: "4px 12px",
                  borderRadius: 6,
                }}
              >
                {categoryLabel}
              </span>
              <span style={{ fontSize: 20, fontWeight: 800, color: "#1E293B" }}>
                {card.source_title}
              </span>
              <span style={{ fontSize: 16, color: "#475569" }}>{subBib}</span>
            </div>
            {linkedSource?.source_id ? (
              <span style={{ fontSize: 14, fontWeight: 800, color: "#64748B" }}>
                {linkedSource.source_id}
              </span>
            ) : null}
          </div>

          {/* Archival serif excerpt with dashed omission strips between segments */}
          <div
            style={{
              margin: "auto 0",
              padding: "24px 40px",
              fontFamily: TOCHI_THEME.serifFontFamily,
              fontSize: segments.length > 2 ? 32 : 36,
              lineHeight: 1.75,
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
                      margin: "18px auto",
                      width: "82%",
                      backgroundColor: "#E5E7EB",
                      padding: "10px 0",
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
              borderTop: "1px solid #CBD5E1",
              paddingTop: 14,
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              gap: 14,
              fontFamily: TOCHI_THEME.fontFamily,
              flexWrap: "wrap",
            }}
          >
            <div style={{ fontSize: 19, fontWeight: 800, color: "#0F172A" }}>
              解説の焦点：{card.commentary_focus}
            </div>
            <div style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>
              {keyPoints.map((kp, idx) => (
                <span
                  key={idx}
                  style={{
                    backgroundColor: "#FEF3C7",
                    border: "1px solid #D97706",
                    color: "#78350F",
                    fontSize: 15,
                    fontWeight: 700,
                    padding: "4px 12px",
                    borderRadius: 999,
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

  // Default: "highlight_strip" (Ref Image 3: muted charcoal backdrop + yellow-bordered cream quote strip)
  return (
    <AbsoluteFill
      style={{
        background: "radial-gradient(circle at 50% 44%, #7A7D82 0%, #52555A 58%, #34373B 100%)",
        opacity,
        zIndex: 18,
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        padding: "60px 88px 165px 88px",
      }}
    >
      {/* Minimal top document tag */}
      <div
        style={{
          marginBottom: 24,
          display: "flex",
          alignItems: "center",
          gap: 12,
          fontFamily: TOCHI_THEME.fontFamily,
        }}
      >
        <span
          style={{
            backgroundColor: "rgba(15, 23, 42, 0.84)",
            color: TOCHI_THEME.accentYellow,
            fontSize: 15,
            fontWeight: 900,
            padding: "5px 14px",
            borderRadius: 999,
            border: "1px solid rgba(250, 204, 21, 0.45)",
          }}
        >
          {categoryLabel}
        </span>
        <span
          style={{
            color: "#F8FAFC",
            fontSize: 21,
            fontWeight: 800,
            textShadow: "0 2px 8px rgba(0,0,0,0.45)",
          }}
        >
          {card.source_title}
        </span>
        {subBib ? (
          <span style={{ color: "#E2E8F0", fontSize: 17, fontWeight: 600 }}>{subBib}</span>
        ) : null}
      </div>

      {/* Signature yellow-bordered cream excerpt strip */}
      <div
        style={{
          width: "100%",
          maxWidth: 1580,
          backgroundColor: "#FEF3C7",
          border: `4px solid ${TOCHI_THEME.accentYellow}`,
          borderRadius: 10,
          padding: "28px 42px",
          boxShadow: "0 18px 50px rgba(0, 0, 0, 0.45)",
          transform: `scale(${0.96 + 0.04 * entrance})`,
        }}
      >
        <div
          style={{
            fontFamily: TOCHI_THEME.serifFontFamily,
            fontSize: 36,
            lineHeight: 1.72,
            color: "#1E293B",
            fontWeight: 500,
          }}
        >
          {renderHighlightedQuote(card.excerpt_quote, card.highlight_phrases, highlightReveal)}
        </div>
      </div>

      {/* Compact commentary focus & key points chips */}
      {(card.commentary_focus || keyPoints.length > 0) ? (
        <div
          style={{
            marginTop: 22,
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            gap: 12,
            flexWrap: "wrap",
            fontFamily: TOCHI_THEME.fontFamily,
          }}
        >
          {card.commentary_focus ? (
            <div
              style={{
                backgroundColor: "rgba(15, 23, 42, 0.85)",
                color: TOCHI_THEME.textWhite,
                border: "1px solid rgba(248, 250, 252, 0.28)",
                fontSize: 19,
                fontWeight: 700,
                padding: "7px 18px",
                borderRadius: 999,
              }}
            >
              焦点：{card.commentary_focus}
            </div>
          ) : null}
          {keyPoints.map((kp, idx) => (
            <div
              key={idx}
              style={{
                backgroundColor: "rgba(254, 243, 199, 0.92)",
                color: "#78350F",
                fontSize: 17,
                fontWeight: 800,
                padding: "6px 16px",
                borderRadius: 999,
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
