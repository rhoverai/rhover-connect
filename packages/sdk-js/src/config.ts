/** Credentials, environments and the API origin. */

import { ConfigurationError } from "./errors.js";

/** Rhover's production API origin (the MCP server and the HTTP API share it). */
export const LIVE_ORIGIN = "https://mcp.rhover.ai";
export const DEFAULT_TIMEOUT_MS = 30_000;
export const DEFAULT_MAX_RETRIES = 2;

/** `live` (production) or `test` (the sandbox). */
export type Mode = "live" | "test";

// rho_<live|test>_<sk|pk>_ and 43 base62 characters (32 random bytes).
const KEY = /^rho_(live|test)_(sk|pk)_[0-9A-Za-z]{43}$/;
const KEY_START = /^rho_(live|test)_/;

/** What a key's text says: its mode (environment) and kind. */
export interface AppKey {
  mode: Mode;
  kind: "secret" | "publishable";
}

/** Read a key's mode and kind; never echoes the key in an error. */
export function parseKey(key: string | undefined): AppKey {
  if (typeof key !== "string" || key.trim() === "") {
    throw new ConfigurationError("No secret key: pass { secretKey } or set RHOVER_SECRET_KEY.");
  }
  const match = KEY.exec(key.trim());
  if (!match) {
    const start = KEY_START.exec(key.trim());
    const shown = start ? `${start[0]}...` : "a value that is not a Rhover key";
    throw new ConfigurationError(
      `The secret key is malformed (${shown}). A Rhover app key is rho_live_sk_ or rho_test_sk_ followed by 43 letters and digits; copy it again from the developer console.`,
    );
  }
  return { mode: match[1] === "live" ? "live" : "test", kind: match[2] === "sk" ? "secret" : "publishable" };
}

/** An environment variable, where the runtime has them (Node, Deno with permission, Bun). */
export function env(name: string): string | undefined {
  const g = globalThis as { process?: { env?: Record<string, string | undefined> } };
  try {
    const value = g.process?.env?.[name];
    return value === "" ? undefined : value;
  } catch {
    return undefined;
  }
}

/**
 * Whether this code runs in a web page or a browser worker. Server runtimes
 * (Node, Deno, Bun, Cloudflare Workers and other edge runtimes) are not
 * browsers.
 */
export function inBrowser(): boolean {
  const g = globalThis as Record<string, unknown>;
  if (typeof g.window !== "undefined" && typeof g.document !== "undefined" && typeof g.navigator !== "undefined") {
    return true;
  }
  // Dedicated, shared and service workers in browsers.
  return typeof g.importScripts === "function" && typeof g.WorkerGlobalScope !== "undefined";
}

export function refuseBrowser(what: string): void {
  if (inBrowser()) {
    throw new ConfigurationError(
      `Refusing to use ${what} in a browser: anyone who opens the page could read it. Call Rhover from your server; web pages use Rhover's embeddable components instead.`,
    );
  }
}

/** The API origin to call: given, from RHOVER_BASE_URL, or production for live credentials. */
export function resolveBaseUrl(baseUrl: string | undefined, mode: Mode, credential: string): string {
  const chosen = baseUrl ?? env("RHOVER_BASE_URL");
  if (chosen === undefined) {
    if (mode === "live") return LIVE_ORIGIN;
    throw new ConfigurationError(
      `A test ${credential} works only on Rhover's sandbox. Pass { baseUrl } (or set RHOVER_BASE_URL) to the sandbox API origin shown in the developer console.`,
    );
  }
  const url = checkBaseUrl(chosen);
  if (mode === "test" && url === LIVE_ORIGIN) {
    throw new ConfigurationError(
      `A test ${credential} (rho_test_) cannot call production (${LIVE_ORIGIN}); use the sandbox API origin, or a live key.`,
    );
  }
  return url;
}

/** An https origin (optionally with a path prefix), or http on a loopback address for local mocks. */
export function checkBaseUrl(value: string): string {
  let url: URL;
  try {
    url = new URL(value.trim());
  } catch {
    throw new ConfigurationError(`baseUrl must be an http(s) URL, got ${JSON.stringify(value)}.`);
  }
  if (url.protocol !== "https:" && url.protocol !== "http:") {
    throw new ConfigurationError(`baseUrl must be an http(s) URL, got ${JSON.stringify(value)}.`);
  }
  if (url.username || url.password || url.search || url.hash) {
    throw new ConfigurationError("baseUrl may not carry user information, a query or a fragment.");
  }
  if (url.protocol === "http:" && !loopback(url.hostname)) {
    throw new ConfigurationError(
      "baseUrl must use https: credentials are never sent over plain http except to this machine (loopback).",
    );
  }
  return `${url.protocol}//${url.host}${url.pathname.replace(/\/+$/, "")}`;
}

export function loopback(host: string): boolean {
  const h = host.replace(/^\[|\]$/g, "");
  return h === "localhost" || h === "::1" || /^127(\.\d{1,3}){3}$/.test(h);
}

/**
 * A fresh operationId (a random UUID, version 4) for a new action. Reuse it
 * only to repeat the identical request: Rhover answers a repeat with the
 * first result instead of acting twice.
 */
export function newOperationId(): string {
  return globalThis.crypto.randomUUID();
}
