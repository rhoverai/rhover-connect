/**
 * What an element's attributes say: where its handoff comes from, which API
 * it calls and which catalog ids it preselects. Pure functions, no DOM.
 */

/** Rhover's production API origin; the embed routes live under `/v1/embed/`. */
export const LIVE_API_ORIGIN = "https://mcp.rhover.ai";
export const DEFAULT_PROFESSION = "lawyer";
export const DEFAULT_LABEL = "Request an introduction on Rhover";
export const MAX_LABEL = 60;

const PUBLISHABLE = /^rho_(live|test)_pk_[0-9A-Za-z]{43}$/;
const SECRET = /^rho_(live|test)_sk_/;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const CATALOG_ID = /^[a-z][a-z0-9_]{1,63}$/;
const JURISDICTION_ID = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$/;
const HANDOFF_ID = /^hof_[0-9A-Za-z]{43}$/;

/**
 * A reason an element cannot work as configured. Shown to the developer in
 * the console and as `rhover:error`; the visitor sees no broken button.
 */
export class ConfigError extends Error {
  readonly reason: string;
  constructor(reason: string, message: string) {
    super(message);
    this.reason = reason;
  }
}

/** Where a handoff comes from: a partner app's publishable key, or a Website link. */
export type Source =
  | { kind: "partner"; key: string; mode: "live" | "test" }
  | { kind: "website_link"; publicReference: string };

export interface Settings {
  source: Source;
  apiOrigin: string;
  profession: string | undefined;
  practiceArea: string | undefined;
  jurisdiction: string | undefined;
}

/** Attribute values as `getAttribute` returns them. */
export type Attributes = Record<string, string | null>;

export function loopback(host: string): boolean {
  return host === "localhost" || host === "[::1]" || /^127(\.\d{1,3}){3}$/.test(host);
}

/** An origin (`scheme://host[:port]`) from `api-origin`: https, or http on this machine for local mocks. */
export function checkOrigin(value: string): string {
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    throw new ConfigError("invalid_api_origin", "api-origin must be an origin: a scheme, a host and an optional port.");
  }
  const plain = url.pathname === "/" && !url.search && !url.hash && !url.username && !url.password;
  const scheme = url.protocol === "https:" || (url.protocol === "http:" && loopback(url.hostname));
  if (!plain || !scheme) {
    throw new ConfigError(
      "invalid_api_origin",
      "api-origin must be an https origin (or http on localhost) with no path, query or credentials.",
    );
  }
  return url.origin;
}

/** The source and API origin an element's attributes describe; throws `ConfigError`. */
export function readSettings(attrs: Attributes, partnerOnly: boolean): Settings {
  const key = attrs["publishable-key"]?.trim() || undefined;
  const link = attrs["website-link"]?.trim() || undefined;
  if (key && SECRET.test(key)) {
    throw new ConfigError(
      "secret_key_refused",
      "This is a secret key (rho_..._sk_): it must never be in a web page. Revoke it in the developer console now, and use the app's publishable key (rho_..._pk_).",
    );
  }
  if (key && link) {
    throw new ConfigError("invalid_source", "Use publishable-key or website-link, not both.");
  }
  let source: Source;
  if (key) {
    const match = PUBLISHABLE.exec(key);
    if (!match) {
      throw new ConfigError(
        "invalid_publishable_key",
        "publishable-key is malformed: copy the app's publishable key (rho_live_pk_ or rho_test_pk_ and 43 letters and digits) from the developer console.",
      );
    }
    source = { kind: "partner", key, mode: match[1] === "live" ? "live" : "test" };
  } else if (link) {
    if (partnerOnly) {
      throw new ConfigError(
        "partner_only",
        "This element needs a partner app's publishable-key; a Website link only works with <rhover-button>.",
      );
    }
    if (!UUID.test(link)) {
      throw new ConfigError("invalid_website_link", "website-link must be the Website link's public reference.");
    }
    source = { kind: "website_link", publicReference: link.toLowerCase() };
  } else {
    throw new ConfigError("missing_source", "Set publishable-key (a partner app) or website-link (your own site).");
  }
  return {
    source,
    apiOrigin: apiOrigin(source, attrs["api-origin"]?.trim() || undefined),
    profession: catalogId(attrs.profession, CATALOG_ID, "profession", source),
    practiceArea: catalogId(attrs["practice-area"], CATALOG_ID, "practice-area"),
    jurisdiction: catalogId(attrs.jurisdiction, JURISDICTION_ID, "jurisdiction"),
  };
}

