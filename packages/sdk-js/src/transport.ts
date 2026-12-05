/** What both clients share: requests, answers, retries and pagination. */

import { newOperationId } from "./config.js";
import {
  APIError,
  AuthenticationRequiredError,
  ConfigurationError,
  failureFromResponse,
  InvalidInputError,
  isRecord,
  type Next,
  RhoverConnectionError,
  RhoverTimeoutError,
  UnexpectedResponseError,
} from "./errors.js";
import { CONTRACT_VERSION, type OperationInfo } from "./generated/operations.js";
import type { RequestOptions } from "./options.js";
import { VERSION } from "./version.js";

/** The longest wait the SDK sleeps through on its own; a longer `retryAfterSeconds` is thrown for the caller. */
export const MAX_RETRY_WAIT_SECONDS = 60;
const BACKOFF_BASE = 0.5;
const BACKOFF_CAP = 8;
const RETRY_STATUSES = new Set([500, 502, 503, 504]);

export interface TransportConfig {
  baseUrl: string;
  timeoutMs: number;
  maxRetries: number;
  fetch: typeof fetch;
  token: () => string | Promise<string>;
  /** A fresh token after Rhover refused `rejected` as expired or revoked; absent, the refusal is thrown. */
  refreshToken?: ((rejected: string) => Promise<string>) | undefined;
  operations: Readonly<Record<string, OperationInfo>>;
  clientName: string;
}

export class Transport {
  constructor(readonly config: TransportConfig) {}

  async call(operation: string, input: unknown, options: RequestOptions = {}): Promise<unknown> {
    const info = this.config.operations[operation];
    if (info === undefined) {
      throw new ConfigurationError(
        `${JSON.stringify(operation)} is not an operation of the ${this.config.clientName} (known: ${Object.keys(this.config.operations).join(", ")}).`,
      );
    }
    const body = encode(operation, info, input);
    const maxRetries = checkRetries(options.maxRetries ?? this.config.maxRetries);
    const timeoutMs = options.timeoutMs ?? this.config.timeoutMs;
    const url = this.config.baseUrl + info.path;
    let refreshed: string | null = null;
    for (let attempt = 0; ; attempt++) {
      options.signal?.throwIfAborted();
      const token = refreshed ?? (await this.config.token());
      let error: unknown;
      try {
        return await this.send(operation, url, body, token, timeoutMs, options.signal);
      } catch (e) {
        error = e;
      }
      if (options.signal?.aborted) throw error;
      if (error instanceof AuthenticationRequiredError && this.config.refreshToken && refreshed === null) {
        // Once per call: the repeat sends the same body (and operationId) with the new token.
        refreshed = await this.config.refreshToken(token);
        attempt--;
        continue;
      }
      const delay = retryDelay(info, attempt, maxRetries, error);
      if (delay === null) throw error;
      await sleep(delay * 1000, options.signal);
    }
  }

  async *paginate(operation: string, input: unknown, options: RequestOptions = {}): AsyncGenerator<unknown> {
    if (!this.config.operations[operation]?.paginated) {
      throw new ConfigurationError(`${operation} is not cursor-paginated.`);
    }
    let page: Record<string, unknown> | null = isRecord(input) ? input : {};
    while (page !== null) {
      const output = await this.call(operation, page, options);
      const items = isRecord(output) ? output.items : undefined;
      if (!Array.isArray(items)) {
        throw new UnexpectedResponseError({ status: 200, operation, description: "A page without an items list." });
      }
      yield* items;
      page =
        isRecord(output) && output.hasMore === true && typeof output.cursor === "string" && output.cursor !== ""
          ? { ...page, cursor: output.cursor }
          : null;
    }
  }

  private async send(
    operation: string,
    url: string,
    body: string,
    token: string,
    timeoutMs: number,
    signal: AbortSignal | undefined,
  ): Promise<unknown> {
    const timeout = AbortSignal.timeout(timeoutMs);
    const combined = signal ? AbortSignal.any([signal, timeout]) : timeout;
    let response: Response;
    try {
      response = await this.config.fetch(url, {
        method: "POST",
        headers: headers(token),
        body,
        redirect: "manual",
        signal: combined,
      });
    } catch (e) {
      if (signal?.aborted) throw signal.reason ?? e;
      if (timeout.aborted) {
        throw new RhoverTimeoutError(`${operation}: no answer from Rhover within ${timeoutMs} ms.`, { cause: e });
      }
      throw new RhoverConnectionError(`${operation}: could not reach Rhover (${describe(e)}).`, { cause: e });
    }
    let text: string;
    try {
      text = await response.text();
    } catch (e) {
      throw new RhoverConnectionError(`${operation}: the answer broke off (${describe(e)}).`, { cause: e });
    }
    let parsed: unknown;
    try {
      parsed = text === "" ? undefined : JSON.parse(text);
    } catch {
      parsed = undefined;
    }
    if (response.status >= 200 && response.status < 300) {
      if (parsed === undefined) {
        throw new UnexpectedResponseError({
          status: response.status,
          operation,
          description: "Rhover answered without a JSON body.",
        });
      }
      return parsed;
    }
    throw failureFromResponse(response.status, operation, parsed ?? text, response.headers.get("Retry-After"));
  }
}

