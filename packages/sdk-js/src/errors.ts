/**
 * Errors the SDK throws.
 *
 * `RhoverError` is the base of everything. Rhover's own failures,
 * `{"ok": false, "error": {code, reason, message, field, next, recovery,
 * retryAfterSeconds}}`, become an `APIError` subclass chosen by `code`; an
 * unknown code is a plain `APIError`, so a new code on the server never breaks
 * a client.
 */

import type { FailureCode } from "./generated/operations.js";

/** Base class of every error this SDK throws. */
export class RhoverError extends Error {
  override name = "RhoverError";
}

/** The client was set up in a way that cannot work (thrown before any request). */
export class ConfigurationError extends RhoverError {
  override name = "ConfigurationError";
}

/** No answer from Rhover: the connection failed or broke. */
export class RhoverConnectionError extends RhoverError {
  override name = "RhoverConnectionError";
}

/** No answer from Rhover within the timeout. */
export class RhoverTimeoutError extends RhoverConnectionError {
  override name = "RhoverTimeoutError";
}

/** A `next` continuation: an operation and its input, or a link for the person to open on Rhover. */
export type Next = { operation: string; input: Record<string, unknown>; url?: string } | { url: string };

/** The `error` object of Rhover's failure body. */
export interface FailureDetail {
  code: FailureCode | (string & {});
  recovery?: string;
  reason?: string;
  /** Written to be shown to the person, when present. */
  message?: string;
  field?: string;
  next?: Next;
  retryAfterSeconds?: number;
}

/** What an `APIError` is made from. */
export interface APIErrorInit {
  status: number | null;
  operation: string | null;
  failure?: FailureDetail | null;
  retryAfterSeconds?: number | null;
  body?: unknown;
  description?: string;
}

/**
 * A failure answered by Rhover. `failure.message` is written to be shown to
 * the person; `next` is the actionable continuation; `recovery` is stable
 * guidance for code.
 */
export class APIError extends RhoverError {
  override name = "APIError";
  /** HTTP status, or null when the SDK refused the call before sending it. */
  readonly status: number | null;
  /** The operation called. */
  readonly operation: string | null;
  readonly code: FailureCode | (string & {}) | null;
  readonly reason: string | null;
  readonly field: string | null;
  readonly next: Next | null;
  readonly recovery: string | null;
  /** Seconds to wait before sending the same request again (body or `Retry-After`). */
  readonly retryAfterSeconds: number | null;
  /** Rhover's failure detail, as sent. */
  readonly failure: FailureDetail | null;
  /** The parsed response body. */
  readonly body: unknown;

  constructor(init: APIErrorInit) {
    super(describe(init));
    const f = init.failure ?? null;
    this.status = init.status;
    this.operation = init.operation;
    this.failure = f;
    this.code = f?.code ?? null;
    this.reason = f?.reason ?? null;
    this.field = f?.field ?? null;
    this.next = f?.next ?? null;
    this.recovery = f?.recovery ?? null;
    this.retryAfterSeconds = f?.retryAfterSeconds ?? init.retryAfterSeconds ?? null;
    this.body = init.body;
  }
}

function describe(init: APIErrorInit): string {
  const f = init.failure;
  let head = f?.code ?? `HTTP ${init.status}`;
  if (f?.reason) head += ` (${f.reason})`;
  if (init.operation) head = `${init.operation}: ${head}`;
  const detail = f?.message ?? f?.recovery ?? init.description;
  return detail ? `${head}: ${detail}` : head;
}