function apiOrigin(source: Source, given: string | undefined): string {
  const test = source.kind === "partner" && source.mode === "test";
  if (given === undefined) {
    if (test) {
      throw new ConfigError(
        "invalid_api_origin",
        "A sandbox key (rho_test_pk_) needs api-origin: the sandbox API origin shown in the developer console.",
      );
    }
    return LIVE_API_ORIGIN;
  }
  const origin = checkOrigin(given);
  if (test && origin === LIVE_API_ORIGIN) {
    throw new ConfigError("invalid_api_origin", "A sandbox key (rho_test_pk_) cannot call production.");
  }
  // Production keys and Website links call production; only a local mock may stand in for it.
  if (!test && origin !== LIVE_API_ORIGIN && !loopback(new URL(origin).hostname)) {
    throw new ConfigError(
      "invalid_api_origin",
      `A live key or a Website link calls ${LIVE_API_ORIGIN}; api-origin may only point it at a local mock (localhost).`,
    );
  }
  return origin;
}

function catalogId(value: string | null | undefined, shape: RegExp, name: string, source?: Source) {
  const id = value?.trim();
  if (!id) return undefined;
  if (source?.kind === "website_link") {
    warn(`${name} is ignored on a Website link button: the link fixes the profession.`);
    return undefined;
  }
  if (!shape.test(id)) {
    warn(`${name}="${id.slice(0, 100)}" is not a catalog id; it is ignored.`);
    return undefined;
  }
  return id;
}

/** The button text: the host's own (at most 60 characters) or the default. */
export function readLabel(value: string | null, fallback = DEFAULT_LABEL): string {
  const label = value?.replace(/\s+/g, " ").trim();
  if (!label) return fallback;
  if ([...label].length > MAX_LABEL) {
    warn(`label is longer than ${MAX_LABEL} characters; the default label is shown.`);
    return fallback;
  }
  return label;
}

/** The theme attribute: `light`, `dark` or `auto` (the default). */
export function readTheme(value: string | null): "light" | "dark" | "auto" {
  return value === "light" || value === "dark" ? value : "auto";
}

/**
 * The address a handoff answer gives, accepted only as Rhover's start page
 * for that handoff: https (or http on this machine), `/start/{handoffId}`,
 * nothing else. Anything else is never opened.
 */
export function checkHandoff(answer: unknown): { handoffId: string; url: string } {
  const a = answer as { handoffId?: unknown; url?: unknown } | null;
  if (!a || typeof a.handoffId !== "string" || typeof a.url !== "string" || !HANDOFF_ID.test(a.handoffId)) {
    throw new ConfigError("unexpected_response", "Rhover's answer was not a handoff.");
  }
  let url: URL;
  try {
    url = new URL(a.url);
  } catch {
    throw new ConfigError("unexpected_response", "Rhover's handoff address is not a URL.");
  }
  const scheme = url.protocol === "https:" || (url.protocol === "http:" && loopback(url.hostname));
  const exact = url.pathname === `/start/${a.handoffId}` && !url.search && !url.hash && !url.username;
  if (!scheme || !exact || url.password) {
    throw new ConfigError("unexpected_response", "Rhover's handoff address is not its start page.");
  }
  return { handoffId: a.handoffId, url: url.href };
}

export function warn(message: string): void {
  console.warn(`Rhover: ${message}`);
}
