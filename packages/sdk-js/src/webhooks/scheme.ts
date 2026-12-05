/**
 * The webhook signing scheme. PROVISIONAL until Rhover's design note D-285 is approved.
 *
 * Rhover has not published its webhook signing scheme yet. This module holds
 * the one scheme the plan proposes, the Standard Webhooks scheme
 * (https://www.standardwebhooks.com), isolated so that D-285 can replace it
 * without changing `verify`:
 *
 * - headers `webhook-id`, `webhook-timestamp` (Unix seconds) and
 *   `webhook-signature`, a space-separated list of `v1,<base64 signature>`;
 * - the signature is HMAC-SHA256 over `<id>.<timestamp>.<raw body>` with the
 *   secret's key bytes (the base64 text after `whsec_`).
 *
 * Nothing here is a promise of Rhover's API. Only Web Crypto is used, so it
 * is expected to run in Deno, Bun and edge runtimes too (tested on Node only).
 */

export const NAME = "standard-webhooks-v1";
export const PROVISIONAL = true;
export const SECRET_PREFIX = "whsec_";
export const ID_HEADER = "webhook-id";
export const TIMESTAMP_HEADER = "webhook-timestamp";
export const SIGNATURE_HEADER = "webhook-signature";
const VERSION = "v1";

export class SchemeError extends Error {
  override name = "SchemeError";
}

export function secretKey(secret: string): Uint8Array<ArrayBuffer> {
  if (typeof secret !== "string" || !secret.startsWith(SECRET_PREFIX)) {
    throw new SchemeError(`the webhook secret must start with ${SECRET_PREFIX}`);
  }
  const text = secret.slice(SECRET_PREFIX.length);
  if (!/^[A-Za-z0-9+/]*={0,2}$/.test(text) || text.length % 4 !== 0) {
    throw new SchemeError("the webhook secret is not valid base64 after whsec_");
  }
  const key = fromBase64(text);
  if (key.byteLength < 24) throw new SchemeError("the webhook secret is too short");
  return key;
}

async function hmacKey(key: Uint8Array<ArrayBuffer>, usage: "sign" | "verify"): Promise<CryptoKey> {
  return globalThis.crypto.subtle.importKey("raw", key, { name: "HMAC", hash: "SHA-256" }, false, [usage]);
}

function signedContent(msgId: string, timestamp: number, payload: Uint8Array): Uint8Array<ArrayBuffer> {
  const head = new TextEncoder().encode(`${msgId}.${timestamp}.`);
  const out = new Uint8Array(head.byteLength + payload.byteLength);
  out.set(head, 0);
  out.set(payload, head.byteLength);
  return out;
}

/** The `v1,<base64>` signature of one delivery. */
export async function signature(
  key: Uint8Array<ArrayBuffer>,
  msgId: string,
  timestamp: number,
  payload: Uint8Array,
): Promise<string> {
  const mac = await globalThis.crypto.subtle.sign(
    "HMAC",
    await hmacKey(key, "sign"),
    signedContent(msgId, timestamp, payload),
  );
  return `${VERSION},${toBase64(new Uint8Array(mac))}`;
}

/** Whether any `v1` signature in the header is this delivery's (Web Crypto verifies in constant time). */
export async function matches(
  key: Uint8Array<ArrayBuffer>,
  msgId: string,
  timestamp: number,
  payload: Uint8Array,
  header: string,
): Promise<boolean> {
  const cryptoKey = await hmacKey(key, "verify");
  const content = signedContent(msgId, timestamp, payload);
  let found = false;
  for (const candidate of header.split(/\s+/)) {
    const comma = candidate.indexOf(",");
    if (comma < 0 || candidate.slice(0, comma) !== VERSION) continue;
    const value = candidate.slice(comma + 1);
    if (!/^[A-Za-z0-9+/]+={0,2}$/.test(value) || value.length % 4 !== 0) continue;
    // Check every candidate, so timing does not reveal which one matched.
    const ok = await globalThis.crypto.subtle.verify("HMAC", cryptoKey, fromBase64(value), content);
    found = ok || found;
  }
  return found;
}

function fromBase64(text: string): Uint8Array<ArrayBuffer> {
  const binary = atob(text);
  const out = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) out[i] = binary.charCodeAt(i);
  return out;
}

function toBase64(bytes: Uint8Array): string {
  let binary = "";
  for (const b of bytes) binary += String.fromCharCode(b);
  return btoa(binary);
}
