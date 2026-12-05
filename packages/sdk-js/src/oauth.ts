/**
 * Sign a person in to Rhover through your partner app: OAuth 2.1 with PKCE.
 *
 * `RhoverOAuth.discover` reads Rhover's protected-resource metadata
 * (`/.well-known/oauth-protected-resource/mcp`, RFC 9728), then the metadata of
 * the authorization server it names (WorkOS Connect, RFC 8414), so the
 * endpoints always come from Rhover. Then:
 *
 * 1. `authorizationUrl({ redirectUri })`: send the person there; keep the
 *    returned `state` and `codeVerifier` in their session.
 * 2. `exchangeCode({ code, codeVerifier, redirectUri })` on your redirect URI,
 *    after checking `state`: the person's tokens.
 * 3. `refresh(refreshToken)` when the access token expires.
 *
 * The SDK stores no tokens: keep them where your app keeps secrets. Server-side
 * only, like every Rhover credential: it refuses to start in a browser.
 */

import { checkBaseUrl, DEFAULT_TIMEOUT_MS, env, LIVE_ORIGIN, loopback, refuseBrowser } from "./config.js";
import { ConfigurationError, isRecord, RhoverConnectionError, RhoverError, RhoverTimeoutError } from "./errors.js";
import { VERSION } from "./version.js";

/** Options of `RhoverOAuth.discover(...)`. */
export interface RhoverOAuthOptions {
  /** Your partner app's OAuth client id, from the developer console. */
  clientId: string;
  /** The client secret, for a confidential client. Server-side only; never put it in a web page. */
  clientSecret?: string;
  /** The Rhover API origin (default `RHOVER_BASE_URL`, else production). */
  baseUrl?: string;
  /** Milliseconds to wait for each answer (default 30 000). */
  timeoutMs?: number;
  /** The `fetch` to use (default: the global one). */
  fetch?: typeof fetch;
}

/** Where to send the person, and what to keep in their session until they come back. */
export interface AuthorizationRequest {
  /** The authorization server's page, with the PKCE challenge, state and resource. */
  url: string;
  /** Compare with the `state` your redirect URI receives; refuse the answer if it differs. */
  state: string;
  /** The PKCE verifier: pass it to `exchangeCode`. Keep it secret. */
  codeVerifier: string;
}

/** The person's tokens for your app. */
export interface TokenSet {
  accessToken: string;
  tokenType: string;
  /** Seconds the access token lasts, when the server says. */
  expiresIn: number | null;
  /**
   * Present when the server issued one; store the newest, it may change on every refresh.
   * A refresh answer without a new one carries the refresh token you passed, which stays valid.
   */
  refreshToken: string | null;
  scope: string | null;
}

/** The authorization server refused, or its metadata cannot be trusted. */
export class OAuthError extends RhoverError {
  override name = "OAuthError";
  constructor(
    /** The OAuth `error` code (`invalid_grant`, ...), or `invalid_metadata` for discovery. */
    readonly error: string,
    readonly description: string | null,
    /** HTTP status of the answer, or null. */
    readonly status: number | null,
  ) {
    super(description ? `${error}: ${description}` : error);
  }
}

const invalid = (description: string) => new OAuthError("invalid_metadata", description, null);

/** An https endpoint, or http on a loopback address for local mocks. */
function endpoint(value: unknown, what: string): string {
  if (typeof value !== "string") throw invalid(`${what} is missing.`);
  let url: URL;
  try {
    url = new URL(value);
  } catch {
    throw invalid(`${what} is not a URL.`);
  }
  const secure = url.protocol === "https:" || (url.protocol === "http:" && loopback(url.hostname));
  if (!secure || url.username || url.password || url.hash) {
    throw invalid(`${what} must be an https URL without credentials or a fragment.`);
  }
  return value;
}

