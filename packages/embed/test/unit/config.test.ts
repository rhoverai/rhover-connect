import { describe, expect, it, vi } from "vitest";
import {
  type Attributes,
  ConfigError,
  checkHandoff,
  DEFAULT_LABEL,
  LIVE_API_ORIGIN,
  readLabel,
  readSettings,
  readTheme,
} from "../../src/config.js";

const B62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz";
const key = (mode: "live" | "test", kind: "pk" | "sk" = "pk") =>
  `rho_${mode}_${kind}_${Array.from({ length: 43 }, (_, i) => B62[(i * 7) % 62]).join("")}`;
const LINK = "4f6c2a1e-8b3d-4c5e-9f7a-1b2c3d4e5f60";
const HANDOFF = `hof_${"a1B2".repeat(10)}xyz`;

function reason(attrs: Attributes, partnerOnly = false): string {
  try {
    readSettings(attrs, partnerOnly);
  } catch (error) {
    if (error instanceof ConfigError) return error.reason;
    throw error;
  }
  return "ok";
}

describe("readSettings", () => {
  it("refuses a secret key and says to revoke it", () => {
    expect(reason({ "publishable-key": key("live", "sk") })).toBe("secret_key_refused");
    expect(reason({ "publishable-key": key("test", "sk") })).toBe("secret_key_refused");
    expect(reason({ "publishable-key": "rho_live_sk_short" })).toBe("secret_key_refused");
    try {
      readSettings({ "publishable-key": key("live", "sk") }, false);
    } catch (error) {
      expect((error as Error).message).toMatch(/Revoke it/);
      expect((error as Error).message).not.toContain(key("live", "sk"));
    }
  });

  it("needs exactly one source", () => {
    expect(reason({})).toBe("missing_source");
    expect(reason({ "publishable-key": " " })).toBe("missing_source");
    expect(reason({ "publishable-key": key("live"), "website-link": LINK })).toBe("invalid_source");
    expect(reason({ "publishable-key": "rho_live_pk_abc" })).toBe("invalid_publishable_key");
    expect(reason({ "website-link": "not-a-uuid" })).toBe("invalid_website_link");
  });

  it("calls production for a live key and a Website link", () => {
    const partner = readSettings({ "publishable-key": key("live"), "practice-area": "trademark_registration" }, false);
    expect(partner).toMatchObject({ apiOrigin: LIVE_API_ORIGIN, practiceArea: "trademark_registration" });
    expect(partner.source).toEqual({ kind: "partner", key: key("live"), mode: "live" });
    const link = readSettings({ "website-link": LINK.toUpperCase(), jurisdiction: "US-CA" }, false);
    expect(link).toMatchObject({ apiOrigin: LIVE_API_ORIGIN, jurisdiction: "US-CA" });
    expect(link.source).toEqual({ kind: "website_link", publicReference: LINK });
  });

  it("lets a live key or a Website link call only a local mock instead of production", () => {
    const local = readSettings({ "publishable-key": key("live"), "api-origin": "http://127.0.0.1:8123" }, false);
    expect(local.apiOrigin).toBe("http://127.0.0.1:8123");
    expect(reason({ "publishable-key": key("live"), "api-origin": "https://api.example.com" })).toBe(
      "invalid_api_origin",
    );
    expect(reason({ "website-link": LINK, "api-origin": "https://evil.example" })).toBe("invalid_api_origin");
  });

  it("needs the sandbox API origin for a test key, never production", () => {
    expect(reason({ "publishable-key": key("test") })).toBe("invalid_api_origin");
    expect(reason({ "publishable-key": key("test"), "api-origin": LIVE_API_ORIGIN })).toBe("invalid_api_origin");
    const sandbox = readSettings({ "publishable-key": key("test"), "api-origin": "https://sandbox.example/" }, false);
    expect(sandbox.apiOrigin).toBe("https://sandbox.example");
    for (const origin of ["http://sandbox.example", "https://sandbox.example/v1", "https://u:p@x.example", "nope"]) {
      expect(reason({ "publishable-key": key("test"), "api-origin": origin })).toBe("invalid_api_origin");
    }
  });

  it("keeps the picker and the suggestion for partner apps", () => {
    expect(reason({ "website-link": LINK }, true)).toBe("partner_only");
    expect(reason({ "publishable-key": key("live") }, true)).toBe("ok");
  });

  it("ignores catalog ids of the wrong shape and a Website link's profession", () => {
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    const s = readSettings(
      { "publishable-key": key("live"), profession: "Lawyer!", "practice-area": "x", jurisdiction: "<b>" },
      false,
    );
    expect([s.profession, s.practiceArea, s.jurisdiction]).toEqual([undefined, undefined, undefined]);
    expect(readSettings({ "website-link": LINK, profession: "lawyer" }, false).profession).toBeUndefined();
    expect(warn).toHaveBeenCalledTimes(4);
    warn.mockRestore();
  });
});

describe("labels and themes", () => {
  it("takes the host's label up to 60 characters", () => {
    expect(readLabel(null)).toBe(DEFAULT_LABEL);
    expect(readLabel("  Ask   a lawyer  ")).toBe("Ask a lawyer");
    expect(readLabel("x".repeat(60))).toBe("x".repeat(60));
    const warn = vi.spyOn(console, "warn").mockImplementation(() => undefined);
    expect(readLabel("x".repeat(61))).toBe(DEFAULT_LABEL);
    warn.mockRestore();
  });

  it("reads light, dark and otherwise auto", () => {
    expect([readTheme("light"), readTheme("dark"), readTheme("blue"), readTheme(null)]).toEqual([
      "light",
      "dark",
      "auto",
      "auto",
    ]);
  });
});

describe("checkHandoff", () => {
  it("accepts only Rhover's start page of that handoff", () => {
    const url = `https://rhover.ai/start/${HANDOFF}`;
    expect(checkHandoff({ handoffId: HANDOFF, url, expiresAt: "x" })).toEqual({ handoffId: HANDOFF, url });
    expect(checkHandoff({ handoffId: HANDOFF, url: `http://localhost:9/start/${HANDOFF}` }).url).toContain("localhost");
    const refused = [
      `javascript:alert(1)//start/${HANDOFF}`,
      `http://rhover.example/start/${HANDOFF}`,
      `https://rhover.ai/start/${HANDOFF}?next=https://evil.example`,
      `https://rhover.ai/start/${HANDOFF}#x`,
      `https://rhover.ai/start/hof_other`,
      `https://user@rhover.ai/start/${HANDOFF}`,
      "not a url",
    ];
    for (const bad of refused) expect(() => checkHandoff({ handoffId: HANDOFF, url: bad })).toThrow(ConfigError);
    expect(() => checkHandoff({ handoffId: "hof_short", url: "https://rhover.ai/start/hof_short" })).toThrow();
    expect(() => checkHandoff(null)).toThrow();
  });
});
