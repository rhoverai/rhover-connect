// The five-minute quickstart of docs/embed.md, followed as written: from a
// blank page to Rhover's start page, measured in steps, lines and time.
import { readFileSync } from "node:fs";
import { ctx, expect, madePage, test } from "./fixtures.js";
import { configure } from "./harness.mjs";

const MAX_STEPS = 3;
const MAX_LINES = 2;
const MAX_SECONDS = 5;

const guide = readFileSync(new URL("../../../../docs/embed.md", import.meta.url), "utf8");
const section = /\n## Quickstart \(five minutes\)\n([\s\S]*?)\n## /.exec(guide)?.[1] ?? "";

test("the quickstart takes at most three steps and two lines, from a blank page to Rhover", async ({ page }) => {
  const steps = section.match(/^\d+\. /gm) ?? [];
  const block = /<!-- example: (\S+) -->\n```html\n([\s\S]*?)```/.exec(section);
  expect(block, "the quickstart shows its snippet as an example embed").not.toBeNull();
  const [, file, snippet] = block as RegExpExecArray;
  // rc-sdk examples keeps the block equal to the file; this checks the file is the one CI serves.
  expect(readFileSync(new URL(`../../../../${file}`, import.meta.url), "utf8")).toBe(snippet);
  const lines = (snippet as string).trim().split("\n");
  test.info().annotations.push({ type: "quickstart", description: `${steps.length} steps, ${lines.length} lines` });
  expect(steps.length).toBeLessThanOrEqual(MAX_STEPS);
  expect(lines.length).toBeLessThanOrEqual(MAX_LINES);

  // Steps 1 and 2 happen in the developer console: an app with this page's origin.
  await configure(ctx);
  // Step 3: paste the lines into a blank page, with the key and the sandbox API origin filled in.
  const blank = `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>My page</title></head><body><main>${snippet}</main></body></html>`;
  const started = Date.now();
  await page.goto(madePage(blank));
  const popup = page.waitForEvent("popup");
  await page.locator("rhover-button").click();
  const tab = await popup;
  await tab.waitForURL(/\/start\/hof_[0-9A-Za-z]{43}$/);
  const seconds = (Date.now() - started) / 1000;
  test.info().annotations.push({ type: "quickstart", description: `blank page to Rhover in ${seconds.toFixed(2)} s` });
  expect(seconds).toBeLessThan(MAX_SECONDS);
});
