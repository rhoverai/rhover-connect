import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { webhooks } from "../src/index.js";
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
      const result = webhooks.verify({ payload: v.payload, headers: headersOf(v), secret: v.secret, now: v.timestamp });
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

  it("accepts bytes and a Headers object", async () => {
    const delivery = await webhooks.verify({
      payload: new TextEncoder().encode(v.payload),
      headers: new Headers(headersOf(v)),
      secret: v.secret,
      now: v.timestamp + 10,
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
    expect((await webhooks.verify({ ...base, now: v.timestamp + 900, toleranceSeconds: 1000 })).id).toBe(v.id);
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
