/**
 * The two embed routes of Rhover's API: the public catalog and handoff
 * creation. Requests carry no cookies, no Authorization and no referrer; the
 * only things sent are the publishable key (or a Website link's public
 * reference), the script's version and the catalog ids the element was given.
 */

import { checkHandoff, type Settings } from "./config.js";
import type { Item } from "./suggest.js";
import { VERSION } from "./version.js";

export const CONTRACT_VERSION = "1";
const TIMEOUT_MS = 15_000;

/** A request Rhover refused or that never got an answer; `reason` is what `rhover:error` reports. */
export class EmbedError extends Error {
  readonly reason: string;
  constructor(reason: string, message?: string) {
    super(message ?? reason);
    this.reason = reason;
  }
}

export interface Catalog {
  profession: string;
  specialties: Item[];
  jurisdictions: Item[];
}

function headers(settings: Settings): Record<string, string> {
  const h: Record<string, string> = {
    "Rhover-Embed-Version": VERSION,
    "Rhover-Contract-Version": CONTRACT_VERSION,
  };
  if (settings.source.kind === "partner") h["Rhover-Publishable-Key"] = settings.source.key;
  return h;
}

async function send(url: string, init: RequestInit): Promise<unknown> {
  const abort = new AbortController();
  const timer = setTimeout(() => abort.abort(), TIMEOUT_MS);
  let response: Response;
  try {
    response = await fetch(url, {
      ...init,
      mode: "cors",
      credentials: "omit",
      cache: "no-store",
      redirect: "error",
      referrerPolicy: "no-referrer",
      signal: abort.signal,
    });
  } catch {
    // Offline, timed out, or refused before the origin check (no CORS headers): the page cannot tell which.
    throw new EmbedError("network", "Rhover could not be reached, or refused this page.");
  } finally {
    clearTimeout(timer);
  }
  let body: unknown;
  try {
    body = await response.json();
  } catch {
    body = undefined;
  }
  if (!response.ok) {
    const error = (body as { error?: { code?: unknown; reason?: unknown } } | undefined)?.error;
    const reason = typeof error?.reason === "string" ? error.reason : error?.code;
    throw new EmbedError(typeof reason === "string" ? reason : `http_${response.status}`);
  }
  return body;
}

const catalogs = new Map<string, Promise<Catalog>>();

/** The public catalog of a profession, read once per page for each key and API. */
export function readCatalog(settings: Settings): Promise<Catalog> {
  const profession = settings.profession ?? "lawyer";
  const source = settings.source.kind === "partner" ? settings.source.key : "";
  const cacheKey = `${settings.apiOrigin} ${source} ${profession}`;
  let found = catalogs.get(cacheKey);
  if (found === undefined) {
    const url = `${settings.apiOrigin}/v1/embed/catalog?profession=${encodeURIComponent(profession)}`;
    found = send(url, { method: "GET", headers: headers(settings) }).then(toCatalog);
    // A failed read is not kept, so a later element (or a retry) asks again.
    found.catch(() => catalogs.delete(cacheKey));
    catalogs.set(cacheKey, found);
  }
  return found;
}

function toCatalog(body: unknown): Catalog {
  const b = body as {
    profession?: unknown;
    specialties?: { items?: unknown };
    jurisdictions?: { items?: unknown };
  } | null;
  const items = (list: unknown): Item[] =>
    Array.isArray(list)
      ? list.filter(
          (i): i is Item =>
            typeof i === "object" && i !== null && typeof i.id === "string" && typeof i.label === "string",
        )
      : [];
  if (!b || typeof b.profession !== "string") throw new EmbedError("unexpected_response");
  return {
    profession: b.profession,
    specialties: items(b.specialties?.items).filter((s) => s.active !== false),
    jurisdictions: items(b.jurisdictions?.items),
  };
}

/** What the person preselects; each id comes from the catalog or the element's attributes. */
export interface Preselection {
  practiceArea?: string | undefined;
  jurisdiction?: string | undefined;
}

/** Create a handoff and return Rhover's start address for it. */
export async function createHandoff(settings: Settings, pick: Preselection): Promise<string> {
  const body: Record<string, unknown> = {};
  if (settings.source.kind === "website_link") {
    body.websiteLink = { publicReference: settings.source.publicReference };
  } else if (settings.profession) {
    body.profession = settings.profession;
  }
  if (pick.practiceArea) body.practiceArea = pick.practiceArea;
  if (pick.jurisdiction) body.jurisdiction = pick.jurisdiction;
  const answer = await send(`${settings.apiOrigin}/v1/embed/handoffs`, {
    method: "POST",
    headers: { ...headers(settings), "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  try {
    return checkHandoff(answer).url;
  } catch {
    throw new EmbedError("unexpected_response", "Rhover's answer was not a handoff to its start page.");
  }
}
