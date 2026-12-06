// What a visitor does with each example, in real Chrome, against the local mocks.

import type { Page } from "@playwright/test";
import { ctx, expect, fault, madePage, openShadowRoots, received, SCRIPT_TAG, shadowText, test } from "./fixtures.js";
import { configure, hostPolicy, makeKey, PROFESSIONAL_LINK, VERSION } from "./harness.mjs";

const START = /\/start\/hof_[0-9A-Za-z]{43}$/;

test.beforeEach(async ({ page }) => {
  await openShadowRoots(page);
});

test("the partner button opens Rhover's start page in a new tab, sending no credentials", async ({ page, context }) => {
  // A cookie of the API's own site must never be sent (credentials: omit).
  await context.addCookies([{ name: "session", value: "secret", url: ctx.sandbox }]);
  await page.goto(`${ctx.host}/html/partner.html`);
  const button = page.getByRole("button", { name: "Talk to a trademark lawyer" });
  const popup = page.waitForEvent("popup");
  await button.click();
  const tab = await popup;
  await tab.waitForURL(START);
  expect(tab.url().startsWith(`${ctx.sandbox}/start/`)).toBe(true);
  await expect(tab.getByTestId("preselected")).toHaveText("jurisdiction=US-CA, practiceArea=trademark_registration");
  expect(await tab.evaluate(() => window.opener)).toBeNull();
  await expect(page.locator("#rhover-status")).toHaveText("Rhover opened in a new tab.");

  const sent = await received(ctx.sandbox);
  const preflight = sent.find((r) => r.method === "OPTIONS");
  expect(preflight?.headers["access-control-request-headers"]).toContain("rhover-publishable-key");
  const [handoff] = sent.filter((r) => r.method === "POST");
  expect(handoff?.headers).toMatchObject({
    origin: ctx.host,
    "rhover-publishable-key": ctx.sandboxKey,
    "rhover-embed-version": VERSION,
    "rhover-contract-version": "1",
    "content-type": "application/json",
  });
  for (const header of ["cookie", "authorization", "referer"]) expect(handoff?.headers).not.toHaveProperty(header);
  expect(JSON.parse(handoff?.body ?? "")).toEqual({ practiceArea: "trademark_registration", jurisdiction: "US-CA" });
});

test("a second click while Rhover is opening starts nothing more", async ({ page }) => {
  await fault(ctx.sandbox, "handoffs", { delaySeconds: 1 });
  await page.goto(`${ctx.host}/html/partner.html`);
  const button = page.getByRole("button", { name: "Talk to a trademark lawyer" });
  const popup = page.waitForEvent("popup");
  await button.click();
  await expect(button).toHaveAttribute("aria-disabled", "true");
  await button.click({ force: true });
  await button.press("Enter");
  await (await popup).waitForURL(START);
  expect((await received(ctx.sandbox)).filter((r) => r.method === "POST")).toHaveLength(1);
});

test("the help picker preselects the kind of help and the place", async ({ page }) => {
  await page.goto(`${ctx.host}/html/help-picker.html`);
  const area = page.getByRole("combobox", { name: "What do you need help with?" });
  const where = page.getByRole("combobox", { name: "Where? (optional)" });
  await expect(area).toBeEnabled();
  // Nothing chosen: the browser's own validation stops it, and nothing is sent.
  await page.getByRole("button", { name: "Continue on Rhover" }).click();
  expect((await received(ctx.sandbox)).filter((r) => r.method === "POST")).toHaveLength(0);
  await area.selectOption("trademark_disputes");
  await where.selectOption("US-NY");
  const popup = page.waitForEvent("popup");
  await page.getByRole("button", { name: "Continue on Rhover" }).press("Enter");
  const tab = await popup;
  await tab.waitForURL(START);
  await expect(tab.getByTestId("preselected")).toHaveText("jurisdiction=US-NY, practiceArea=trademark_disputes");
  const catalog = (await received(ctx.sandbox)).filter((r) => r.method === "GET");
  expect(catalog.map((r) => r.path)).toEqual(["/v1/embed/catalog?profession=lawyer"]);
});

test("the suggestion shows only for a confident match, and the context text never leaves the page", async ({
  page,
}) => {
  await page.goto(`${ctx.host}/html/suggest.html`);
  await expect(page.getByText("Need help with trademark registration in California?")).toBeVisible();
  const boxes = await page
    .locator("rhover-suggest")
    .evaluateAll((els) => els.map((e) => e.getBoundingClientRect().height));
  expect(boxes[0]).toBeGreaterThan(40);
  expect(boxes[1]).toBe(0);
  await expect(page.getByRole("button")).toHaveCount(1);
  const popup = page.waitForEvent("popup");
  await page.getByRole("button", { name: "Request an introduction on Rhover" }).click();
  await expect((await popup).getByTestId("preselected")).toHaveText(
    "jurisdiction=US-CA, practiceArea=trademark_registration",
  );
  const sent = await received(ctx.sandbox);
  // Both elements share one catalog read; neither text appears in anything sent.
  expect(sent.filter((r) => r.method === "GET")).toHaveLength(1);
  for (const r of sent) expect(`${r.path} ${r.body}`).not.toMatch(/bakery|sourdough|Registering/i);
});

