import { afterEach, describe, expect, it, vi } from "vitest";
import { ConfigurationError, LIVE_ORIGIN, newOperationId, Rhover, RhoverForPerson } from "../src/index.js";
import { key } from "./helpers.js";

afterEach(() => {
  vi.unstubAllGlobals();
  vi.unstubAllEnvs();
});

describe("secret keys decide the environment", () => {
  it("calls production for a live key", () => {
    const rhover = new Rhover({ secretKey: key("live") });
    expect(rhover.mode).toBe("live");
    expect(rhover.baseUrl).toBe(LIVE_ORIGIN);
  });

  it("needs the sandbox origin for a test key", () => {
    expect(() => new Rhover({ secretKey: key("test") })).toThrow(/sandbox/);
    const rhover = new Rhover({ secretKey: key("test"), baseUrl: "https://sandbox.example.test/" });
    expect(rhover.mode).toBe("test");
    expect(rhover.baseUrl).toBe("https://sandbox.example.test");
  });

  it("refuses a test key against production", () => {
    expect(() => new Rhover({ secretKey: key("test"), baseUrl: LIVE_ORIGIN })).toThrow(/cannot call production/);
  });

  it("reads RHOVER_SECRET_KEY and RHOVER_BASE_URL", () => {
    const k = key("test");
    vi.stubEnv("RHOVER_SECRET_KEY", k);
    vi.stubEnv("RHOVER_BASE_URL", "http://127.0.0.1:9");
    const rhover = new Rhover();
    expect(rhover.mode).toBe("test");
    expect(rhover.baseUrl).toBe("http://127.0.0.1:9");
  });

  it("refuses a publishable key", () => {
    expect(() => new Rhover({ secretKey: key("live", "pk") })).toThrow(/publishable/);
  });

  it("refuses a missing or malformed key without echoing it", () => {
    expect(() => new Rhover({ secretKey: "" })).toThrow(ConfigurationError);
    const secretish = "rho_live_sk_tooShortButSecret";
    try {
      new Rhover({ secretKey: secretish });
      expect.unreachable();
    } catch (e) {
      expect(e).toBeInstanceOf(ConfigurationError);
      expect((e as Error).message).toContain("rho_live_...");
      expect((e as Error).message).not.toContain("tooShortButSecret");
    }
    expect(() => new Rhover({ secretKey: "sk_live_somethingElse" })).toThrow(/not a Rhover key/);
  });

  it("never sends credentials over plain http except to loopback", () => {
    expect(() => new Rhover({ secretKey: key("live"), baseUrl: "http://api.example.test" })).toThrow(/https/);
    expect(new Rhover({ secretKey: key("live"), baseUrl: "http://localhost:8080" }).baseUrl).toBe(
      "http://localhost:8080",
    );
    expect(new Rhover({ secretKey: key("live"), baseUrl: "http://[::1]:8080" }).baseUrl).toBe("http://[::1]:8080");
    expect(() => new Rhover({ secretKey: key("live"), baseUrl: "https://u:p@api.example.test" })).toThrow(
      /user information/,
    );
    expect(() => new Rhover({ secretKey: key("live"), baseUrl: "ftp://api.example.test" })).toThrow(/http/);
  });

  it("checks maxRetries", () => {
    expect(() => new Rhover({ secretKey: key("live"), maxRetries: -1 })).toThrow(/maxRetries/);
    expect(() => new Rhover({ secretKey: key("live"), maxRetries: 1.5 })).toThrow(/maxRetries/);
  });
});

describe("browsers", () => {
  it("refuses a secret key in a web page", () => {
    vi.stubGlobal("window", {});
    vi.stubGlobal("document", {});
    vi.stubGlobal("navigator", {});
    expect(() => new Rhover({ secretKey: key("live") })).toThrow(/browser/);
    expect(() => new RhoverForPerson({ accessToken: "token" })).toThrow(/browser/);
  });

  it("refuses a secret key in a browser worker", () => {
    vi.stubGlobal("importScripts", () => undefined);
    vi.stubGlobal("WorkerGlobalScope", class {});
    expect(() => new Rhover({ secretKey: key("live") })).toThrow(/browser/);
  });

  it("allows server runtimes that define navigator only (Node, Deno, edge)", () => {
    vi.stubGlobal("navigator", { userAgent: "Cloudflare-Workers" });
    expect(new Rhover({ secretKey: key("live") }).mode).toBe("live");
  });
});

describe("person tokens", () => {
  it("defaults to production and refuses app keys as tokens", () => {
    expect(new RhoverForPerson({ accessToken: "token" }).baseUrl).toBe(LIVE_ORIGIN);
    expect(() => new RhoverForPerson({ accessToken: key("live") })).toThrow(/app key/);
    expect(() => new RhoverForPerson({ accessToken: "" })).toThrow(/no token/);
  });
});

describe("operation ids", () => {
  it("are fresh version 4 UUIDs", () => {
    const a = newOperationId();
    expect(a).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
    expect(newOperationId()).not.toBe(a);
  });
});