/** `unsupported_representative_action`: no one may do this for the person. */
export class UnsupportedRepresentativeActionError extends APIError {
  override name = "UnsupportedRepresentativeActionError";
}
/** `invalid_input`: the input, an id in it or a header was refused; see `field` and `reason`. */
export class InvalidInputError extends APIError {
  override name = "InvalidInputError";
}
/** `authentication_required`: no valid credential (an unknown, revoked or expired key or token). */
export class AuthenticationRequiredError extends APIError {
  override name = "AuthenticationRequiredError";
}
/** `denied`: the credential is valid but may not do this; `reason` says why. */
export class DeniedError extends APIError {
  override name = "DeniedError";
}
/** `grant_required`: the person has not allowed this app for the operation. */
export class GrantRequiredError extends APIError {
  override name = "GrantRequiredError";
}
/** `stale_version`: the record changed since it was read; read it again. */
export class StaleVersionError extends APIError {
  override name = "StaleVersionError";
}
/** `operation_conflict`: the `operationId` was already used with a different input. */
export class OperationConflictError extends APIError {
  override name = "OperationConflictError";
}
/** `expired`: a preview, link or approval ended; start again from `next`. */
export class ExpiredError extends APIError {
  override name = "ExpiredError";
}
/** `human_action_required`: the person must act on Rhover; `next.url` is where. */
export class HumanActionRequiredError extends APIError {
  override name = "HumanActionRequiredError";
}
/** `unavailable`: the feature is off or Rhover is restarting. */
export class UnavailableError extends APIError {
  override name = "UnavailableError";
}
/** `rate_limited`: wait `retryAfterSeconds`, then send the same request again. */
export class RateLimitedError extends APIError {
  override name = "RateLimitedError";
}
/** `uncertain`: the outcome is unknown; repeat the identical request or read its operation. */
export class UncertainError extends APIError {
  override name = "UncertainError";
}
/** `approval_mismatch`: the confirmation does not match what the person approved. */
export class ApprovalMismatchError extends APIError {
  override name = "ApprovalMismatchError";
}
/** `lawyer_unavailable`: the chosen lawyer can no longer take the request. */
export class LawyerUnavailableError extends APIError {
  override name = "LawyerUnavailableError";
}
/** Rhover answered something that is not its documented JSON (for example a proxy's page). */
export class UnexpectedResponseError extends APIError {
  override name = "UnexpectedResponseError";
}

/** The error class for each documented failure code. */
export const ERRORS_BY_CODE: Readonly<Record<FailureCode, new (init: APIErrorInit) => APIError>> = {
  unsupported_representative_action: UnsupportedRepresentativeActionError,
  invalid_input: InvalidInputError,
  authentication_required: AuthenticationRequiredError,
  denied: DeniedError,
  grant_required: GrantRequiredError,
  stale_version: StaleVersionError,
  operation_conflict: OperationConflictError,
  expired: ExpiredError,
  human_action_required: HumanActionRequiredError,
  unavailable: UnavailableError,
  rate_limited: RateLimitedError,
  uncertain: UncertainError,
  approval_mismatch: ApprovalMismatchError,
  lawyer_unavailable: LawyerUnavailableError,
};

/** The typed error for a non-2xx answer. */
export function failureFromResponse(
  status: number,
  operation: string,
  body: unknown,
  retryAfterHeader: string | null,
): APIError {
  const retryAfterSeconds = seconds(retryAfterHeader);
  const error =
    isRecord(body) && body.ok === false && isRecord(body.error) && typeof body.error.code === "string"
      ? body.error
      : null;
  if (error === null) {
    return new UnexpectedResponseError({
      status,
      operation,
      retryAfterSeconds,
      body,
      description: `Rhover answered HTTP ${status} without its failure body.`,
    });
  }
  const failure: FailureDetail = { code: error.code as string };
  for (const key of ["recovery", "reason", "message", "field"] as const) {
    if (typeof error[key] === "string") failure[key] = error[key] as string;
  }
  if (isRecord(error.next)) failure.next = error.next as Next;
  if (Number.isInteger(error.retryAfterSeconds)) failure.retryAfterSeconds = error.retryAfterSeconds as number;
  const Cls = (ERRORS_BY_CODE as Record<string, new (init: APIErrorInit) => APIError>)[failure.code] ?? APIError;
  return new Cls({ status, operation, failure, retryAfterSeconds, body });
}

function seconds(header: string | null): number | null {
  if (header === null || !/^\s*\d+\s*$/.test(header)) return null;
  return Number.parseInt(header, 10);
}

export function isRecord(v: unknown): v is Record<string, unknown> {
  return typeof v === "object" && v !== null && !Array.isArray(v);
}
