import { afterEach, describe, expect, it, vi } from "vitest";
import { createHandoff, EmbedError, readCatalog } from "../../src/api.js";
import type { Settings } from "../../src/config.js";
import { VERSION } from "../../src/version.js";

const KEY = `rho_live_pk_${"A".repeat(43)}`;
const HANDOFF = `hof_${"b".repeat(43)}`;
const partner: Settings = {
  source: { kind: "partner", key: KEY, mode: "live" },
  apiOrigin: "https://api.example",
  profession: undefined,
  practiceArea: undefined,
  jurisdiction: undefined,
};
const link: Settings = {
  ...partner,
  source: { kind: "website_link", publicReference: "4f6c2a1e-8b3d-4c5e-9f7a-1b2c3d4e5f60" },
};

function answer(status: number, body: unknown) {
  return vi.fn(async (_url: string, _init: RequestInit) => new Response(JSON.stringify(body), { status }));
}

afterEach(() => vi.unstubAllGlobals());

describe("createHandoff", () => {
  it("sends only the key, the version and the preselection, with no credentials or referrer", async () => {
    const fetch = answer(200, { handoffId: HANDOFF, url: `https://rhover.ai/start/${HANDOFF}`, expiresAt: "x" });
    vi.stubGlobal("fetch", fetch);
    const url = await createHandoff(partner, { practiceArea: "trademark_registration", jurisdiction: undefined });
    expect(url).toBe(`https://rhover.ai/start/${HANDOFF}`);
    const [called, init] = fetch.mock.calls[0] as [string, RequestInit];
    expect(called).toBe("https://api.example/v1/embed/handoffs");
    expect(init).toMatchObject({
      method: "POST",
      credentials: "omit",
      referrerPolicy: "no-referrer",
      mode: "cors",
      redirect: "error",
    });
    expect(init.headers).toEqual({
      "Rhover-Embed-Version": VERSION,
      "Rhover-Contract-Version": "1",
      "Rhover-Publishable-Key": KEY,
      "Content-Type": "application/json",
    });
    expect(JSON.parse(init.body as string)).toEqual({ practiceArea: "trademark_registration" });
  });

  it("sends a Website link's reference and no key", async () => {
    const fetch = answer(200, { handoffId: HANDOFF, url: `https://rhover.ai/start/${HANDOFF}` });
    vi.stubGlobal("fetch", fetch);
    await createHandoff({ ...link, profession: "lawyer" }, { jurisdiction: "US-CA" });
    const [, init] = fetch.mock.calls[0] as [string, RequestInit];
    expect(init.headers).not.toHaveProperty("Rhover-Publishable-Key");
    expect(JSON.parse(init.body as string)).toEqual({
      websiteLink: { publicReference: link.source.kind === "website_link" ? link.source.publicReference : "" },
      jurisdiction: "US-CA",
    });
  });

  it("reports Rhover's refusal reason, a lost answer and an answer that is not a start page", async () => {
    vi.stubGlobal("fetch", answer(429, { ok: false, error: { code: "rate_limited", reason: "embed_rate_limited" } }));
    await expect(createHandoff(partner, {})).rejects.toMatchObject({ reason: "embed_rate_limited" });
    vi.stubGlobal("fetch", answer(503, { ok: false, error: { code: "unavailable" } }));
    await expect(createHandoff(partner, {})).rejects.toMatchObject({ reason: "unavailable" });
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => {
        throw new TypeError("Failed to fetch");
      }),
    );
    await expect(createHandoff(partner, {})).rejects.toMatchObject({ reason: "network" });
    vi.stubGlobal("fetch", answer(200, { handoffId: HANDOFF, url: "javascript:alert(1)" }));
    const error = await createHandoff(partner, {}).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(EmbedError);
    expect((error as EmbedError).reason).toBe("unexpected_response");
  });
});

describe("readCatalog", () => {
  it("reads once per page, keeps active practice areas and asks again after a failure", async () => {
    const body = {
      profession: "lawyer",
      specialties: {
        items: [
          { id: "a", label: "A", active: true },
          { id: "b", label: "B", active: false },
        ],
      },
      jurisdictions: { profession: "lawyer", items: [{ id: "US-CA", label: "California" }] },
    };
    const fetch = answer(200, body);
    vi.stubGlobal("fetch", fetch);
    const settings = { ...partner, apiOrigin: "https://catalog.example" };
    const catalog = await readCatalog(settings);
    await readCatalog(settings);
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch.mock.calls[0]?.[0]).toBe("https://catalog.example/v1/embed/catalog?profession=lawyer");
    expect(catalog.specialties.map((s) => s.id)).toEqual(["a"]);
    const failing = answer(403, { ok: false, error: { code: "denied", reason: "embed_origin_not_allowed" } });
    vi.stubGlobal("fetch", failing);
    const other = { ...partner, apiOrigin: "https://failing.example" };
    await expect(readCatalog(other)).rejects.toMatchObject({ reason: "embed_origin_not_allowed" });
    await expect(readCatalog(other)).rejects.toBeInstanceOf(EmbedError);
    expect(failing).toHaveBeenCalledTimes(2);
  });
});