function base64url(bytes: Uint8Array): string {
  let binary = "";
  for (const b of bytes) binary += String.fromCharCode(b);
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function random(size: number): string {
  return base64url(globalThis.crypto.getRandomValues(new Uint8Array(size)));
}

function formEncode(value: string): string {
  return new URLSearchParams([["", value]]).toString().slice(1);
}

function strings(value: unknown): string[] | null {
  return Array.isArray(value) && value.every((v) => typeof v === "string") ? value : null;
}

/** Your partner app's OAuth client for Rhover, with endpoints discovered from Rhover. */
export class RhoverOAuth {
  readonly clientId: string;
  /** The protected resource the tokens are for (`<API origin>/mcp`). */
  readonly resource: string;
  /** The authorization server (its issuer identifier). */
  readonly issuer: string;
  readonly authorizationEndpoint: string;
  readonly tokenEndpoint: string;
  /** The scopes Rhover supports; `authorizationUrl` asks for them unless you pass `scope`. */
  readonly scopes: readonly string[];
  readonly #clientSecret: string | undefined;
  readonly #secretInBody: boolean;
  readonly #fetch: typeof fetch;
  readonly #timeoutMs: number;

  private constructor(init: {
    clientId: string;
    clientSecret: string | undefined;
    resource: string;
    issuer: string;
    authorizationEndpoint: string;
    tokenEndpoint: string;
    scopes: readonly string[];
    authMethods: readonly string[] | null;
    fetch: typeof fetch;
    timeoutMs: number;
  }) {
    this.clientId = init.clientId;
    this.resource = init.resource;
    this.issuer = init.issuer;
    this.authorizationEndpoint = init.authorizationEndpoint;
    this.tokenEndpoint = init.tokenEndpoint;
    this.scopes = init.scopes;
    this.#clientSecret = init.clientSecret;
    // RFC 8414: client_secret_basic unless the server lists client_secret_post.
    this.#secretInBody = init.authMethods?.includes("client_secret_post") ?? false;
    this.#fetch = init.fetch;
    this.#timeoutMs = init.timeoutMs;
  }

  /** Read Rhover's protected-resource metadata and its authorization server's metadata. */
  static async discover(options: RhoverOAuthOptions): Promise<RhoverOAuth> {
    refuseBrowser("an OAuth client");
    const clientId = options?.clientId;
    if (typeof clientId !== "string" || clientId.trim() === "") {
      throw new ConfigurationError("Pass { clientId }: your partner app's OAuth client id.");
    }
    const clientSecret = options.clientSecret;
    if (clientSecret !== undefined && (typeof clientSecret !== "string" || clientSecret === "")) {
      throw new ConfigurationError("clientSecret, when given, must be the client secret text.");
    }
    const f = options.fetch ?? globalThis.fetch;
    if (typeof f !== "function") throw new ConfigurationError("No fetch in this runtime: pass { fetch }.");
    const timeoutMs = options.timeoutMs ?? DEFAULT_TIMEOUT_MS;
    const base = checkBaseUrl(options.baseUrl ?? env("RHOVER_BASE_URL") ?? LIVE_ORIGIN);
    const resource = `${base}/mcp`;
    const at = new URL(base);
    const prm = await getJson(
      f,
      `${at.origin}/.well-known/oauth-protected-resource${at.pathname.replace(/\/$/, "")}/mcp`,
      timeoutMs,
    );
    if (prm.resource !== resource) {
      throw invalid(`The protected-resource metadata names ${JSON.stringify(prm.resource)}, not ${resource}.`);
    }
    const servers = strings(prm.authorization_servers);
    const issuer = endpoint(servers?.[0], "The authorization server");
    const issuerUrl = new URL(issuer);
    const asm = await getJson(
      f,
      `${issuerUrl.origin}/.well-known/oauth-authorization-server${issuerUrl.pathname.replace(/\/$/, "")}`,
      timeoutMs,
    );
    if (asm.issuer !== issuer) {
      throw invalid(`The authorization server metadata names issuer ${JSON.stringify(asm.issuer)}, not ${issuer}.`);
    }
    if (!strings(asm.code_challenge_methods_supported)?.includes("S256")) {
      throw invalid("The authorization server does not support PKCE with S256.");
    }
    return new RhoverOAuth({
      clientId: clientId.trim(),
      clientSecret,
      resource,
      issuer,
      authorizationEndpoint: endpoint(asm.authorization_endpoint, "authorization_endpoint"),
      tokenEndpoint: endpoint(asm.token_endpoint, "token_endpoint"),
      scopes: strings(prm.scopes_supported) ?? [],
      authMethods: strings(asm.token_endpoint_auth_methods_supported),
      fetch: f,
      timeoutMs,
    });
  }

  /** The page to send the person to, with a fresh PKCE verifier (S256) and state. */
  async authorizationUrl(options: {
    redirectUri: string;
    scope?: string;
    state?: string;
  }): Promise<AuthorizationRequest> {
    const redirectUri = checkRedirect(options?.redirectUri);
    const codeVerifier = random(32);
    const digest = await globalThis.crypto.subtle.digest("SHA-256", new TextEncoder().encode(codeVerifier));
    const state = options.state ?? random(16);
    const url = new URL(this.authorizationEndpoint);
    const scope = options.scope ?? this.scopes.join(" ");
    url.searchParams.set("response_type", "code");
    url.searchParams.set("client_id", this.clientId);
    url.searchParams.set("redirect_uri", redirectUri);
    url.searchParams.set("code_challenge", base64url(new Uint8Array(digest)));
    url.searchParams.set("code_challenge_method", "S256");
    url.searchParams.set("state", state);
    url.searchParams.set("resource", this.resource);
    if (scope !== "") url.searchParams.set("scope", scope);
    return { url: url.toString(), state, codeVerifier };
  }

  /** Trade the `code` your redirect URI received for the person's tokens. Check `state` first. */
  async exchangeCode(options: { code: string; codeVerifier: string; redirectUri: string }): Promise<TokenSet> {
    if (typeof options?.code !== "string" || options.code === "") {
      throw new ConfigurationError("Pass the code your redirect URI received.");
    }
    if (typeof options.codeVerifier !== "string" || options.codeVerifier === "") {
      throw new ConfigurationError("Pass the codeVerifier authorizationUrl returned.");
    }
    return this.#token({
      grant_type: "authorization_code",
      code: options.code,
      redirect_uri: checkRedirect(options.redirectUri),
      code_verifier: options.codeVerifier,
    });
  }

  /** A new access token (and usually a new refresh token) for the person. */
  async refresh(refreshToken: string): Promise<TokenSet> {
    if (typeof refreshToken !== "string" || refreshToken === "") {
      throw new ConfigurationError("Pass the person's refresh token.");
    }
    return this.#token({ grant_type: "refresh_token", refresh_token: refreshToken });
  }

  async #token(params: Record<string, string>): Promise<TokenSet> {
    const body = new URLSearchParams({ ...params, resource: this.resource });
    const headers: Record<string, string> = {
      "Content-Type": "application/x-www-form-urlencoded",
      Accept: "application/json",
      "User-Agent": `rhover-sdk-js/${VERSION}`,
    };
    if (this.#clientSecret !== undefined && !this.#secretInBody) {
      headers.Authorization = `Basic ${btoa(`${formEncode(this.clientId)}:${formEncode(this.#clientSecret)}`)}`;
    } else {
      body.set("client_id", this.clientId);
      if (this.#clientSecret !== undefined) body.set("client_secret", this.#clientSecret);
    }
    const { status, json } = await request(this.#fetch, this.tokenEndpoint, this.#timeoutMs, {
      method: "POST",
      headers,
      body: body.toString(),
    });
    if (status !== 200) {
      const error = typeof json?.error === "string" ? json.error : "invalid_response";
      const description = typeof json?.error_description === "string" ? json.error_description : null;
      throw new OAuthError(error, description ?? `The token endpoint answered HTTP ${status}.`, status);
    }
    const accessToken = json?.access_token;
    const tokenType = json?.token_type;
    if (typeof accessToken !== "string" || accessToken === "" || typeof tokenType !== "string") {
      throw new OAuthError("invalid_response", "The token answer lacks access_token or token_type.", status);
    }
    if (tokenType.toLowerCase() !== "bearer") {
      throw new OAuthError("invalid_response", `Unsupported token_type ${JSON.stringify(tokenType)}.`, status);
    }
    const expiresIn = json?.expires_in;
    const refreshToken = json?.refresh_token;
    const scope = json?.scope;
    return {
      accessToken,
      tokenType,
      expiresIn: Number.isInteger(expiresIn) ? (expiresIn as number) : null,
      refreshToken:
        typeof refreshToken === "string" && refreshToken !== "" ? refreshToken : (params.refresh_token ?? null),
      scope: typeof scope === "string" ? scope : null,
    };
  }

  /** @internal */
  toJSON(): Record<string, unknown> {
    return { clientId: this.clientId, resource: this.resource, issuer: this.issuer };
  }
}

