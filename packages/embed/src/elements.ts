/**
 * The custom elements `<rhover-button>`, `<rhover-help-picker>` and
 * `<rhover-suggest>`. A widget only starts: it creates a handoff and opens
 * Rhover's website in a new tab, where the person signs in, writes the matter
 * and approves everything. It never lists, ranks or shows a lawyer, never
 * reads the host page beyond its own attributes, and keeps no cookies,
 * storage or tracking.
 *
 * The classes are made inside `defineElements()`, never at import time, so
 * importing this package on a server (server rendering) touches no DOM.
 */

import { type Catalog, createHandoff, EmbedError, type Preselection, readCatalog } from "./api.js";
import {
  type Attributes,
  ConfigError,
  DEFAULT_LABEL,
  readLabel,
  readSettings,
  readTheme,
  type Settings,
  warn,
} from "./config.js";
import { inkFor, parseColor, readable } from "./contrast.js";
import { styleSheet } from "./styles.js";
import { type Item, MAX_CONTEXT, question, suggest } from "./suggest.js";
import { VERSION } from "./version.js";

export const ELEMENT_NAMES = ["rhover-button", "rhover-help-picker", "rhover-suggest"] as const;
export type ElementName = (typeof ELEMENT_NAMES)[number];

const COMMON = ["publishable-key", "website-link", "api-origin", "profession", "label", "theme"];
const OBSERVED: Record<ElementName, string[]> = {
  "rhover-button": [...COMMON, "practice-area", "jurisdiction"],
  "rhover-help-picker": [...COMMON, "practice-area", "jurisdiction"],
  "rhover-suggest": [...COMMON, "practice-area", "jurisdiction", "context-text"],
};
const NOTE = "Opens Rhover in a new tab";
const MESSAGES: Record<string, string> = {
  rate_limited: "Too many requests right now. Please wait a minute and try again.",
  embed_rate_limited: "Too many requests right now. Please wait a minute and try again.",
  popup_blocked: "Rhover could not open a new tab from this page.",
};
const HINTS: Record<string, string> = {
  popup_blocked:
    " This page is in a frame, where Rhover opens only in a new tab; if the frame is sandboxed, its sandbox needs allow-popups and allow-popups-to-escape-sandbox.",
};
const FAILED = "Rhover could not start your request. Please try again later.";

type Child = Node | string;

function el(tag: string, attrs: Record<string, string> = {}, ...children: Child[]): HTMLElement {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(attrs)) node.setAttribute(name, value);
  node.append(...children);
  return node;
}

/** Whether this browser has what the elements need (custom elements, constructed stylesheets). */
export function supported(): boolean {
  return (
    typeof window !== "undefined" &&
    typeof customElements !== "undefined" &&
    typeof CSSStyleSheet !== "undefined" &&
    "replaceSync" in CSSStyleSheet.prototype &&
    "adoptedStyleSheets" in Document.prototype
  );
}

