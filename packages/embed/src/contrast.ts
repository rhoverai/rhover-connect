/** WCAG 2.2 contrast of computed CSS colors. Pure functions, no DOM. */

export type Rgb = readonly [number, number, number];

/**
 * An opaque sRGB color from a computed style (`rgb(r, g, b)`, or `rgba` with
 * alpha 1, in the legacy or the space-separated form). Anything else (a
 * translucent color, a wide-gamut space) cannot be checked: null.
 */
export function parseColor(value: string): Rgb | null {
  const m = /^rgba?\(\s*([\d.]+)[\s,]+([\d.]+)[\s,]+([\d.]+)\s*(?:[,/]\s*([\d.]+)(%?)\s*)?\)$/.exec(value.trim());
  if (!m) return null;
  const alpha = m[4] === undefined ? 1 : Number(m[4]) / (m[5] ? 100 : 1);
  if (alpha < 1) return null;
  const rgb = [Number(m[1]), Number(m[2]), Number(m[3])] as const;
  return rgb.every((c) => Number.isFinite(c) && c >= 0 && c <= 255) ? rgb : null;
}

function channel(c: number): number {
  const s = c / 255;
  return s <= 0.04045 ? s / 12.92 : ((s + 0.055) / 1.055) ** 2.4;
}

export function luminance([r, g, b]: Rgb): number {
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

/** The contrast ratio of two colors, from 1 to 21. */
export function ratio(a: Rgb, b: Rgb): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x) as [number, number];
  return (hi + 0.05) / (lo + 0.05);
}

/** The minimum contrast of text on a button (WCAG 2.2 SC 1.4.3, AA). */
export const MIN_TEXT_CONTRAST = 4.5;

const WHITE: Rgb = [255, 255, 255];
const INK: Rgb = [11, 29, 38];

/** The text color to put on a background: white or Rhover's dark ink, whichever contrasts more. */
export function inkFor(background: Rgb): "light" | "dark" {
  return ratio(background, WHITE) >= ratio(background, INK) ? "light" : "dark";
}

/** Whether text in `text` on `background` meets AA; false when either cannot be read. */
export function readable(text: string, background: string): boolean {
  const t = parseColor(text);
  const b = parseColor(background);
  return t !== null && b !== null && ratio(t, b) >= MIN_TEXT_CONTRAST;
}
