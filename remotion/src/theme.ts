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

  // Explicit Gothic & Mincho stacks covering Windows and Ubuntu CI (fonts-noto-cjk / fonts-noto-cjk-extra)
  displayFontFamily:
    "'Noto Sans JP', 'Noto Sans CJK JP', 'BIZ UDPGothic', 'BIZ UDGothic', 'Yu Gothic UI', 'Meiryo', sans-serif",
  fontFamily:
    "'Noto Sans JP', 'Noto Sans CJK JP', 'BIZ UDPGothic', 'BIZ UDGothic', 'Yu Gothic UI', 'Meiryo', sans-serif",
  serifFontFamily:
    "'Noto Serif JP', 'Noto Serif CJK JP', 'BIZ UDMincho', 'Yu Mincho', 'Hiragino Mincho ProN', serif",

  // Distinct weight hierarchy (avoid 800 on Linux Fontconfig; use 900/700/500/400)
  weightBlack: 900,
  weightBold: 700,
  weightMedium: 500,
  weightRegular: 400,

  textOutlineDark: "0 2px 6px rgba(10, 15, 24, 0.85)",
  textOutlineStrong:
    "-1.5px -1.5px 0 rgba(10, 16, 26, 0.88), 1.5px -1.5px 0 rgba(10, 16, 26, 0.88), -1.5px 1.5px 0 rgba(10, 16, 26, 0.88), 1.5px 1.5px 0 rgba(10, 16, 26, 0.88), 0 4px 12px rgba(0, 0, 0, 0.72)",
} as const;

export const FONT_SIZES = {
  minCaption: 20, // Minimum floor across all labels, footnotes, citations, and badges
  label: 24,
  callout: 28,
  body: 32,
  subtitle: 40,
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
  bottomReserved: 222, // Clears 2-line 40px subtitle (bottom: 64) + 20px source/credit pills (bottom: 14)
  subtitleBottom: 64,
  creditBottom: 14,
} as const;
