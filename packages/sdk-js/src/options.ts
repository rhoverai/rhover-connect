/** Options of one call. */
export interface RequestOptions {
  /** Abort the call (and any wait before a retry). */
  signal?: AbortSignal;
  /** Milliseconds to wait for each attempt's answer (default: the client's, 30 000). */
  timeoutMs?: number;
  /** How many times to repeat a call that may be repeated safely (default: the client's, 2). */
  maxRetries?: number;
}

/** Options every client takes. */
export interface ClientOptions {
  /**
   * The API origin. Defaults to `RHOVER_BASE_URL`, else production
   * (`https://mcp.rhover.ai`) for live credentials. The sandbox needs its
   * origin from the developer console. `https` only, except `http` on a
   * loopback address for local mocks.
   */
  baseUrl?: string;
  /** Milliseconds to wait for each attempt's answer (default 30 000). */
  timeoutMs?: number;
  /** How many times to repeat a call that may be repeated safely (default 2). */
  maxRetries?: number;
  /** The `fetch` to use (default: the global one). */
  fetch?: typeof fetch;
}