function makeClasses(): Record<ElementName, CustomElementConstructor> {
  abstract class RhoverElement extends HTMLElement {
    static readonly rhoverVersion = VERSION;
    readonly #root: ShadowRoot;
    #generation = 0;
    #busy = false;
    #connected = false;
    #scheme: MediaQueryList | undefined;
    #recheck = () => this.#checkContrast();
    protected wrap: HTMLElement = el("div");
    protected status: HTMLElement = el("p");
    protected button: HTMLElement | undefined;

    constructor() {
      super();
      this.#root = this.attachShadow({ mode: "closed" });
      this.#root.adoptedStyleSheets = [styleSheet()];
    }

    protected abstract readonly partnerOnly: boolean;
    /** Fill `this.wrap` for valid settings; resolves when the element is complete. */
    protected abstract build(settings: Settings, current: () => boolean): void | Promise<void>;

    connectedCallback(): void {
      this.#connected = true;
      this.#scheme ??= window.matchMedia?.("(prefers-color-scheme: dark)");
      this.#scheme?.addEventListener("change", this.#recheck);
      this.#render();
    }

    disconnectedCallback(): void {
      this.#connected = false;
      this.#generation++;
      this.#scheme?.removeEventListener("change", this.#recheck);
    }

    attributeChangedCallback(): void {
      if (this.#connected) this.#render();
    }

    protected attrs(): Attributes {
      const out: Attributes = {};
      for (const name of (this.constructor as unknown as { observedAttributes: string[] }).observedAttributes) {
        out[name] = this.getAttribute(name);
      }
      return out;
    }

    #render(): void {
      const generation = ++this.#generation;
      const current = () => generation === this.#generation && this.isConnected;
      this.wrap = el("div", { class: "wrap", "data-theme": readTheme(this.getAttribute("theme")) });
      this.status = el("p", { class: "status", role: "status" });
      this.button = undefined;
      this.#root.replaceChildren(this.wrap);
      let settings: Settings;
      try {
        settings = readSettings(this.attrs(), this.partnerOnly);
      } catch (error) {
        if (!(error instanceof ConfigError)) throw error;
        this.wrap.hidden = true;
        console.error(`Rhover: <${this.localName}> is not shown: ${error.message}`);
        setTimeout(() => current() && this.#emitError(error.reason));
        return;
      }
      const done = () => current() && this.#checkContrast();
      const built = this.build(settings, current);
      if (built) built.then(done, () => undefined);
      else done();
    }

    /** The submit or click button, with its description, the "via Rhover" mark and the live region. */
    protected action(label: string, type: "button" | "submit" = "button"): HTMLElement[] {
      const button = el(
        "button",
        { type, part: "button", "aria-describedby": "rhover-note" },
        el("span", { class: "spin", "aria-hidden": "true" }),
        label,
      );
      this.button = button;
      return [
        button,
        el("span", { id: "rhover-note", class: "vh" }, NOTE),
        el("span", { class: "mark" }, "via Rhover"),
      ];
    }

    /**
     * Start: open a blank tab synchronously in the click, cut its opener,
     * create the handoff, then send the tab to Rhover's start page. Only when
     * no tab could be opened, and this page is the top-level window, does
     * this page itself go there; a framed page reports `popup_blocked`
     * instead. Either way the start page gets no referrer, whatever this
     * page's referrer policy is. A tab the person closed or took elsewhere
     * is left alone. `rhover:open` is sent only when Rhover was actually opened.
     */
    protected async start(settings: Settings, pick: Preselection): Promise<void> {
      if (this.#busy) return;
      this.#busy = true;
      this.button?.setAttribute("aria-disabled", "true");
      this.status.textContent = "";
      const tab = window.open("about:blank", "_blank");
      if (tab) {
        try {
          tab.opener = null;
        } catch {
          // Already cut by the browser.
        }
      }
      try {
        if (!tab && window.top !== window) throw new EmbedError("popup_blocked");
        const url = await createHandoff(settings, pick);
        if (tab && !blank(tab)) return;
        go(tab ?? window, url);
        this.dispatchEvent(new CustomEvent("rhover:open", { bubbles: true }));
      } catch (error) {
        if (tab && blank(tab)) tab.close();
        const reason = error instanceof EmbedError ? error.reason : "unexpected";
        this.status.textContent = MESSAGES[reason] ?? FAILED;
        warn(`the request could not be started (${reason}).${HINTS[reason] ?? ""}`);
        this.#emitError(reason);
      } finally {
        this.#busy = false;
        this.button?.removeAttribute("aria-disabled");
      }
    }

    #emitError(reason: string): void {
      this.dispatchEvent(new CustomEvent("rhover:error", { bubbles: true, detail: { reason } }));
    }

    /** Keep the button's text readable: Rhover's colors replace any that fail 4.5:1. */
    #checkContrast(): void {
      const button = this.button;
      if (!button || this.wrap.hidden) return;
      delete this.wrap.dataset.fallback;
      delete this.wrap.dataset.ink;
      const background = parseColor(getComputedStyle(button).backgroundColor);
      if (background) this.wrap.dataset.ink = inkFor(background);
      const style = getComputedStyle(button);
      if (!readable(style.color, style.backgroundColor) || Number(style.opacity) < 1) {
        this.wrap.dataset.fallback = "";
      }
    }
  }

  class RhoverButton extends RhoverElement {
    static readonly observedAttributes = OBSERVED["rhover-button"];
    protected readonly partnerOnly = false;

    protected build(settings: Settings): void {
      const [button, ...rest] = this.action(readLabel(this.getAttribute("label")));
      button?.addEventListener("click", () => {
        void this.start(settings, { practiceArea: settings.practiceArea, jurisdiction: settings.jurisdiction });
      });
      this.wrap.append(button as HTMLElement, ...rest, this.status);
    }
  }

  class RhoverHelpPicker extends RhoverElement {
    static readonly observedAttributes = OBSERVED["rhover-help-picker"];
    protected readonly partnerOnly = true;

    protected async build(settings: Settings, current: () => boolean): Promise<void> {
      // Checked on submit rather than with `required`, which would report the empty choice as invalid at once.
      const area = el("select", { id: "rhover-area", name: "practiceArea", disabled: "" }) as HTMLSelectElement;
      const where = el("select", { id: "rhover-where", name: "jurisdiction", disabled: "" });
      area.append(el("option", { value: "" }, "Loading..."));
      where.append(el("option", { value: "" }, "Loading..."));
      const form = el(
        "form",
        { class: "panel" },
        el("label", { for: "rhover-area" }, "What do you need help with?", area),
        el("label", { for: "rhover-where" }, "Where? (optional)", where),
        // The live region sits with the button, so an empty one adds no space to the panel.
        el(
          "div",
          {},
          ...this.action(readLabel(this.getAttribute("label"), "Continue on Rhover"), "submit"),
          this.status,
        ),
      );
      area.addEventListener("change", () => area.setCustomValidity(""));
      form.addEventListener("submit", (event) => {
        event.preventDefault();
        area.setCustomValidity(area.value ? "" : "Choose the kind of help you need.");
        if (!area.reportValidity()) return;
        const value = (s: HTMLElement) => (s as HTMLSelectElement).value || undefined;
        void this.start(settings, { practiceArea: value(area), jurisdiction: value(where) });
      });
      this.wrap.append(form);
      let catalog: Catalog;
      try {
        catalog = await readCatalog(settings);
      } catch (error) {
        if (!current()) return;
        // Without the catalog the person can still continue and choose on Rhover.
        area.parentElement?.remove();
        where.parentElement?.remove();
        warn(`the catalog could not be read (${error instanceof EmbedError ? error.reason : "unexpected"}).`);
        return;
      }
      if (!current()) return;
      fill(area, catalog.specialties, "Choose the kind of help", settings.practiceArea);
      fill(where, catalog.jurisdictions, "Choose a place", settings.jurisdiction);
    }
  }

  class RhoverSuggest extends RhoverElement {
    static readonly observedAttributes = OBSERVED["rhover-suggest"];
    protected readonly partnerOnly = true;

    protected async build(settings: Settings, current: () => boolean): Promise<void> {
      this.wrap.hidden = true;
      let catalog: Catalog;
      try {
        catalog = await readCatalog(settings);
      } catch (error) {
        if (current()) warn(`no suggestion: the catalog could not be read (${(error as EmbedError).reason}).`);
        return;
      }
      if (!current()) return;
      const pick = choose(settings, catalog, this.getAttribute("context-text") ?? "");
      if (!pick) return;
      const label = readLabel(this.getAttribute("label"), DEFAULT_LABEL);
      const [button, ...rest] = this.action(label);
      button?.addEventListener("click", () => {
        void this.start(settings, { practiceArea: pick.practiceArea.id, jurisdiction: pick.jurisdiction?.id });
      });
      this.wrap.append(
        el(
          "div",
          { class: "panel" },
          el("p", { class: "question" }, question(pick.practiceArea.label, pick.jurisdiction?.label)),
          el("div", {}, button as HTMLElement, ...rest, this.status),
        ),
      );
      this.wrap.hidden = false;
    }
  }

  return { "rhover-button": RhoverButton, "rhover-help-picker": RhoverHelpPicker, "rhover-suggest": RhoverSuggest };
}

