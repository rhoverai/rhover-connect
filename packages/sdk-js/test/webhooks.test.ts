import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { ConfigurationError, webhooks } from "../src/index.js";
import * as scheme from "../src/webhooks/scheme.js";

interface Vector {
  name: string;
  secret: string;
  id: string;
  timestamp: number;
  payload: string;
  signature: string;
  valid: boolean;
}

const fixture = JSON.parse(
  readFileSync(new URL("../../../testdata/webhooks/standard-webhooks-v1.json", import.meta.url), "utf8"),
) as { scheme: string; vectors: Vector[] };

const headersOf = (v: Vector) => ({
  "webhook-id": v.id,
  "webhook-timestamp": String(v.timestamp),
  "webhook-signature": v.signature,
});

describe("the provisional scheme's fixed vectors", () => {
  it("names the scheme the SDK implements", () => {
    expect(fixture.scheme).toBe(scheme.NAME);
    expect(webhooks.PROVISIONAL).toBe(true);
  });

  for (const v of fixture.vectors) {
    it(`${v.valid ? "accepts" : "rejects"}: ${v.name}`, async () => {
      const result = webhooks.verify({
        payload: v.payload,
        headers: headersOf(v),
        secret: v.secret,
        now: v.timestamp,
        replayStore: new webhooks.MemoryReplayStore(),
      });
      if (v.valid) {
        const delivery = await result;
        expect(delivery.id).toBe(v.id);
        expect(delivery.timestamp).toBe(v.timestamp);
        expect(delivery.payload).toEqual(JSON.parse(v.payload));
      } else {
        await expect(result).rejects.toMatchObject({ reason: "invalid_signature" });
      }
    });
  }

  it("signs the first valid vector exactly", async () => {
    for (const v of fixture.vectors.filter((x) => x.valid && !x.signature.includes(" "))) {
      const sig = await scheme.signature(
        scheme.secretKey(v.secret),
        v.id,
        v.timestamp,
        new TextEncoder().encode(v.payload),
      );
      expect(sig).toBe(v.signature);
    }
  });
});

describe("verify", () => {
  const v = fixture.vectors[1] as Vector;
  // A fresh store per call, as a freshly started receiver has, unless a test is about replays.
  const fresh = () => ({ replayStore: new webhooks.MemoryReplayStore() });

  it("accepts bytes and a Headers object", async () => {
    const delivery = await webhooks.verify({
      payload: new TextEncoder().encode(v.payload),
      headers: new Headers(headersOf(v)),
      secret: v.secret,
      now: v.timestamp + 10,
      ...fresh(),
    });
    expect(delivery.id).toBe(v.id);
  });

  it("refuses replays and future timestamps", async () => {
    const base = { payload: v.payload, headers: headersOf(v), secret: v.secret };
    await expect(webhooks.verify({ ...base, now: v.timestamp + 301 })).rejects.toMatchObject({
      reason: "timestamp_too_old",
    });
    await expect(webhooks.verify({ ...base, now: v.timestamp - 301 })).rejects.toMatchObject({
      reason: "timestamp_in_future",
    });
    expect((await webhooks.verify({ ...base, now: v.timestamp + 900, toleranceSeconds: 1000, ...fresh() })).id).toBe(
      v.id,
    );
  });

  it("refuses a tolerance that would switch the checks off", async () => {
    const base = { payload: v.payload, headers: headersOf(v), secret: v.secret };
    // Not a number compares false with everything: the age check and the replay store would both pass.
    const unset = Number(undefined); // what Number(process.env.UNSET) gives
    for (const toleranceSeconds of [unset, Infinity, 0, -300, webhooks.MAX_TOLERANCE_SECONDS + 1, "300", null]) {
      const claimed: string[] = [];
      const replayStore = { claim: (id: string) => claimed.push(id) > 0, release: () => undefined };
      for (let attempt = 0; attempt < 2; attempt++) {
        // An old delivery, sent twice: neither attempt may be accepted.
        const result = webhooks.verify({
          ...base,
          now: v.timestamp + 3 * 365 * 86400,
          toleranceSeconds: toleranceSeconds as number,
          replayStore,
        });
        await expect(result).rejects.toBeInstanceOf(ConfigurationError);
        await expect(result).rejects.toThrow(/toleranceSeconds/);
      }
      expect(claimed).toEqual([]);
    }
  });

  it("refuses a clock that is not a time, and gives the store whole seconds", async () => {
    const base = { payload: v.payload, headers: headersOf(v), secret: v.secret };
    for (const now of [Number.NaN, Infinity, "soon"]) {
      await expect(webhooks.verify({ ...base, now: now as number, ...fresh() })).rejects.toBeInstanceOf(
        ConfigurationError,
      );
    }
    const ttls: number[] = [];
    const replayStore = { claim: (_id: string, ttl: number) => ttls.push(ttl) > 0, release: () => undefined };
    await webhooks.verify({ ...base, now: v.timestamp, toleranceSeconds: 0.75, replayStore });
    expect(ttls).toEqual([2]);
  });

  it("refuses missing headers, a bad secret and a bad timestamp", async () => {
    const { "webhook-signature": _, ...unsigned } = headersOf(v);
    await expect(
      webhooks.verify({ payload: v.payload, headers: unsigned, secret: v.secret, now: v.timestamp }),
    ).rejects.toMatchObject({ reason: "missing_header" });
    await expect(
      webhooks.verify({ payload: v.payload, headers: headersOf(v), secret: "not-a-secret", now: v.timestamp }),
    ).rejects.toMatchObject({ reason: "invalid_secret" });
    await expect(
      webhooks.verify({
        payload: v.payload,
        headers: { ...headersOf(v), "webhook-timestamp": "soon" },
        secret: v.secret,
        now: v.timestamp,
      }),
    ).rejects.toMatchObject({ reason: "invalid_timestamp" });
    for (const stamp of ["\u00b2", "1".repeat(5000), "1".repeat(16)]) {
      await expect(
        webhooks.verify({
          payload: v.payload,
          headers: { ...headersOf(v), "webhook-timestamp": stamp },
          secret: v.secret,
          now: v.timestamp,
        }),
      ).rejects.toMatchObject({ reason: "invalid_timestamp" });
    }
    await expect(
      webhooks.verify({
        payload: v.payload,
        headers: { ...headersOf(v), "webhook-signature": "v1,!!!" },
        secret: v.secret,
        now: v.timestamp,
      }),
    ).rejects.toMatchObject({ reason: "invalid_signature" });
  });

  it("refuses a signed body that is not JSON", async () => {
    const key = scheme.secretKey(v.secret);
    const body = new TextEncoder().encode("not json");
    const signature = await scheme.signature(key, "evt_x", v.timestamp, body);
    await expect(
      webhooks.verify({
        payload: body,
        headers: { "webhook-id": "evt_x", "webhook-timestamp": String(v.timestamp), "webhook-signature": signature },
        secret: v.secret,
        now: v.timestamp,
      }),
    ).rejects.toMatchObject({ reason: "invalid_payload" });
  });
});

