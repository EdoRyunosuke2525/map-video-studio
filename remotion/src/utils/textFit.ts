/**
 * Lightweight, deterministic text-fit helpers for Japanese editorial cards.
 *
 * Remotion renders headless, so we avoid DOM measurement and instead estimate glyph
 * advance widths: CJK / full-width glyphs ≈ 1.0em, ASCII digits/latin ≈ 0.58em,
 * narrow punctuation ≈ 0.35em. The estimate is intentionally slightly conservative
 * so that text sized with it never touches the card edge.
 */

const NARROW_PUNCT = new Set([" ", ".", ",", ":", ";", "'", "\"", "|", "!", "(", ")", "[", "]"]);

export const estimateCharEm = (ch: string): number => {
  const code = ch.codePointAt(0) ?? 0;
  if (NARROW_PUNCT.has(ch)) return 0.35;
  if (code < 0x80) return 0.6;
  // Half-width katakana
  if (code >= 0xff61 && code <= 0xff9f) return 0.55;
  return 1.0;
};

export const estimateTextWidthEm = (text: string): number => {
  let total = 0;
  for (const ch of Array.from(text || "")) {
    total += estimateCharEm(ch);
  }
  return total;
};

/** Characters that must not start a line (Japanese kinsoku shori, simplified). */
const NO_LINE_START = new Set(Array.from("、。，．,.）)」』】〕〉》ー・：；？！?!ぁぃぅぇぉっゃゅょァィゥェォッャュョ%％"));

/**
 * Counters / units that read as one word with the number before them ("4県", "1594年",
 * "700個", "3.7倍"). A line break between the digits and the counter ("…湿地に4 / 県の線")
 * is a classic Japanese typesetting error, so the counter is glued to the digit run.
 */
const COUNTER_CHARS = "県市町村区郡都道府州国人万億兆千百年月日回位倍個分秒時本件台割歳階番号条ヶ箇所軒隻両基頭羽枚冊点度%％";

const TOKEN_RE = new RegExp(
  `[A-Za-z0-9０-９][A-Za-z0-9０-９.,:%％²³_\\-]*[${COUNTER_CHARS}]{0,2}|[\\s\\S]`,
  "gu"
);

/** Split into wrap units; latin/digit runs such as `1,765`, `10km` or `4県` stay unbroken. */
export const tokenizeForWrap = (text: string): string[] => (text || "").match(TOKEN_RE) ?? [];

const isKanji = (ch: string): boolean => /[㐀-鿿豈-﫿々〆ヶ]/u.test(ch);
const isKatakana = (ch: string): boolean => /[゠-ヿｦ-ﾟ]/u.test(ch) && ch !== "・";
const isHiragana = (ch: string): boolean => /[ぁ-ゟ]/u.test(ch);
const isAlnum = (ch: string): boolean => /[A-Za-z0-9０-９.,%％]/u.test(ch);

/**
 * True when a line may break between `a` and `b` without splitting a word.
 *
 * Measured on the Shorts covers: 「九州最大の街 / は？」「密度は大阪 / が1.4倍」「地元反対は俗 / 説！」 —
 * a particle or okurigana opening a line, or a kanji compound cut in two, reads as broken.
 * Good breaks are after a particle / punctuation (hiragana → kanji, katakana, digit).
 */
