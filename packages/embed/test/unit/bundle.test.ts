// The built files (run `npm run build` first): the hosted script's size and
// version banner, and that the package is safe to import on a server. What
// the script does in a page is tested in Chrome (test/browser).
import { existsSync, readFileSync } from "node:fs";
import { gzipSync } from "node:zlib";
import { describe, expect, it } from "vitest";
import { VERSION } from "../../src/version.js";

const script = new URL("../../dist/script/rhover.js", import.meta.url);
const esm = new URL("../../dist/esm/index.js", import.meta.url);

describe.runIf(existsSync(script))("the hosted script", () => {
  const text = readFileSync(script, "utf8");

  it("stays within its size budget and names its version", () => {
    expect(gzipSync(readFileSync(script), { level: 9 }).length).toBeLessThanOrEqual(8 * 1024);
    expect(text.startsWith(`/*! Rhover embed ${VERSION} |`)).toBe(true);
    expect(text).toContain(`"${VERSION}"`);
  });
});

describe.runIf(existsSync(esm))("the package on a server", () => {
  it("imports and defines nothing without a DOM", async () => {
    const pkg = await import(esm.href);
    expect(pkg.VERSION).toBe(VERSION);
    expect(pkg.supported()).toBe(false);
    expect(() => pkg.defineElements()).not.toThrow();
  });
});