test("a lawyer's own button asks only that lawyer, with no key", async ({ page }) => {
  await page.goto(`${ctx.host}/html/lawyer-site.html`);
  const popup = page.waitForEvent("popup");
  await page.getByRole("button", { name: "Request an introduction to Avery Example" }).click();
  const tab = await popup;
  await tab.waitForURL(START);
  expect(tab.url().startsWith(`${ctx.production}/start/`)).toBe(true);
  await expect(tab.getByRole("heading")).toHaveText("Request an introduction to Avery Example");
  const [handoff] = (await received(ctx.production)).filter((r) => r.method === "POST");
  expect(handoff?.headers).not.toHaveProperty("rhover-publishable-key");
  expect(JSON.parse(handoff?.body ?? "")).toEqual({ websiteLink: { publicReference: PROFESSIONAL_LINK } });
});

test("a firm's button asks only that firm", async ({ page }) => {
  await page.goto(`${ctx.host}/html/firm-site.html`);
  const popup = page.waitForEvent("popup");
  await page.getByRole("button", { name: "Ask a lawyer at Example Law Group" }).click();
  const tab = await popup;
  await expect(tab.getByRole("heading")).toHaveText("Request an introduction to Example Law Group");
  await expect(tab.getByTestId("preselected")).toHaveText("practiceArea=trademark_disputes");
});

test("a Website link pasted on another site does not work there", async ({ page, context }) => {
  await configure(ctx, {
    websiteLinks: { [PROFESSIONAL_LINK]: { origin: "https://avery.example", target: "professional", label: "A" } },
  });
  await page.goto(`${ctx.host}/html/lawyer-site.html`);
  await page.getByRole("button", { name: "Request an introduction to Avery Example" }).click();
  // Refused before the origin check, without CORS headers: the page sees only that it failed.
  await expect(page.locator("#rhover-status")).toHaveText("Rhover could not start (network).");
  expect(await shadowText(page, "rhover-button", ".status")).toBe(
    "Rhover could not start your request. Please try again later.",
  );
  await expect.poll(() => context.pages().length).toBe(1);
});

test("a rate limit is explained to the visitor and reported to the page", async ({ page, context }) => {
  await fault(ctx.sandbox, "handoffs", {
    status: 429,
    body: { ok: false, error: { code: "rate_limited", reason: "embed_rate_limited", recovery: "Wait." } },
    headers: { "Retry-After": "30" },
  });
  await page.goto(`${ctx.host}/html/partner.html`);
  await page.getByRole("button", { name: "Talk to a trademark lawyer" }).click();
  await expect(page.locator("#rhover-status")).toHaveText("Rhover could not start (embed_rate_limited).");
  expect(await shadowText(page, "rhover-button", ".status")).toBe(
    "Too many requests right now. Please wait a minute and try again.",
  );
  await expect.poll(() => context.pages().length).toBe(1);
});

test("a withdrawn script version stops working without any change to the page", async ({ page }) => {
  await configure(ctx, { withdrawnVersions: [VERSION] });
  await page.goto(`${ctx.host}/html/partner.html`);
  await page.getByRole("button", { name: "Talk to a trademark lawyer" }).click();
  await expect(page.locator("#rhover-status")).toHaveText("Rhover could not start (network).");
});

test("when no tab can be opened, this tab goes to Rhover", async ({ page }) => {
  await page.addInitScript(() => {
    window.open = () => null;
  });
  await page.goto(`${ctx.host}/html/partner.html`);
  await page.getByRole("button", { name: "Talk to a trademark lawyer" }).click();
  await page.waitForURL(START);
  expect(page.url().startsWith(`${ctx.sandbox}/start/`)).toBe(true);
});

// The host page's address, with a path and a query a site might put personal details in.
const REVEALING = "/html/partner.html?order=123&email=visitor%40example.com";

/**
 * The Referer each request to the mock's start page arrived with, by path. A
 * request the host page starts itself comes first: under the host's
 * unsafe-url policy it carries the full address, so the page does reveal it.
 */
async function startReferers(page: Page): Promise<Map<string, string | undefined>> {
  const control = `/start/hof_${"0".repeat(43)}`;
  await page.evaluate((url) => fetch(url, { mode: "no-cors" }).then(() => undefined), `${ctx.sandbox}${control}`);
  const referers = new Map((await received(ctx.sandbox, "/start/")).map((r) => [r.path, r.headers.referer]));
  expect(referers.get(control)).toBe(`${ctx.host}${REVEALING}`);
  return referers;
}