export const isGoodBreak = (a: string, b: string): boolean => {
  if (!a || !b) return true;
  if (NO_LINE_START.has(b)) return false;
  if (isHiragana(b)) return false; // particle or okurigana attaches to the previous word
  if (isKanji(a) && isKanji(b)) return false;
  if (isKatakana(a) && isKatakana(b)) return false;
  if (isAlnum(a) && (isAlnum(b) || COUNTER_CHARS.includes(b))) return false;
  if (/[「『（(【〔]/u.test(a)) return false; // never end a line on an opening bracket
  return true;
};

/** Latest good break inside `line` (char index), keeping at least `minKeep` chars on the line. */
const lastGoodBreak = (line: string, minKeep: number): number => {
  const chars = Array.from(line);
  for (let j = chars.length - 1; j >= Math.max(1, minKeep); j -= 1) {
    if (isGoodBreak(chars[j - 1], chars[j])) return j;
  }
  return -1;
};

/** Wrap text into lines whose estimated width ≤ maxEm, honouring basic kinsoku rules. */
export const wrapTextByEm = (text: string, maxEm: number): string[] => {
  const tokens = tokenizeForWrap((text || "").replace(/\s+/g, " ").trim());
  const lines: string[] = [];
  let cur = "";
  for (const tok of tokens) {
    const candidate = cur + tok;
    if (cur && estimateTextWidthEm(candidate) > maxEm) {
      const curChars = Array.from(cur);
      const tokHead = Array.from(tok)[0];
      if (tok !== " " && !isGoodBreak(curChars[curChars.length - 1], tokHead)) {
        // Move the break back to the end of the previous phrase (「九州最大の / 街は？」).
        const j = lastGoodBreak(cur, Math.ceil(curChars.length * 0.4));
        if (j > 0) {
          const rest = curChars.slice(j).join("") + tok;
          if (estimateTextWidthEm(rest) <= maxEm) {
            lines.push(curChars.slice(0, j).join("").trimEnd());
            cur = rest;
            continue;
          }
        }
      }
      if (NO_LINE_START.has(tokHead)) {
        // Hang the forbidden-start char on the current line instead of starting a new one.
        lines.push(candidate.trimEnd());
        cur = "";
        continue;
      }
      lines.push(cur.trimEnd());
      cur = tok === " " ? "" : tok;
      // Split a single over-long token (very long number / latin word) by characters.
      while (cur && estimateTextWidthEm(cur) > maxEm && Array.from(cur).length > 1) {
        const chars = Array.from(cur);
        let cut = chars.length - 1;
        while (cut > 1 && estimateTextWidthEm(chars.slice(0, cut).join("")) > maxEm) cut -= 1;
        lines.push(chars.slice(0, cut).join(""));
        cur = chars.slice(cut).join("");
      }
      continue;
    }
    cur = candidate;
  }
  if (cur.trim()) lines.push(cur.trim());
  return lines;
};

const ORPHAN_IGNORE = /[、。，．,.！？!?」』）)…ー・\s]/gu;

/** True for a wrapped last line with ≤ 2 meaningful glyphs (punctuation ignored). */
export const isOrphanLine = (line: string): boolean =>
  Array.from((line || "").replace(ORPHAN_IGNORE, "")).length <= 2;

export interface FitTextOptions {
  maxWidthPx: number;
  maxLines: number;
  maxFontPx: number;
  minFontPx: number;
  /** Extra safety ratio applied to maxWidthPx (default 0.94). */
  safety?: number;
}

export interface FitTextResult {
  fontSize: number;
  lines: string[];
  truncated: boolean;
}

/**
 * Pick the largest font size (between minFontPx and maxFontPx) at which `text`
 * wraps into ≤ maxLines inside maxWidthPx. When even the minimum size overflows,
 * the last line is ellipsized so the card frame is never exceeded.
 */
export const fitTextToBox = (text: string, opts: FitTextOptions): FitTextResult => {
  const safety = opts.safety ?? 0.94;
  const usable = Math.max(1, opts.maxWidthPx * safety);
  const clean = (text || "").trim();
  if (!clean) return { fontSize: opts.maxFontPx, lines: [], truncated: false };

  for (let size = opts.maxFontPx; size >= opts.minFontPx; size -= 1) {
    const lines = wrapTextByEm(clean, usable / size);
    if (lines.length <= opts.maxLines) {
      if (lines.length > 1 && isOrphanLine(lines[lines.length - 1])) {
        // A 1–2 glyph last line ("…集まるの / は、") looks broken; accept a slightly smaller
        // size if it removes the orphan line, otherwise keep this layout.
        for (let s2 = size - 1; s2 >= opts.minFontPx; s2 -= 1) {
          const tighter = wrapTextByEm(clean, usable / s2);
          if (tighter.length < lines.length) return { fontSize: s2, lines: tighter, truncated: false };
        }
      }
      return { fontSize: size, lines, truncated: false };
    }
  }
  const size = opts.minFontPx;
  const maxEm = usable / size;
  const lines = wrapTextByEm(clean, maxEm).slice(0, opts.maxLines);
  let last = lines[lines.length - 1] || "";
  while (last && estimateTextWidthEm(`${last}…`) > maxEm) {
    last = Array.from(last).slice(0, -1).join("");
  }
  lines[lines.length - 1] = `${last}…`;
  return { fontSize: size, lines, truncated: true };
};

