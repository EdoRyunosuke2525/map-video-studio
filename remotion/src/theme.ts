export const TOCHI_THEME = {
  // Editorial dark documentary surfaces (maps, aerials, 3D Earth, subtitles)
  bgDeep: "#101824",
  bgSlate: "#182334",
  surfaceCard: "rgba(18, 28, 42, 0.92)",
  surfaceBorder: "rgba(226, 232, 240, 0.24)",
  oceanBlue: "#1A3352",
  oceanGlow: "#223F63",
  landMuted: "#4B5868",
  landBorder: "#94A3B8",
  lowlandGreen: "#4A7459",
  midlandOlive: "#879E53",
  highlandBrown: "#8A532E",

  // Editorial book & diagram paper surfaces (charts, timelines, quotes, illustrations)
  paperBg: "#F5F3EE",
  paperSurface: "#FCFBF8",
  paperBorder: "#CBD2D9",
  inkPrimary: "#16202C",
  inkSecondary: "#475569",
  inkMuted: "#64748B",

  // Restricted semantic accents (target area, turning point, key numbers only)
  highlightRed: "#C83E37",
  highlightTerracotta: "#C85A28",
  accentYellow: "#E5B324",
  accentBlue: "#2B5F8F",
  accentCyan: "#4F9EC4",

  textWhite: "#F6F7F9",
  textMuted: "#CBD5E1",
  pillDark: "rgba(16, 24, 36, 0.90)",
  subtitleBg: "rgba(14, 21, 32, 0.88)",

  // Pop & high-legibility Japanese typography stacks (bundled via @fontsource + system fallbacks)
  // Prefer wide-counter Noto Sans JP / M PLUS Rounded 1c Black over Dela Gothic One so dense kanji never crushes inside strokes
  thumbnailFontFamily:
    "'Noto Sans JP', 'M PLUS Rounded 1c', 'Zen Maru Gothic', 'Noto Sans CJK JP', sans-serif",
  displayFontFamily:
    "'M PLUS Rounded 1c', 'Zen Maru Gothic', 'Noto Sans JP', 'Noto Sans CJK JP', 'BIZ UDPGothic', sans-serif",
  subtitleFontFamily:
    "'M PLUS Rounded 1c', 'Zen Maru Gothic', 'Noto Sans JP', 'Noto Sans CJK JP', sans-serif",
  fontFamily:
    "'Noto Sans JP', 'Noto Sans CJK JP', 'BIZ UDPGothic', 'Yu Gothic UI', sans-serif",
  serifFontFamily:
    "'Noto Serif JP', 'Noto Serif CJK JP', 'BIZ UDMincho', 'Yu Mincho', 'Hiragino Mincho ProN', serif",

  // Distinct weight hierarchy
  weightBlack: 900,
  weightExtraBold: 800,
  weightBold: 700,
  weightMedium: 500,
  weightRegular: 400,

  textOutlineDark: "0 2px 6px rgba(10, 15, 24, 0.85)",
  textOutlineStrong:
    "-1.5px -1.5px 0 rgba(10, 16, 26, 0.88), 1.5px -1.5px 0 rgba(10, 16, 26, 0.88), -1.5px 1.5px 0 rgba(10, 16, 26, 0.88), 1.5px 1.5px 0 rgba(10, 16, 26, 0.88), 0 4px 12px rgba(0, 0, 0, 0.72)",
  subtitleStrokeShadow:
    "0 4px 14px rgba(0, 0, 0, 0.78), 0 2px 4px rgba(0, 0, 0, 0.92)",
} as const;

/**
 * Unified broadcast-documentary design system tokens for map overlays, cards, lines, and pins.
 * Enforces consistent margins, corner radii, shadows, and line casings across all map views.
 */
export const MAP_THEME = {
  cardDarkBg: "rgba(24, 38, 56, 0.94)",
  cardTitleBg: "rgba(30, 46, 66, 0.92)",
  cardBorder: "rgba(226, 232, 240, 0.22)",
  cardRadius: 8,
  cardShadow: "0 10px 26px rgba(8, 15, 26, 0.42)",
  accentBarWidth: 6,
  accentOrange: "#F59E0B",
  accentGoldText: "#FCD34D",
  accentCyanBar: "#38BDF8",
  eyebrowGold: "#D8C38A",

  // Pattern 1: Coastline / Region Glow
  coastGlowOuter: "#F59E0B",
  coastGlowMid: "#FBBF24",
  coastGlowCore: "#FEF08A",
  coastCasing: "#3B1D05",

  // Pattern 2: Strategic Vector Compare
  coralFill: "rgba(242, 139, 130, 0.12)",
  coralGlow: "rgba(242, 139, 130, 0.40)",
  coralStroke: "#F29B93",
  vectorArrowRed: "#DC3B24",
  vectorArrowHalo: "#FFFFFF",

  // Pattern 3: Shaded Relief Hydrology
  riverOuterBlue: "#1D5B96",
  riverCoreBlue: "#45B8F5",
  riverFlowShimmer: "#D6F4FF",
  tributaryWhite: "rgba(255, 255, 255, 0.76)",
  diversionFill: "#F5A623",
  diversionStroke: "#7C4A03",

  // Pattern 4: Choropleth Ranking Map
  choroplethBgTop: "#9CC5E8",
  choroplethBgBottom: "#7AAAD6",
  choroplethGrid: "rgba(255, 255, 255, 0.16)",
  choroplethRamp: [
    "#F6D8AE",
    "#F2B880",
    "#EB9454",
    "#DF6B38",
    "#C94628",
    "#9E2A1B",
  ] as readonly string[],
  choroplethMissing: "#F6E3C5",
  choroplethBorder: "rgba(255, 255, 255, 0.75)",

  // Pattern 5: Night Lights & Urban Population Radiance
  nightBgDeep: "#04070E",
  nightBorderSubtle: "rgba(222, 184, 102, 0.34)",
  nightHighlightOuter: "#F59E0B",
  nightHighlightCore: "#FDE68A",
  nightHighlightFill: "rgba(245, 158, 11, 0.11)",
  nightCardBg: "rgba(11, 18, 32, 0.90)",
  nightCardBorder: "rgba(251, 191, 36, 0.38)",

  // Unified markers & leader lines
  markerPinOuter: "#16202C",
  markerPinInner: "#FFFFFF",
  markerPinAccent: "#F59E0B",
  leaderLineCasing: "rgba(10, 18, 30, 0.72)",
  leaderLineStroke: "#FFFFFF",
} as const;

// Measured audience of the hit run (docs/hit_analysis.md): TV 40.9 % + phone 32.8 % of watch
// time and 71 % with captions off — the burned-in subtitle IS the caption, and chart values /
// credits must survive a phone screen and a 3 m TV distance. Floor 22 px (was 20), subtitle 48 px
// (was 42). Components use these tokens instead of literal sizes.
export const FONT_SIZES = {
  minCaption: 22, // Minimum floor across all labels, footnotes, citations, chart values and badges
  label: 24,
  callout: 28,
  body: 32,
  subtitle: 48,
  headline: 44,
  heroStat: 52,
  chapterTitle: 72,
} as const;

export const SAFE_AREA = {
  width: 1920,
  height: 1080,
  marginX: 56,
  topHeaderCompact: 128,
  topHeaderFull: 208,
  bottomReserved: 236, // Clears 2-line 48px subtitle (bottom: 62) + 22px source/credit pills (bottom: 14)
  subtitleBottom: 62,
  creditBottom: 14,
} as const;