/** Whether `tab` is still the blank tab opened for Rhover: neither closed nor taken elsewhere by the person. */
function blank(tab: Window): boolean {
  try {
    return !tab.closed && tab.location.href === "about:blank";
  } catch {
    return false;
  }
}

/** Navigate `target` itself to `url` through a link of its own document marked `noreferrer`. */
function go(target: Window, url: string): void {
  const link = target.document.createElement("a");
  link.href = url;
  link.target = "_self";
  link.rel = "noreferrer";
  link.click();
}

function fill(select: HTMLElement, items: readonly Item[], prompt: string, chosen: string | undefined): void {
  select.replaceChildren(el("option", { value: "" }, prompt));
  for (const item of items) select.append(el("option", { value: item.id }, item.label));
  if (chosen && items.some((i) => i.id === chosen)) (select as HTMLSelectElement).value = chosen;
  else if (chosen) warn(`"${chosen}" is not in the catalog; nothing is preselected.`);
  select.removeAttribute("disabled");
}

/** The suggestion: the host's catalog ids when valid, otherwise a match of `context-text` in the browser. */
function choose(settings: Settings, catalog: Catalog, context: string) {
  const byId = (items: readonly Item[], id: string | undefined) => (id ? items.find((i) => i.id === id) : undefined);
  const given = byId(catalog.specialties, settings.practiceArea);
  if (settings.practiceArea && !given) warn(`practice-area "${settings.practiceArea}" is not an active practice area.`);
  const matched = given ? null : suggest(context.slice(0, MAX_CONTEXT), catalog.specialties, catalog.jurisdictions);
  const practiceArea = given ?? matched?.practiceArea;
  if (!practiceArea) return null;
  const jurisdiction = byId(catalog.jurisdictions, settings.jurisdiction) ?? matched?.jurisdiction;
  return { practiceArea, jurisdiction };
}

/**
 * Define the three elements in this page's registry. Safe to call more than
 * once and on a server (it does nothing there). An element another copy of
 * the script already defined is left alone.
 */
export function defineElements(): void {
  if (!supported()) {
    if (typeof window !== "undefined") warn("this browser cannot show Rhover's elements.");
    return;
  }
  const classes = makeClasses();
  for (const name of ELEMENT_NAMES) {
    const existing = customElements.get(name) as { rhoverVersion?: string } | undefined;
    if (existing) {
      if (existing.rhoverVersion !== VERSION) {
        warn(
          `<${name}> is already defined by Rhover ${existing.rhoverVersion ?? "(unknown)"}; ${VERSION} is not used.`,
        );
      }
      continue;
    }
    customElements.define(name, classes[name]);
  }
}
