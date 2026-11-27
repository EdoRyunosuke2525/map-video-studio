export const TOCHI_THEME = {
  bgDeep: "#0B1622",
  bgSlate: "#111C2D",
  oceanBlue: "#15325B",
  oceanGlow: "#1D4ED8",
  landMuted: "#475569",
  landBorder: "#94A3B8",
  lowlandGreen: "#4D7C5B",
  midlandOlive: "#84A94C",
  highlandBrown: "#92400E",
  highlightRed: "#EF4444",
  highlightTerracotta: "#EA580C",
  accentYellow: "#FACC15",
  accentCyan: "#38BDF8",
  textWhite: "#F8FAFC",
  textMuted: "#CBD5E1",
  pillDark: "rgba(9, 16, 28, 0.88)",
  subtitleBg: "rgba(6, 12, 24, 0.86)",
  // Explicit Bold Gothic stack covering Windows (Noto Sans JP / BIZ UDPGothic / Yu Gothic) and Ubuntu CI (fonts-noto-cjk-extra)
  displayFontFamily:
    "'Noto Sans JP', 'Noto Sans CJK JP', 'BIZ UDPGothic', 'BIZ UDGothic', 'Yu Gothic UI', 'Meiryo', sans-serif",
  fontFamily:
    "'Noto Sans JP', 'Noto Sans CJK JP', 'BIZ UDPGothic', 'BIZ UDGothic', 'Yu Gothic UI', 'Meiryo', sans-serif",
  serifFontFamily:
    "'Noto Serif JP', 'Noto Serif CJK JP', 'BIZ UDMincho', 'Yu Mincho', 'Hiragino Mincho ProN', serif",
  weightBlack: 900,
  weightBold: 700,
  weightMedium: 500,
  weightRegular: 400,
  textOutlineDark:
    "0 2px 6px rgba(0, 0, 0, 0.92), 0 0 2px rgba(0, 0, 0, 0.95)",
  textOutlineStrong:
    "-2px -2px 0 rgba(8, 15, 26, 0.9), 2px -2px 0 rgba(8, 15, 26, 0.9), -2px 2px 0 rgba(8, 15, 26, 0.9), 2px 2px 0 rgba(8, 15, 26, 0.9), 0 4px 14px rgba(0, 0, 0, 0.9)",
} as const;

export const SAFE_AREA = {
  width: 1920,
  height: 1080,
  marginX: 56,
  topHeaderCompact: 148,
  topHeaderFull: 222,
  bottomReserved: 214, // Clears 2-line 40px subtitle (bottom: 62) + 19px source/credit pills (bottom: 14)
  subtitleBottom: 62,
  creditBottom: 14,
} as const;
