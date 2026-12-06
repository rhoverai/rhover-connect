// Accessibility (WCAG 2.2 AA with axe, keyboard, the screen reader's tree),
// branding within bounds, contrast in both themes, reduced motion, forced
// colors and small screens.
import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import {
  ctx,
  expect,
  fault,
  madePage,
  openShadowRoots,
  SCRIPT_TAG,
  shadowStyle,
  shadowText,
  test,
} from "./fixtures.js";
import { hostPolicy } from "./harness.mjs";

const PAGES = [
  "html/partner.html",
  "html/help-picker.html",
  "html/suggest.html",
  "html/lawyer-site.html",
  "html/firm-site.html",
  "react/index.html",
];
const WCAG = ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22a", "wcag22aa"];

test.beforeEach(async ({ page }) => {
  await openShadowRoots(page);
});

async function ready(page: Page, path: string): Promise<void> {
  await page.goto(`${ctx.host}/${path}`);
  await expect(page.getByRole("button").first()).toBeVisible();
  if (path.includes("picker") || path.includes("react")) {
    await expect(page.getByRole("combobox").first()).toBeEnabled();
  }
}

/** WCAG 2 relative luminance of a computed `rgb(...)` color. */
function luminance(color: string): number {
  const [r = 0, g = 0, b = 0] = (color.match(/[\d.]+/g) ?? []).slice(0, 3).map((v) => {
    const c = Number(v) / 255;
    return c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
  });
  return 0.2126 * r + 0.7152 * g + 0.0722 * b;
}

function contrast(a: string, b: string): number {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x) as [number, number];
  return (hi + 0.05) / (lo + 0.05);
}

async function axe(page: Page): Promise<string[]> {
  const result = await new AxeBuilder({ page }).withTags(WCAG).analyze();
  return result.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(", ")}`);
}

for (const scheme of ["light", "dark"] as const) {
  for (const path of PAGES) {
    test(`axe finds no WCAG 2.2 AA violation on ${path} (${scheme})`, async ({ page }) => {
      await page.emulateMedia({ colorScheme: scheme });
      await ready(page, path);
      expect(await axe(page)).toEqual([]);
    });
  }

  test(`axe finds no violation in the error state (${scheme})`, async ({ page }) => {
    await fault(ctx.sandbox, "handoffs", {
      status: 429,
      body: { ok: false, error: { code: "rate_limited", reason: "embed_rate_limited", recovery: "Wait." } },
      headers: { "Retry-After": "30" },
    });
    await page.emulateMedia({ colorScheme: scheme });
    await ready(page, "html/partner.html");
    await page.getByRole("button").click();
    await expect.poll(() => shadowText(page, "rhover-button", ".status")).toContain("Too many requests");
    expect(await axe(page)).toEqual([]);
  });
}

for (const scheme of ["light", "dark"] as const) {
  test(`the screen reader hears a named button, its new-tab note and announced errors (${scheme})`, async ({
    page,
  }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await ready(page, "html/help-picker.html");
    const cdp = await page.context().newCDPSession(page);
    const { nodes } = (await cdp.send("Accessibility.getFullAXTree")) as {
      nodes: {
        role?: { value: string };
        name?: { value: string };
        description?: { value: string };
        ignored: boolean;
      }[];
    };
    const visible = nodes.filter((n) => !n.ignored);
    const button = visible.find((n) => n.role?.value === "button");
    expect(button?.name?.value).toBe("Continue on Rhover");
    expect(button?.description?.value).toBe("Opens Rhover in a new tab");
    const combos = visible.filter((n) => n.role?.value === "combobox").map((n) => n.name?.value);
    expect(combos).toEqual(["What do you need help with?", "Where? (optional)"]);
    // Nothing is announced as invalid before the person tries to continue.
    await expect(page.getByRole("combobox", { name: "What do you need help with?" })).not.toHaveAttribute(
      "aria-invalid",
      "true",
    );
    expect(
      await page
        .getByRole("combobox")
        .first()
        .evaluate((e) => (e as HTMLSelectElement).validity.valid),
    ).toBe(true);
    expect(visible.some((n) => n.role?.value === "status")).toBe(true);
    expect(visible.some((n) => n.role?.value === "StaticText" && n.name?.value === "via Rhover")).toBe(true);
  });

  test(`keyboard only: Tab reaches each control in order with a visible focus ring, Enter and Space start (${scheme})`, async ({
    page,
  }) => {
    await page.emulateMedia({ colorScheme: scheme });
    await ready(page, "html/help-picker.html");
    const focused = () =>
      page.evaluate(() => {
        const active = document.activeElement?.shadowRoot?.activeElement ?? document.activeElement;
        return active ? `${active.tagName.toLowerCase()}#${active.id}` : "";
      });
    await page.keyboard.press("Tab");
    expect(await focused()).toBe("select#rhover-area");
    await page.keyboard.press("Tab");
    expect(await focused()).toBe("select#rhover-where");
    await page.keyboard.press("Tab");
    expect(await focused()).toBe("button#");
    const ring = await shadowStyle(page, "rhover-help-picker", "button", [
      "outline-style",
      "outline-width",
      "outline-color",
    ]);
    expect(ring).toMatchObject({ "outline-style": "solid", "outline-width": "3px" });
    // The ring sits on the panel, whose background follows the visitor's scheme; WCAG 1.4.11 asks 3:1 against it.
    const panel =
      (await shadowStyle(page, "rhover-help-picker", ".panel", ["background-color"]))?.["background-color"] ?? "";
    expect(luminance(panel) < 0.2).toBe(scheme === "dark");
    expect(contrast(ring?.["outline-color"] ?? "", panel)).toBeGreaterThanOrEqual(3);
    await page.getByRole("combobox", { name: "What do you need help with?" }).selectOption("trademark_registration");
    await page.getByRole("button").focus();
    const popup = page.waitForEvent("popup");
    await page.keyboard.press("Space");
    await (await popup).close();
    await ready(page, "html/partner.html");
    await page.keyboard.press("Tab");
    const again = page.waitForEvent("popup");
    await page.keyboard.press("Enter");
    await (await again).waitForURL(/\/start\//);
  });
}