test("Rhover's start page in a new tab gets no referrer from the host page", async ({ page }) => {
  await page.goto(`${ctx.host}${REVEALING}`);
  const popup = page.waitForEvent("popup");
  await page.getByRole("button", { name: "Talk to a trademark lawyer" }).click();
  const tab = await popup;
  await tab.waitForURL(START);
  expect(await tab.evaluate(() => document.referrer)).toBe("");
  const referers = await startReferers(page);
  const path = new URL(tab.url()).pathname;
  expect(referers.has(path)).toBe(true);
  expect(referers.get(path)).toBeUndefined();
});

test("Rhover's start page in this tab gets no referrer from the host page", async ({ page, context }) => {
  await page.addInitScript(() => {
    window.open = () => null;
  });
  await page.goto(`${ctx.host}${REVEALING}`);
  const referers = await startReferers(page);
  expect(referers.size).toBe(1);
  await page.getByRole("button", { name: "Talk to a trademark lawyer" }).click();
  await page.waitForURL(START);
  expect(context.pages()).toHaveLength(1);
  expect(await page.evaluate(() => document.referrer)).toBe("");
  const [start] = (await received(ctx.sandbox, "/start/")).filter((r) => r.path === new URL(page.url()).pathname);
  expect(start).toBeDefined();
  expect(start?.headers).not.toHaveProperty("referer");
});

test("a host page whose links open elsewhere by default still sends this tab to Rhover", async ({ page, context }) => {
  await page.addInitScript(() => {
    window.open = () => null;
  });
  await page.goto(`${ctx.host}${REVEALING}`);
  await page.evaluate(() => {
    const base = document.createElement("base");
    base.target = "_blank";
    document.head.prepend(base);
  });
  await page.getByRole("button", { name: "Talk to a trademark lawyer" }).click();
  await page.waitForURL(START);
  expect(context.pages()).toHaveLength(1);
  expect(await page.evaluate(() => document.referrer)).toBe("");
  const [start] = (await received(ctx.sandbox, "/start/")).filter((r) => r.path === new URL(page.url()).pathname);
  expect(start).toBeDefined();
  expect(start?.headers).not.toHaveProperty("referer");
});

test("closing the new tab before Rhover answers opens nothing and reports no opening", async ({ page, context }) => {
  await fault(ctx.sandbox, "handoffs", { delaySeconds: 1 });
  await page.goto(`${ctx.host}/html/partner.html`);
  const button = page.getByRole("button", { name: "Talk to a trademark lawyer" });
  const popup = page.waitForEvent("popup");
  const answered = page.waitForResponse(
    (r) => r.url().endsWith("/v1/embed/handoffs") && r.request().method() === "POST",
  );
  await button.click();
  await (await popup).close();
  await answered;
  await expect(button).not.toHaveAttribute("aria-disabled");
  expect(context.pages()).toEqual([page]);
  expect(page.url()).toBe(`${ctx.host}/html/partner.html`);
  await expect(page.locator("#rhover-status")).toHaveText("");
  expect(await received(ctx.sandbox, "/start/")).toEqual([]);
});

test("a page in a frame that may not open tabs reports it and never sends the frame to Rhover", async ({ page }) => {
  // The widget's page may be framed; the frame may not open pop-ups, so the browser gives it no tab.
  const framed = madePage(
    `${SCRIPT_TAG}<rhover-button publishable-key="YOUR_PUBLISHABLE_KEY" api-origin="YOUR_SANDBOX_API_ORIGIN" label="Ask a lawyer"></rhover-button>`,
    hostPolicy(ctx.website, [ctx.sandbox, ctx.production]).replace(
      "frame-ancestors 'none'",
      `frame-ancestors ${ctx.host}`,
    ),
  );
  await page.goto(
    madePage(
      `<iframe sandbox="allow-scripts allow-same-origin" title="Shop" src="${framed.replaceAll("&", "&amp;")}"></iframe>`,
      `default-src 'none'; frame-src ${ctx.host}`,
    ),
  );
  const frame = page.frameLocator("iframe");
  const button = frame.getByRole("button", { name: "Ask a lawyer" });
  await button.waitFor();
  const inner = page.frames().find((f) => f !== page.mainFrame());
  if (!inner) throw new Error("the framed page did not load");
  const before = inner.url();
  await inner.evaluate(() => {
    for (const name of ["rhover:open", "rhover:error"]) {
      document.addEventListener(name, (e) => {
        document.body.dataset.event = `${name} ${(e as CustomEvent<{ reason?: string }>).detail?.reason ?? ""}`.trim();
      });
    }
  });
  const warnings: string[] = [];
  page.on("console", (message) => {
    if (message.type() === "warning") warnings.push(message.text());
  });
  await button.click();
  await expect(frame.locator("body")).toHaveAttribute("data-event", "rhover:error popup_blocked");
  await expect(button).not.toHaveAttribute("aria-disabled");
  expect(inner.url()).toBe(before);
  const shown = await inner.evaluate(() => document.querySelector("rhover-button")?.shadowRoot?.textContent);
  expect(shown).toContain("Rhover could not open a new tab from this page.");
  expect(shown).not.toContain("pop-up");
  await expect.poll(() => warnings.join("\n")).toContain("allow-popups and allow-popups-to-escape-sandbox");
  expect(await received(ctx.sandbox)).toEqual([]);
  expect(await received(ctx.sandbox, "/start/")).toEqual([]);
});

