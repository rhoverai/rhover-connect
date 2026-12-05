/**
 * The context-aware suggestion: match a host's short text against the
 * catalog's public labels, in the browser. The text is never sent anywhere.
 * A suggestion is made only for exactly one confident practice area match,
 * so the element stays silent rather than push a lawyer where none is needed.
 */

export interface Item {
  id: string;
  label: string;
  active?: boolean;
}

export interface Suggestion {
  practiceArea: Item;
  jurisdiction: Item | undefined;
}

/** Longest context text read; the rest is ignored. */
export const MAX_CONTEXT = 2000;

const STOP = new Set([
  "and",
  "for",
  "the",
  "with",
  "from",
  "into",
  "over",
  "about",
  "under",
  "other",
  "law",
  "legal",
  "matters",
  "matter",
  "general",
]);

const SUFFIXES = ["ations", "ation", "ings", "ing", "ions", "ion", "ers", "er", "ed", "es", "s", "e"];

/** A crude English stem, the same for a label and the host's text ("registering", "registration" -> "registr"). */
export function stem(word: string): string {
  let w = word;
  for (let pass = 0; pass < 2; pass++) {
    const suffix = SUFFIXES.find((x) => w.endsWith(x) && w.length - x.length >= 4 && !w.endsWith("ss"));
    if (!suffix) break;
    w = w.slice(0, -suffix.length);
  }
  return w;
}

/** Lowercase word stems of at least three letters, without accents or stop words. */
export function words(text: string): string[] {
  return text
    .slice(0, MAX_CONTEXT)
    .normalize("NFKD")
    .replace(/\p{M}/gu, "")
    .toLowerCase()
    .split(/[^a-z0-9]+/)
    .filter((w) => w.length >= 3 && !STOP.has(w))
    .map(stem);
}

/** The label's own words, without a parenthesized note ("United States (federal, USPTO)" -> united, state). */
function labelWords(label: string): string[] {
  return words(label.replace(/\(.*?\)/g, " "));
}

/** Two stems name the same word: equal, or the shorter (at least five letters) begins the longer. */
export function same(a: string, b: string): boolean {
  const [short, long] = a.length <= b.length ? [a, b] : [b, a];
  return short === long || (short.length >= 5 && long.startsWith(short));
}

/** The items whose every label word appears in the text. */
function fullMatches(text: Set<string>, items: readonly Item[]): Item[] {
  const all = [...text];
  return items.filter((item) => {
    const own = labelWords(item.label);
    return own.length > 0 && own.every((w) => all.some((t) => same(w, t)));
  });
}

/**
 * The one practice area (and, when it is equally clear, the one
 * jurisdiction) the text asks about, or null.
 */
export function suggest(
  context: string,
  specialties: readonly Item[],
  jurisdictions: readonly Item[],
): Suggestion | null {
  const text = new Set(words(context));
  if (text.size === 0) return null;
  const areas = fullMatches(
    text,
    specialties.filter((s) => s.active !== false),
  );
  if (areas.length !== 1) return null;
  const places = fullMatches(text, jurisdictions);
  return { practiceArea: areas[0] as Item, jurisdiction: places.length === 1 ? places[0] : undefined };
}

/** "Need help with trademark registration in California?" */
export function question(area: string, place: string | undefined): string {
  // Lowercase a capitalized first word ("Trademark registration"), never an acronym ("US tax").
  const lead = /^[A-Z][a-z]/.test(area) ? area[0]?.toLowerCase() + area.slice(1) : area;
  return place ? `Need help with ${lead} in ${place}?` : `Need help with ${lead}?`;
}
