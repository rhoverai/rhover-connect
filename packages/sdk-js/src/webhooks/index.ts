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
 * delivery whenever `verify` throws. Replay protection is built in: `verify`
 * refuses a delivery whose timestamp is more than `toleranceSeconds` from now
 * (`timestamp_too_old`, `timestamp_in_future`), and one whose `webhook-id` it
 * has already accepted within twice the tolerance (`replayed`), using a
 * `ReplayStore`. A captured delivery therefore cannot be replayed at any time.
 *
 * The default store, `defaultReplayStore`, keeps ids in this process's memory
 * only: it forgets them on restart and other processes do not see them. With
 * more than one process, or to survive restarts, pass a `replayStore` backed
 * by your database or Redis (see `ReplayStore`).
 *
 * Rhover repeats a delivery with the same id, with a fresh timestamp, until
 * your endpoint answers 2xx. Answer 2xx to `replayed` (you already accepted
 * it), and if handling an accepted delivery fails, `release` its id before
 * answering 5xx so the repeat is accepted. Deduplication covers only repeats
 * within twice the tolerance (10 minutes by default): a later repeat, after an
 * answer of yours was lost, is accepted again, so keep your handling
 * idempotent. A store of yours may keep ids longer than the `ttlSeconds` it
 * receives.
 */

import { ConfigurationError, RhoverError } from "../errors.js";
import * as scheme from "./scheme.js";

/** Seconds a delivery's timestamp may differ from now. */
export const DEFAULT_TOLERANCE_SECONDS = 300;
/** The largest `toleranceSeconds` that `verify` accepts: one hour. */
export const MAX_TOLERANCE_SECONDS = 3600;
/** True while the signing scheme awaits D-285. */
export const PROVISIONAL = scheme.PROVISIONAL;

export type WebhookVerificationReason =
  | "missing_header"
  | "invalid_timestamp"
  | "timestamp_too_old"
  | "timestamp_in_future"
  | "invalid_signature"
  | "invalid_secret"
  | "invalid_payload"
  | "replayed";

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

/**
 * Where `verify` remembers the ids of accepted deliveries.
 *
 * Implement it over shared storage to cover every process of your receiver:
 * in Redis, `claim` is `SET <prefix><id> 1 NX EX <ttlSeconds>` (true when it
 * answered OK) and `release` is `DEL <prefix><id>`; in SQL, an insert into a
 * table keyed by id with an expiry column, ignoring conflicts with unexpired
 * rows.
 */
export interface ReplayStore {
  /**
   * Record `id` for `ttlSeconds` (always at least twice the timestamp
   * tolerance; the store may keep it longer, to refuse Rhover's later repeats
   * too) and return true, or return false when it is already recorded and has
   * not expired. Must be atomic: of two concurrent claims of one id, only one
   * returns true.
   */
  claim(id: string, ttlSeconds: number): boolean | Promise<boolean>;
  /** Forget `id`, so a repeat of the delivery is accepted again (after handling it failed). */
  release(id: string): void | Promise<void>;
}

/** A `ReplayStore` in this process's memory: per process only, and forgotten on restart. */
export class MemoryReplayStore implements ReplayStore {
  readonly #expiry = new Map<string, number>();

  claim(id: string, ttlSeconds: number): boolean {
    const now = Date.now();
    for (const [key, until] of this.#expiry) {
      if (until > now) break;
      this.#expiry.delete(key);
    }
    const until = this.#expiry.get(id);
    if (until !== undefined && until > now) return false;
    this.#expiry.delete(id);
    this.#expiry.set(id, now + ttlSeconds * 1000);
    return true;
  }

  release(id: string): void {
    this.#expiry.delete(id);
  }
}

/** The store `verify` uses unless you pass `replayStore`: this process's memory only. */
export const defaultReplayStore: ReplayStore = new MemoryReplayStore();

/** A verified delivery. */
export interface WebhookDelivery {
  /** The delivery's id, now recorded in the replay store. */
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
  /**
   * Seconds a delivery's timestamp may differ from now (default 300): a number above 0 and at most
   * `MAX_TOLERANCE_SECONDS`. Anything else, such as `NaN` from an unset environment variable, is a
   * `ConfigurationError`, never a check that is silently skipped.
   */
  toleranceSeconds?: number;
  /** Where accepted ids are remembered (default `defaultReplayStore`, this process only). */
  replayStore?: ReplayStore;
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

/** The tolerance to check with; a value that would switch the age or replay check off is refused. */
function checkTolerance(value: unknown): number {
  if (value === undefined) return DEFAULT_TOLERANCE_SECONDS;
  if (typeof value !== "number" || !Number.isFinite(value) || value <= 0 || value > MAX_TOLERANCE_SECONDS) {
    throw new ConfigurationError(
      `toleranceSeconds must be a number of seconds above 0 and at most ${MAX_TOLERANCE_SECONDS}, got ${String(value)}.`,
    );
  }
  return value;
}

function checkNow(value: unknown): number {
  if (value === undefined) return Math.floor(Date.now() / 1000);
  if (typeof value !== "number" || !Number.isFinite(value)) {
    throw new ConfigurationError(`now must be the time in Unix seconds, got ${String(value)}.`);
  }
  return value;
}

/** Check a delivery's signature, timestamp and id, record the id, and return the delivery parsed. */
export async function verify(options: VerifyOptions): Promise<WebhookDelivery> {
  // Settings first: a mistake in them fails every call, not only some deliveries.
  const tolerance = checkTolerance(options.toleranceSeconds);
  const now = checkNow(options.now);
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
  if (!/^[0-9]{1,15}$/.test(stamp)) {
    throw new WebhookVerificationError("invalid_timestamp", "The webhook-timestamp is not Unix seconds.");
  }
  const timestamp = Number.parseInt(stamp, 10);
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
  const store = options.replayStore ?? defaultReplayStore;
  if (!(await store.claim(id, Math.ceil(2 * tolerance)))) {
    throw new WebhookVerificationError("replayed", "This delivery was already accepted; answer 2xx and skip it.");
  }
  return { id, timestamp, payload };
}
