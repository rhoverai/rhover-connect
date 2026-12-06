/**
 * Rhover's embeddable web components: `<rhover-button>`, `<rhover-help-picker>`
 * and `<rhover-suggest>`. They start a request on Rhover's website and never
 * show a lawyer. The hosted script (`/embed/v{version}/rhover.js` on Rhover's
 * website) is this package, defining the elements as it loads.
 *
 * ```ts
 * import { defineElements } from "@rhover/embed";
 * defineElements(); // in the browser; does nothing on a server
 * ```
 */

export { EmbedError } from "./api.js";
export { DEFAULT_LABEL, LIVE_API_ORIGIN, MAX_LABEL } from "./config.js";
export { defineElements, ELEMENT_NAMES, type ElementName, supported } from "./elements.js";
export { VERSION } from "./version.js";

/** The `detail` of a `rhover:error` event. */
export interface RhoverErrorDetail {
  /** Why: a configuration problem (`secret_key_refused`, `missing_source`, ...) or Rhover's refusal reason. */
  reason: string;
}
