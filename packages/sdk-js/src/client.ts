/** The clients: `Rhover` (an app's own calls) and `RhoverForPerson` (a partner app acting for one person). */

import {
  checkBaseUrl,
  DEFAULT_MAX_RETRIES,
  DEFAULT_TIMEOUT_MS,
  env,
  LIVE_ORIGIN,
  type Mode,
  parseKey,
  refuseBrowser,
  resolveBaseUrl,
} from "./config.js";
import { ConfigurationError, type Next } from "./errors.js";
import {
  APP_OPERATIONS,
  type AppNamespaces,
  type AppOperations,
  appNamespaces,
  PERSON_OPERATIONS,
  type PersonNamespaces,
  type PersonOperations,
  type PersonPaginatedOperation,
  personNamespaces,
} from "./generated/operations.js";
import type { ClientOptions, RequestOptions } from "./options.js";
import { checkRetries, nextStep, Transport } from "./transport.js";

/** Options of `new Rhover(...)`. */
export interface RhoverOptions extends ClientOptions {
  /** The app's secret key (`rho_live_sk_...` or `rho_test_sk_...`). Defaults to `RHOVER_SECRET_KEY`. */
  secretKey?: string;
}

/** An access token, or a function that returns a current one (called for every request). */
export type AccessTokenSource = string | (() => string | Promise<string>);

/** Options of `Rhover.forPerson(...)` and `new RhoverForPerson(...)`. */
export interface RhoverForPersonOptions extends ClientOptions {
  /** The person's OAuth access token for your partner app, or a function returning the current one. */
  accessToken: AccessTokenSource;
  /**
   * Called when Rhover refuses the access token (`authentication_required`,
   * for example because it expired): get a new one, usually with
   * `RhoverOAuth.refresh(refreshToken)`, store the new tokens yourself, and
   * return the new access token. The call is then repeated once with it.
   * The SDK stores no tokens; concurrent calls share one refresh.
   */
  refresh?: () => string | Promise<string>;
}

function fetchOf(options: ClientOptions): typeof fetch {
  const f = options.fetch ?? globalThis.fetch;
  if (typeof f !== "function") {
    throw new ConfigurationError("No fetch in this runtime: pass { fetch }.");
  }
  return f;
}

function checkToken(token: unknown): string {
  if (typeof token !== "string" || token.trim() === "") {
    throw new ConfigurationError("The access token source returned no token.");
  }
  if (token.startsWith("rho_")) {
    throw new ConfigurationError(
      "This is an app key, not a person's access token: app keys never act for a person. Use new Rhover({ secretKey }) for app routes.",
    );
  }
  return token.trim();
}

export interface Rhover extends AppNamespaces {}

/**
 * An app's client for Rhover's app routes, with the app's secret key.
 *
 * The key decides the environment: `rho_live_sk_` calls production,
 * `rho_test_sk_` the sandbox (pass `baseUrl`, the sandbox API origin from the
 * developer console). A key identifies the app and never acts for a person;
 * it works only from servers, and the client refuses to start in a browser.
 *
 * ```ts
 * const rhover = new Rhover(); // RHOVER_SECRET_KEY, and RHOVER_BASE_URL for the sandbox
 * const app = await rhover.app.get();
 * ```
 */
// biome-ignore lint/suspicious/noUnsafeDeclarationMerging: the generated namespaces are assigned in the constructor
export class Rhover {
  /** `live` (production) or `test` (the sandbox), from the key. */
  readonly mode: Mode;
  /** The API origin this client calls. */
  readonly baseUrl: string;
  readonly #transport: Transport;

  /**
   * A partner app's client acting for one person, with the access token the
   * person granted your app (see `RhoverOAuth`) and, to renew it when it
   * expires, your `refresh` function.
   *
   * ```ts
   * const person = Rhover.forPerson({ accessToken, refresh: async () => renew(person.id) });
   * const match = await person.request.own.match({ matter, matching }); // operationId filled in
   * ```
   */
  static forPerson(options: RhoverForPersonOptions): RhoverForPerson {
    return new RhoverForPerson(options);
  }