test("a new tab the person takes elsewhere before Rhover answers is left alone", async ({ page, context }) => {
  await fault(ctx.sandbox, "handoffs", { delaySeconds: 1 });
  await page.goto(`${ctx.host}/html/partner.html`);
  const button = page.getByRole("button", { name: "Talk to a trademark lawyer" });
  const popup = page.waitForEvent("popup");
  const answered = page.waitForResponse(
    (r) => r.url().endsWith("/v1/embed/handoffs") && r.request().method() === "POST",
  );
  await button.click();
  const tab = await popup;
  // The person types another site's address into the blank tab while Rhover is still answering.
  const elsewhere = `${ctx.website}/embed/v${VERSION}/rhover.js`;
  await tab.goto(elsewhere);
  await answered;
  await expect(button).not.toHaveAttribute("aria-disabled");
  expect(tab.isClosed()).toBe(false);
  expect(tab.url()).toBe(elsewhere);
  expect(context.pages()).toEqual([page, tab]);
  await expect(page.locator("#rhover-status")).toHaveText("");
  expect(await shadowText(page, "rhover-button", ".status")).toBe("");
  expect(await received(ctx.sandbox, "/start/")).toEqual([]);
});

test("a secret key is refused before anything is shown or sent", async ({ page }) => {
  const secret = makeKey("test", "sk");
  const errors: string[] = [];
  page.on("console", (m) => {
    if (m.type() === "error") errors.push(m.text());
  });
  await page.goto(
    madePage(
      `${SCRIPT_TAG}<rhover-button publishable-key="${secret}" api-origin="YOUR_SANDBOX_API_ORIGIN"></rhover-button>`,
    ),
  );
  await expect.poll(() => errors.join("\n")).toContain("Revoke it in the developer console");
  expect(errors.join("\n")).not.toContain(secret);
  await expect(page.getByRole("button")).toHaveCount(0);
  const size = await page.locator("rhover-button").evaluate((e) => e.getBoundingClientRect().width);
  expect(size).toBe(0);
  expect(await received(ctx.sandbox)).toEqual([]);
});

test("the configuration error reaches the page as rhover:error", async ({ page }) => {
  // This test's own page script loads the script dynamically, so its page allows scripts without Trusted Types.
  await page.goto(madePage("<p>blank</p>", `script-src ${ctx.website}; connect-src ${ctx.sandbox} ${ctx.production}`));
  const reason = await page.evaluate(
    ([src, secret]) =>
      new Promise<string>((resolve) => {
        const script = document.createElement("script");
        script.src = src as string;
        script.onload = () => {
          const el = document.createElement("rhover-button");
          el.addEventListener("rhover:error", (e) => resolve((e as CustomEvent<{ reason: string }>).detail.reason));
          el.setAttribute("publishable-key", secret as string);
          document.body.append(el);
        };
        document.head.append(script);
      }),
    [`${ctx.website}/embed/v${VERSION}/rhover.js`, makeKey("live", "sk")],
  );
  expect(reason).toBe("secret_key_refused");
});

test("the shadow root is closed to the host page", async ({ browser }) => {
  const page = await browser.newPage();
  await page.goto(`${ctx.host}/html/partner.html`);
  await page.locator("rhover-button").waitFor();
  expect(await page.locator("rhover-button").evaluate((e) => e.shadowRoot)).toBeNull();
  await page.close();
});

test("the React example works the same way", async ({ page }) => {
  await page.goto(`${ctx.host}/react/index.html`);
  await expect(page.getByRole("combobox", { name: "What do you need help with?" })).toBeEnabled();
  const popup = page.waitForEvent("popup");
  await page.getByRole("button", { name: "Request an introduction on Rhover" }).click();
  await (await popup).waitForURL(START);
  await expect(page.locator("main > p[role=status]")).toHaveText("Rhover opened in a new tab.");
});
