import { inject } from "vitest";

const BASE62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz";

/** A well-formed app key made up at run time (never a real key). */
export function key(mode: "live" | "test" = "test", kind: "sk" | "pk" = "sk"): string {
  let body = "";
  for (let i = 0; i < 43; i++) body += BASE62[Math.floor(Math.random() * 62)];
  return `rho_${mode}_${kind}_${body}`;
}

export function mockUrl(): string {
  return inject("mockUrl");
}

export interface Recorded {
  path: string;
  headers: Record<string, string>;
  body: string;
  operation: string | null;
  family: string | null;
}

export async function reset(): Promise<void> {
  await fetch(`${mockUrl()}/__mock/reset`, { method: "POST" });
}

export async function requests(): Promise<Recorded[]> {
  return (await (await fetch(`${mockUrl()}/__mock/requests`)).json()) as Recorded[];
}

export type Fault = { status: number; body: unknown; headers?: Record<string, string> } | { drop: true };

export async function fault(family: "app" | "person", operation: string, ...responses: Fault[]): Promise<void> {
  await fetch(`${mockUrl()}/__mock/faults`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ family, operation, responses }),
  });
}

export function failure(code: string, extra: Record<string, unknown> = {}): { ok: false; error: unknown } {
  return { ok: false, error: { code, recovery: "Test failure.", ...extra } };
}

/** From now on Rhover refuses this access token, as once it expired. */
export async function expire(accessToken: string): Promise<void> {
  await fetch(`${mockUrl()}/__mock/expire`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ accessToken }),
  });
}

/** From now on the token endpoint keeps each refresh token and answers a refresh without a new one. */
export async function keepRefreshTokens(): Promise<void> {
  await fetch(`${mockUrl()}/__mock/keep-refresh-tokens`, { method: "POST" });
}
