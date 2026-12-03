/**
 * Japanese quantity parsing for thumbnail stat cards: 「161万人」→ 1610000, 「23.8万人」→ 238000,
 * 「9万4千人」→ 94000, 「1.4倍」→ 1.4. Mirrors `parse_jp_quantities` in src/assets/title_optimizer.py.
 */
const UNITS: Record<string, number> = { 千: 1e3, 万: 1e4, 億: 1e8, 兆: 1e12 };

export const parseJpQuantity = (text: string): number | null => {
  const clean = (text || "")
    .replace(/[０-９．，]/g, (c) => String.fromCharCode(c.charCodeAt(0) - 0xfee0))
    .replace(/,/g, "");
  const m = clean.match(/(\d+(?:\.\d+)?)\s*([千万億兆])?(?:\s*(\d+(?:\.\d+)?)\s*([千]))?/);
  if (!m) return null;
  let value = parseFloat(m[1]) * (m[2] ? UNITS[m[2]] : 1);
  if (m[3] && m[4] && m[2] && UNITS[m[2]] > UNITS[m[4]]) value += parseFloat(m[3]) * UNITS[m[4]];
  return Number.isFinite(value) ? value : null;
};

/**
 * Rank stat cards by their number (largest = ①). The LLM lists cities in story order, which put
 * ① on the smaller city (「① 北九州市 94万人 ② 福岡市 161万人」). When any card has no number the
 * order is kept and no rank circle is drawn (rank 0) — a circled number always means a ranking.
 */
export const rankCardsByValue = <T extends { label: string; value: string }>(
  cards: T[],
): Array<T & { rank: number }> => {
  const parsed = cards.map((c) => ({ card: c, v: parseJpQuantity(c.value) }));
  if (parsed.length < 2 || parsed.some((p) => p.v === null)) return cards.map((c) => ({ ...c, rank: 0 }));
  return [...parsed]
    .sort((a, b) => (b.v as number) - (a.v as number))
    .map((p, i) => ({ ...p.card, rank: i + 1 }));
};
