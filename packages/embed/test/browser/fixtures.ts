// Shared helpers of the browser tests.
import { readFileSync } from "node:fs";
import { test as base, expect, type Page } from "@playwright/test";
import { configure, type Harness } from "./harness.mjs";

export const ctx: Harness = JSON.parse(process.env.RHOVER_EMBED_TEST ?? "{}");

/** The hosted script's tag as the quickstart shows it (served pages point it at the local website). */
export const SCRIPT_TAG = readFileSync(
  new URL("../../../../examples/embed/html/quickstart-snippet.html", import.meta.url),
  "utf8",
).split("\n")[0] as string;

export interface Recorded {
  method: string;
  path: string;
  headers: Record<string, string>;
  body: string;
}

/** What a mock of Rhover's API received under `prefix`: the embed routes, or `/start/` for its start page. */
export async function received(api: string, prefix = "/v1/embed/"): Promise<Recorded[]> {
  const all = (await (await fetch(`${api}/__mock/requests`)).json()) as Recorded[];
  return all.filter((r) => r.path.startsWith(prefix));
}

export async function fault(api: string, operation: "catalog" | "handoffs", response: unknown): Promise<void> {
  await fetch(`${api}/__mock/faults`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ family: "embed", operation, responses: [response] }),
  });
}

/**
 * The elements use a closed shadow root. Tests that look inside (axe, roles,
 * computed styles) make every shadow root open before the page loads; the
 * script's bytes are unchanged.
 */
export async function openShadowRoots(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const attach = Element.prototype.attachShadow;
    Element.prototype.attachShadow = function (init: ShadowRootInit) {
      return attach.call(this, { ...init, mode: "open" });
    };
  });
}

/** Collect the page's Content Security Policy violations in `window.__violations`. */
export async function watchViolations(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const seen: string[] = [];
    (window as unknown as { __violations: string[] }).__violations = seen;
    document.addEventListener("securitypolicyviolation", (e) => seen.push(`${e.violatedDirective} ${e.blockedURI}`));
  });
}

export async function violations(page: Page): Promise<string[]> {
  return page.evaluate(() => (window as unknown as { __violations: string[] }).__violations);
}

/** A page made by a test: `html` with the placeholders filled, served with `csp` (or the examples' policy). */
export function madePage(html: string, csp?: string): string {
  const url = new URL("/__page", ctx.host);
  url.searchParams.set("html", html);
  if (csp) url.searchParams.set("csp", csp);
  return url.href;
}

/** Computed style properties of an element in the first `host` element's (opened) shadow root. */
export function shadowStyle(page: Page, host: string, selector: string, props: string[]) {
  return page.evaluate(
    ([h, s, names]) => {
      const node = document.querySelector(h as string)?.shadowRoot?.querySelector(s as string);
      if (!node) return null;
      const style = getComputedStyle(node);
      return Object.fromEntries((names as string[]).map((n) => [n, style.getPropertyValue(n)]));
    },
    [host, selector, props] as const,
  );
}

/** The text of an element in the first `host` element's (opened) shadow root. */
export function shadowText(page: Page, host: string, selector: string): Promise<string | null> {
  return page.evaluate(
    ([h, s]) => document.querySelector(h as string)?.shadowRoot?.querySelector(s as string)?.textContent ?? null,
    [host, selector] as const,
  );
}

export const test = base.extend<{ reset: undefined }>({
  reset: [
    // biome-ignore lint/correctness/noEmptyPattern: Playwright reads a fixture's dependencies from this pattern.
    async ({}, use) => {
      await configure(ctx);
      await use(undefined);
    },
    { auto: true },
  ],
});

export { expect };