  constructor(options: RhoverOptions = {}) {
    refuseBrowser("a secret key");
    const key = (options.secretKey ?? env("RHOVER_SECRET_KEY") ?? "").trim();
    const parsed = parseKey(key);
    if (parsed.kind !== "secret") {
      throw new ConfigurationError(
        "This is a publishable key (rho_..._pk_): it is for web pages. Server code uses the app's secret key (rho_..._sk_).",
      );
    }
    this.mode = parsed.mode;
    this.baseUrl = resolveBaseUrl(options.baseUrl, parsed.mode, "key");
    this.#transport = new Transport({
      baseUrl: this.baseUrl,
      timeoutMs: options.timeoutMs ?? DEFAULT_TIMEOUT_MS,
      maxRetries: checkRetries(options.maxRetries ?? DEFAULT_MAX_RETRIES),
      fetch: fetchOf(options),
      token: () => key,
      operations: APP_OPERATIONS,
      clientName: "app client (Rhover)",
    });
    Object.assign(
      this,
      appNamespaces((name, input, opts) => this.call(name, input, opts)),
    );
  }

  /** Call any app operation by name: `call("app.get", {})`. */
  call<K extends keyof AppOperations>(
    name: K,
    input: AppOperations[K]["input"],
    options?: RequestOptions,
  ): Promise<AppOperations[K]["output"]> {
    return this.#transport.call(name, input, options) as Promise<AppOperations[K]["output"]>;
  }

  /** @internal */
  toJSON(): Record<string, string> {
    return { mode: this.mode, baseUrl: this.baseUrl };
  }
}

export interface RhoverForPerson extends PersonNamespaces {}

/**
 * A partner app acting for one person, with that person's OAuth access token.
 *
 * The person signed in to Rhover through your app's OAuth client and allowed
 * it on Rhover; the token carries only what they allowed. Server-side only.
 * Change operations that need a fresh `operationId` get one when the input
 * has none; pass your own to repeat an identical request later.
 */
// biome-ignore lint/suspicious/noUnsafeDeclarationMerging: the generated namespaces are assigned in the constructor
export class RhoverForPerson {
  /** The API origin this client calls. */
  readonly baseUrl: string;
  readonly #transport: Transport;
  #source: AccessTokenSource;
  #refreshing: Promise<string> | null = null;

  constructor(options: RhoverForPersonOptions) {
    refuseBrowser("a person's access token");
    const source = options?.accessToken;
    if (typeof source === "string") checkToken(source);
    else if (typeof source !== "function") {
      throw new ConfigurationError("Pass { accessToken }: the person's token, or a function that returns it.");
    }
    const refresh = options.refresh;
    if (refresh !== undefined && typeof refresh !== "function") {
      throw new ConfigurationError("refresh must be a function that returns a new access token.");
    }
    this.#source = source;
    const chosen = options.baseUrl ?? env("RHOVER_BASE_URL");
    this.baseUrl = chosen === undefined ? LIVE_ORIGIN : checkBaseUrl(chosen);
    const current = async () => checkToken(typeof this.#source === "string" ? this.#source : await this.#source());
    this.#transport = new Transport({
      baseUrl: this.baseUrl,
      timeoutMs: options.timeoutMs ?? DEFAULT_TIMEOUT_MS,
      maxRetries: checkRetries(options.maxRetries ?? DEFAULT_MAX_RETRIES),
      fetch: fetchOf(options),
      token: current,
      refreshToken:
        refresh &&
        ((rejected) => {
          this.#refreshing ??= (async () => {
            const now = await current();
            // Another call already renewed the token: use it rather than refreshing again.
            if (now !== rejected) return now;
            const fresh = checkToken(await refresh());
            if (typeof this.#source === "string") this.#source = fresh;
            return fresh;
          })().finally(() => {
            this.#refreshing = null;
          });
          return this.#refreshing;
        }),
      operations: PERSON_OPERATIONS,
      clientName: "person client (RhoverForPerson)",
    });
    Object.assign(
      this,
      personNamespaces((name, input, opts) => this.call(name, input, opts)),
    );
  }

  /** Call any person operation by name: `call("request.own.get", { requestId })`. */
  call<K extends keyof PersonOperations>(
    name: K,
    input: PersonOperations[K]["input"],
    options?: RequestOptions,
  ): Promise<PersonOperations[K]["output"]> {
    return this.#transport.call(name, input, options) as Promise<PersonOperations[K]["output"]>;
  }

  /** Every item of a cursor-paginated operation, following `cursor` while `hasMore`. */
  paginate<K extends PersonPaginatedOperation>(
    name: K,
    input: PersonOperations[K]["input"] = {},
    options?: RequestOptions,
  ): AsyncGenerator<PersonOperations[K]["output"]["items"][number]> {
    return this.#transport.paginate(name, input, options) as AsyncGenerator<
      PersonOperations[K]["output"]["items"][number]
    >;
  }

  /** Run a `next` continuation that Rhover returned: `{ operation, input }`. */
  follow(next: Next, options?: RequestOptions): Promise<unknown> {
    const { operation, input } = nextStep(next);
    return this.#transport.call(operation, input, options);
  }

  /** @internal */
  toJSON(): Record<string, string> {
    return { baseUrl: this.baseUrl };
  }
}
