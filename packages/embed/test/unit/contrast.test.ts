import { describe, expect, it } from "vitest";
import { inkFor, MIN_TEXT_CONTRAST, parseColor, type Rgb, ratio, readable } from "../../src/contrast.js";
import { CSS } from "../../src/styles.js";

const hex = (h: string): Rgb => [1, 3, 5].map((i) => Number.parseInt(h.slice(i, i + 2), 16)) as unknown as Rgb;

/** The value of a custom property in one of the theme blocks of the stylesheet. */
function themeColor(theme: "light" | "dark", name: string): Rgb {
  const block =
    theme === "light" ? /\.wrap\{([^}]*)\}/.exec(CSS)?.[1] : /\.wrap\[data-theme=dark\]\{([^}]*)\}/.exec(CSS)?.[1];
  const value = new RegExp(`${name}:(#[0-9a-f]{6})`).exec(block ?? "")?.[1];
  if (!value) throw new Error(`${theme} ${name} missing`);
  return hex(value);
}

describe("parseColor", () => {
  it("reads opaque computed colors only", () => {
    expect(parseColor("rgb(11, 107, 102)")).toEqual([11, 107, 102]);
    expect(parseColor("rgba(1, 2, 3, 1)")).toEqual([1, 2, 3]);
    expect(parseColor("rgb(1 2 3 / 100%)")).toEqual([1, 2, 3]);
    expect(parseColor("rgba(1, 2, 3, 0.5)")).toBeNull();
    expect(parseColor("rgba(0, 0, 0, 0)")).toBeNull();
    expect(parseColor("oklch(0.5 0.1 180)")).toBeNull();
    expect(parseColor("rgb(300, 0, 0)")).toBeNull();
  });
});

describe("ratio", () => {
  it("matches WCAG's reference values", () => {
    expect(ratio([0, 0, 0], [255, 255, 255])).toBeCloseTo(21, 5);
    expect(ratio([255, 255, 255], [255, 255, 255])).toBe(1);
    expect(ratio(hex("#767676"), [255, 255, 255])).toBeCloseTo(4.54, 2);
  });

  it("picks the more readable ink", () => {
    expect(inkFor(hex("#0b6b66"))).toBe("light");
    expect(inkFor(hex("#6fd3c8"))).toBe("dark");
    expect(inkFor(hex("#ffd400"))).toBe("dark");
    expect(readable("rgb(255, 255, 255)", "rgb(255, 255, 0)")).toBe(false);
    expect(readable("rgb(0, 0, 0)", "rgba(0, 0, 0, 0)")).toBe(false);
  });
});

describe("Rhover's own palette", () => {
  for (const theme of ["light", "dark"] as const) {
    it(`meets AA in the ${theme} theme`, () => {
      const c = (name: string) => themeColor(theme, name);
      expect(ratio(c("--_on"), c("--_accent"))).toBeGreaterThanOrEqual(MIN_TEXT_CONTRAST);
      expect(ratio(c("--_text"), c("--_surface"))).toBeGreaterThanOrEqual(MIN_TEXT_CONTRAST);
      expect(ratio(c("--_text"), c("--_field"))).toBeGreaterThanOrEqual(MIN_TEXT_CONTRAST);
      expect(ratio(c("--_danger"), c("--_surface"))).toBeGreaterThanOrEqual(MIN_TEXT_CONTRAST);
      // The mark sits on the host page: white in the light theme, Rhover's dark background in the dark one.
      const page = theme === "light" ? hex("#ffffff") : hex("#0e1a1e");
      expect(ratio(c("--_muted"), page)).toBeGreaterThanOrEqual(MIN_TEXT_CONTRAST);
      expect(ratio(c("--_focus"), c("--_surface"))).toBeGreaterThanOrEqual(3);
      expect(ratio(c("--_control"), c("--_field"))).toBeGreaterThanOrEqual(3);
    });
  }
});