describe("replay protection", () => {
  const v = fixture.vectors[2] as Vector;
  const base = { payload: v.payload, headers: headersOf(v), secret: v.secret };

  it("refuses a repeated id as replayed, by default in this process's memory", async () => {
    expect((await webhooks.verify({ ...base, now: v.timestamp })).id).toBe(v.id);
    // The identical delivery captured and sent again, still inside the timestamp window.
    await expect(webhooks.verify({ ...base, now: v.timestamp + 60 })).rejects.toMatchObject({ reason: "replayed" });
    await webhooks.defaultReplayStore.release(v.id);
  });

  it("lets a repeat through after release (handling it failed)", async () => {
    const replayStore = new webhooks.MemoryReplayStore();
    await webhooks.verify({ ...base, now: v.timestamp, replayStore });
    replayStore.release(v.id);
    expect((await webhooks.verify({ ...base, now: v.timestamp, replayStore })).id).toBe(v.id);
  });

  it("claims only authentic, current deliveries, for twice the tolerance", async () => {
    const claims: Array<[string, number]> = [];
    const replayStore: webhooks.ReplayStore = {
      claim: async (id, ttl) => {
        claims.push([id, ttl]);
        return true;
      },
      release: () => {
        throw new Error("verify never releases");
      },
    };
    const forged = { ...headersOf(v), "webhook-signature": `v1,${"A".repeat(44)}` };
    await expect(webhooks.verify({ ...base, headers: forged, now: v.timestamp, replayStore })).rejects.toThrow();
    await expect(webhooks.verify({ ...base, now: v.timestamp + 301, replayStore })).rejects.toThrow();
    expect(claims).toEqual([]);
    await webhooks.verify({ ...base, now: v.timestamp, toleranceSeconds: 120, replayStore });
    expect(claims).toEqual([[v.id, 240]]);
  });

  it("forgets an id after its time", () => {
    const store = new webhooks.MemoryReplayStore();
    const realNow = Date.now;
    let clock = 1_000_000;
    Date.now = () => clock;
    try {
      expect(store.claim("evt_a", 600)).toBe(true);
      clock += 599_000;
      expect(store.claim("evt_a", 600)).toBe(false);
      clock += 2_000;
      expect(store.claim("evt_a", 600)).toBe(true);
    } finally {
      Date.now = realNow;
    }
  });
});