function checkRedirect(value: unknown): string {
  let url: URL;
  try {
    url = new URL(String(value));
  } catch {
    throw new ConfigurationError("redirectUri must be an absolute URL registered for your OAuth client.");
  }
  if (typeof value !== "string" || url.hash) {
    throw new ConfigurationError("redirectUri must be an absolute URL without a fragment.");
  }
  return value;
}

async function getJson(f: typeof fetch, url: string, timeoutMs: number): Promise<Record<string, unknown>> {
  const { status, json } = await request(f, url, timeoutMs, {
    method: "GET",
    headers: { Accept: "application/json", "User-Agent": `rhover-sdk-js/${VERSION}` },
  });
  if (status !== 200 || json === null) throw invalid(`${url} answered HTTP ${status} without JSON metadata.`);
  return json;
}

async function request(
  f: typeof fetch,
  url: string,
  timeoutMs: number,
  init: RequestInit,
): Promise<{ status: number; json: Record<string, unknown> | null }> {
  const timeout = AbortSignal.timeout(timeoutMs);
  let response: Response;
  let text: string;
  try {
    response = await f(url, { ...init, redirect: "manual", signal: timeout });
    text = await response.text();
  } catch (e) {
    if (timeout.aborted) throw new RhoverTimeoutError(`No answer from ${url} within ${timeoutMs} ms.`, { cause: e });
    throw new RhoverConnectionError(`Could not reach ${url}.`, { cause: e });
  }
  let json: unknown = null;
  try {
    json = JSON.parse(text);
  } catch {
    json = null;
  }
  return { status: response.status, json: isRecord(json) ? json : null };
}
