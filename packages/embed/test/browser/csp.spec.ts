// The script under the strictest host policy: no inline anything, Trusted
// Types with no policy at all, no style source; it calls only Rhover's API,
// keeps nothing in the browser, and runs only with its integrity hash.
import { readFileSync } from "node:fs";
import { ctx, expect, madePage, openShadowRoots, shadowStyle, test, violations, watchViolations } from "./fixtures.js";
import { VERSION } from "./harness.mjs";

const snippet = readFileSync(
  new URL("../../../../examples/embed/html/quickstart-snippet.html", import.meta.url),
  "utf8",
);

function strictPolicy(): string {
  return [
    "default-src 'none'",
    `script-src ${ctx.website}`,
    `connect-src ${ctx.sandbox}`,
    "base-uri 'none'",
    "form-action 'none'",
    "frame-ancestors 'none'",
    "require-trusted-types-for 'script'",
    "trusted-types 'none'",
  ].join("; ");
}

const ALL_ELEMENTS =
  snippet +
  '<rhover-help-picker publishable-key="YOUR_PUBLISHABLE_KEY" api-origin="YOUR_SANDBOX_API_ORIGIN"></rhover-help-picker>' +
  '<rhover-suggest publishable-key="YOUR_PUBLISHABLE_KEY" api-origin="YOUR_SANDBOX_API_ORIGIN" context-text="trademark registration"></rhover-suggest>';

test("every element works under a strict policy with Trusted Types and no style source", async ({ page }) => {
  await openShadowRoots(page);
  await watchViolations(page);
  const origins = new Set<string>();
  page.on("request", (r) => origins.add(new URL(r.url()).origin));
  await page.goto(madePage(ALL_ELEMENTS, strictPolicy()));
  await expect(page.getByRole("combobox").first()).toBeEnabled();
  await expect(page.getByText("Need help with trademark registration?")).toBeVisible();
  // The constructed stylesheet applies without any style-src.
  expect(await shadowStyle(page, "rhover-button", "button", ["min-height", "background-color"])).toEqual({
    "min-height": "44px",
    "background-color": "rgb(11, 107, 102)",
  });
  const popup = page.waitForEvent("popup");
  await page.getByRole("button", { name: "Request an introduction on Rhover" }).first().click();
  await (await popup).waitForURL(/\/start\/hof_/);
  expect(await violations(page)).toEqual([]);
  // Only this page, Rhover's website (the script) and Rhover's API: no third party.
  expect([...origins].sort()).toEqual([ctx.host, ctx.sandbox, ctx.website].sort());
});

test("nothing is kept in the browser: no cookie, no storage", async ({ page, context }) => {
  await page.goto(madePage(snippet));
  const popup = page.waitForEvent("popup");
  await page.locator("rhover-button").click();
  await (await popup).waitForURL(/\/start\/hof_/);
  const kept = await page.evaluate(async () => ({
    cookie: document.cookie,
    local: localStorage.length,
    session: sessionStorage.length,
    databases: (await indexedDB.databases()).length,
    caches: (await caches.keys()).length,
  }));
  expect(kept).toEqual({ cookie: "", local: 0, session: 0, databases: 0, caches: 0 });
  expect(await context.cookies()).toEqual([]);
});

test("the script runs only with its integrity hash", async ({ page }) => {
  const wrong = `sha384-${"A".repeat(64)}`;
  await page.goto(
    madePage(
      `<script src="${ctx.website}/embed/v${VERSION}/rhover.js" integrity="${wrong}" crossorigin="anonymous"></script>` +
        '<rhover-button publishable-key="YOUR_PUBLISHABLE_KEY" api-origin="YOUR_SANDBOX_API_ORIGIN"></rhover-button>',
    ),
  );
  await page.waitForLoadState("load");
  expect(await page.evaluate(() => customElements.get("rhover-button") === undefined)).toBe(true);
});
