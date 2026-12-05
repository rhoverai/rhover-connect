/**
 * Verify Rhover webhook deliveries.
 *
 * **Provisional.** Rhover's webhook signing scheme is being specified in
 * design note D-285 and is not approved yet. `verify` is the interface the
 * SDK will keep; the scheme behind it (`./scheme.ts`, the Standard Webhooks
 * scheme) may change before Rhover sends its first webhook. Do not rely on the
 * exact headers or signature format yet.
 *
 * Pass the raw request body, exactly the bytes received, and reject a
 * delivery whenever `verify` throws. `verify` refuses deliveries whose
 * timestamp is more than `toleranceSeconds` from now (replay protection);
 * also store each delivery's `id` and ignore one you have already handled,
 * because a delivery can arrive more than once.
 */

import { RhoverError } from "../errors.js";
import * as scheme from "./scheme.js";

/** Seconds a delivery's timestamp may differ from now. */
export const DEFAULT_TOLERANCE_SECONDS = 300;
/** True while the signing scheme awaits D-285. */
export const PROVISIONAL = scheme.PROVISIONAL;

export type WebhookVerificationReason =
  | "missing_header"
  | "invalid_timestamp"
  | "timestamp_too_old"
  | "timestamp_in_future"
  | "invalid_signature"
  | "invalid_secret"
  | "invalid_payload";

/** The delivery is not a valid, current Rhover delivery: answer 400 and do not process it. */
export class WebhookVerificationError extends RhoverError {
  override name = "WebhookVerificationError";
  constructor(
    readonly reason: WebhookVerificationReason,
    message: string,
  ) {
    super(message);
  }
}

/** A verified delivery. */
export interface WebhookDelivery {
  /** The delivery's id: deduplicate on it. */
  id: string;
  /** When Rhover signed it (Unix seconds). */
  timestamp: number;
  /** The parsed JSON body. */
  payload: unknown;
}

/** Request headers: a `Headers`, or a plain object such as Node's `req.headers`. */
export type HeadersLike = Headers | Record<string, string | readonly string[] | undefined>;

export interface VerifyOptions {
  /** The raw body, exactly as received. */
  payload: string | Uint8Array;
  headers: HeadersLike;
  /** The endpoint's signing secret (`whsec_...`). */
  secret: string;
  toleranceSeconds?: number;
  /** For tests: the current time in Unix seconds. */
  now?: number;
}

function header(headers: HeadersLike, name: string): string | undefined {
  if (typeof (headers as Headers).get === "function") {
    return (headers as Headers).get(name) ?? undefined;
  }
  for (const [key, value] of Object.entries(headers as Record<string, string | readonly string[] | undefined>)) {
    if (key.toLowerCase() === name) return Array.isArray(value) ? value.join(" ") : (value as string | undefined);
  }
  return undefined;
}

/** Check a delivery's signature and timestamp and return it parsed. */
export async function verify(options: VerifyOptions): Promise<WebhookDelivery> {
  const body = typeof options.payload === "string" ? new TextEncoder().encode(options.payload) : options.payload;
  const id = header(options.headers, scheme.ID_HEADER);
  const stamp = header(options.headers, scheme.TIMESTAMP_HEADER);
  const signature = header(options.headers, scheme.SIGNATURE_HEADER);
  if (!id || !stamp || !signature) {
    throw new WebhookVerificationError("missing_header", "The delivery lacks its webhook-id, timestamp or signature.");
  }
  let key: Uint8Array<ArrayBuffer>;
  try {
    key = scheme.secretKey(options.secret);
  } catch (e) {
    throw new WebhookVerificationError(
      "invalid_secret",
      `Check the endpoint's signing secret: ${(e as Error).message}.`,
    );
  }
  if (!/^\d+$/.test(stamp)) {
    throw new WebhookVerificationError("invalid_timestamp", "The webhook-timestamp is not Unix seconds.");
  }
  const timestamp = Number.parseInt(stamp, 10);
  const now = options.now ?? Math.floor(Date.now() / 1000);
  const tolerance = options.toleranceSeconds ?? DEFAULT_TOLERANCE_SECONDS;
  if (timestamp < now - tolerance) {
    throw new WebhookVerificationError("timestamp_too_old", "The delivery is too old; it may be a replay.");
  }
  if (timestamp > now + tolerance) {
    throw new WebhookVerificationError("timestamp_in_future", "The delivery's timestamp is in the future.");
  }
  if (!(await scheme.matches(key, id, timestamp, body, signature))) {
    throw new WebhookVerificationError("invalid_signature", "No signature matches this delivery.");
  }
  let payload: unknown;
  try {
    payload = JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(body));
  } catch {
    throw new WebhookVerificationError("invalid_payload", "The signed body is not JSON.");
  }
  return { id, timestamp, payload };
}