export function headers(token: string): Record<string, string> {
  return {
    Authorization: `Bearer ${token}`,
    "Content-Type": "application/json",
    Accept: "application/json",
    "Rhover-Contract-Version": CONTRACT_VERSION,
    "User-Agent": `rhover-sdk-js/${VERSION}`,
  };
}

function encode(operation: string, info: OperationInfo, input: unknown): string {
  if (!isRecord(input)) {
    throw new ConfigurationError(`${operation}: the input must be an object.`);
  }
  const body = JSON.stringify(
    info.autoOperationId && input.operationId === undefined ? { ...input, operationId: newOperationId() } : input,
  );
  const size = new TextEncoder().encode(body).byteLength;
  if (size > info.maxBodyBytes) {
    throw new InvalidInputError({
      status: null,
      operation,
      failure: {
        code: "invalid_input",
        reason: "request_too_large",
        message: `The request body is ${size} bytes; ${operation} accepts at most ${info.maxBodyBytes}.`,
      },
    });
  }
  return body;
}

/**
 * Seconds to wait before repeating the request, or null to give up.
 *
 * - `rate_limited` (429) is refused before anything runs, so every operation
 *   may repeat it, after `retryAfterSeconds`.
 * - Lost answers (connection errors, timeouts), `uncertain`, a gateway's 5xx
 *   and `unavailable` with `Retry-After` are repeated only for idempotent
 *   operations: reads, and mutations that carry a required `operationId`
 *   (Rhover answers a repeat with the first result). The repeat sends the
 *   identical body.
 */
export function retryDelay(info: OperationInfo, attempt: number, maxRetries: number, error: unknown): number | null {
  if (attempt >= maxRetries) return null;
  if (error instanceof APIError) {
    if (error.code === "rate_limited" || error.status === 429) {
      const wait = error.retryAfterSeconds ?? backoff(attempt);
      return wait <= MAX_RETRY_WAIT_SECONDS ? wait : null;
    }
    if (!info.idempotent) return null;
    if (error.code === "unavailable") {
      // Restarting or busy says when to come back; a feature that is off does not.
      if (error.retryAfterSeconds === null) return null;
      return error.retryAfterSeconds <= MAX_RETRY_WAIT_SECONDS ? error.retryAfterSeconds : null;
    }
    if (
      error.code === "uncertain" ||
      (error.code === null && error.status !== null && RETRY_STATUSES.has(error.status))
    ) {
      return backoff(attempt);
    }
    return null;
  }
  if (error instanceof RhoverConnectionError) {
    return info.idempotent ? backoff(attempt) : null;
  }
  return null;
}

/** Exponential backoff with jitter: about 0.5 s, 1 s, 2 s ... capped at 8 s. */
export function backoff(attempt: number): number {
  return Math.min(BACKOFF_BASE * 2 ** attempt, BACKOFF_CAP) * (0.5 + Math.random() / 2);
}

export function checkRetries(n: number): number {
  if (!Number.isInteger(n) || n < 0) {
    throw new ConfigurationError("maxRetries must be a whole number of 0 or more.");
  }
  return n;
}

/** Split a `next` continuation into its operation and input. */
export function nextStep(next: Next | Record<string, unknown> | unknown): {
  operation: string;
  input: Record<string, unknown>;
} {
  if (!isRecord(next)) {
    throw new ConfigurationError("follow() takes a next object: { operation, input }.");
  }
  if (typeof next.operation !== "string") {
    if (typeof next.url === "string") {
      throw new ConfigurationError(
        "This next step is a link for the person to open on Rhover (next.url); code cannot follow it.",
      );
    }
    throw new ConfigurationError("follow() takes a next object with an operation and an input.");
  }
  return { operation: next.operation, input: isRecord(next.input) ? next.input : {} };
}

function sleep(ms: number, signal: AbortSignal | undefined): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal?.aborted) {
      reject(signal.reason);
      return;
    }
    const timer = setTimeout(() => {
      signal?.removeEventListener("abort", onAbort);
      resolve();
    }, ms);
    const onAbort = () => {
      clearTimeout(timer);
      reject(signal?.reason);
    };
    signal?.addEventListener("abort", onAbort, { once: true });
  });
}

function describe(e: unknown): string {
  if (e instanceof Error) {
    const cause = e.cause instanceof Error ? `: ${e.cause.message}` : "";
    return `${e.name}: ${e.message}${cause}`;
  }
  return String(e);
}