test("targets are at least 44 by 44 pixels and the page does not scroll sideways at 320 pixels", async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 640 });
  for (const path of ["html/partner.html", "html/help-picker.html", "html/suggest.html"]) {
    await ready(page, path);
    for (const box of await page.getByRole("button").evaluateAll((els) => els.map((e) => e.getBoundingClientRect()))) {
      expect(box.width).toBeGreaterThanOrEqual(44);
      expect(box.height).toBeGreaterThanOrEqual(44);
      expect(box.right).toBeLessThanOrEqual(320);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(320);
  }
});

function branded(css: string, theme = "light"): string {
  const page =
    `<link rel="stylesheet" href="data:text/css,${encodeURIComponent(css)}">` +
    SCRIPT_TAG +
    `<rhover-button publishable-key="YOUR_PUBLISHABLE_KEY" api-origin="YOUR_SANDBOX_API_ORIGIN" theme="${theme}"></rhover-button>`;
  // The examples' policy, with the test's brand stylesheet allowed as a data: URL.
  return madePage(page, hostPolicy(ctx.website, [ctx.sandbox]).replace("style-src 'self'", "style-src data:"));
}

test("a brand that keeps the text readable is used as given", async ({ page }) => {
  await page.goto(branded("rhover-button{--rhover-accent:#123456;--rhover-radius:2px}"));
  await expect(page.getByRole("button")).toBeVisible();
  expect(await shadowStyle(page, "rhover-button", "button", ["background-color", "color", "border-radius"])).toEqual({
    "background-color": "rgb(18, 52, 86)",
    color: "rgb(255, 255, 255)",
    "border-radius": "2px",
  });
  // A light accent gets dark text.
  await page.goto(branded("rhover-button{--rhover-accent:#ffd400}"));
  await expect(page.getByRole("button")).toBeVisible();
  expect(await shadowStyle(page, "rhover-button", "button", ["background-color", "color"])).toEqual({
    "background-color": "rgb(255, 212, 0)",
    color: "rgb(11, 29, 38)",
  });
});

test("a brand that fails 4.5:1 falls back to Rhover's colors, and the mark stays visible", async ({ page }) => {
  await page.goto(
    branded(
      "rhover-button{--rhover-accent:#ffff66;color:transparent;font-size:0}" +
        "rhover-button::part(button){color:#ffffff!important;opacity:.4}",
    ),
  );
  await expect(page.getByRole("button")).toBeVisible();
  expect(await shadowStyle(page, "rhover-button", "button", ["background-color", "color", "opacity"])).toEqual({
    "background-color": "rgb(11, 107, 102)",
    color: "rgb(255, 255, 255)",
    opacity: "1",
  });
  expect(await shadowStyle(page, "rhover-button", ".mark", ["color", "font-size", "visibility"])).toEqual({
    color: "rgb(71, 90, 100)",
    "font-size": "12px",
    visibility: "visible",
  });
  // A dark brand gets light text; one that also forces dark text falls back to Rhover's dark colors.
  await page.goto(branded("rhover-button::part(button){background:#000000}", "dark"));
  await expect(page.getByRole("button")).toBeVisible();
  expect(await shadowStyle(page, "rhover-button", "button", ["color"])).toEqual({ color: "rgb(255, 255, 255)" });
  await page.goto(branded("rhover-button::part(button){background:#000000;color:#222222!important}", "dark"));
  await expect(page.getByRole("button")).toBeVisible();
  expect(await shadowStyle(page, "rhover-button", "button", ["background-color", "color"])).toEqual({
    "background-color": "rgb(111, 211, 200)",
    color: "rgb(6, 35, 32)",
  });
});

test("reduced motion turns off the transition and the busy spinner's animation", async ({ page }) => {
  await page.emulateMedia({ reducedMotion: "reduce" });
  await ready(page, "html/partner.html");
  expect(await shadowStyle(page, "rhover-button", "button", ["transition-duration"])).toEqual({
    "transition-duration": "0s",
  });
  expect(await shadowStyle(page, "rhover-button", ".spin", ["animation-name"])).toEqual({ "animation-name": "none" });
  await page.emulateMedia({ reducedMotion: "no-preference" });
  expect(await shadowStyle(page, "rhover-button", ".spin", ["animation-name"])).toEqual({
    "animation-name": "rhover-spin",
  });
});

test("forced colors keep the button's outline visible", async ({ page }) => {
  await page.emulateMedia({ forcedColors: "active" });
  await ready(page, "html/partner.html");
  const border = await shadowStyle(page, "rhover-button", "button", ["border-top-style", "border-top-width"]);
  expect(border).toEqual({ "border-top-style": "solid", "border-top-width": "2px" });
  expect(await axe(page)).toEqual([]);
});
