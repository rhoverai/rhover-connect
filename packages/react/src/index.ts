/**
 * React components for Rhover's embeddable widgets: `RhoverButton`,
 * `RhoverHelpPicker` and `RhoverSuggest`, thin wrappers over the custom
 * elements of `@rhover/embed` (the same code as the hosted script).
 *
 * The elements are defined only in the browser, after the component mounts,
 * so server rendering outputs just the empty element tag: no widget content,
 * no request and no DOM access on the server.
 *
 * ```tsx
 * <RhoverButton publishableKey="rho_live_pk_..." practiceArea="trademark_registration" onOpen={() => track()} />
 * ```
 */

import { defineElements, type RhoverErrorDetail } from "@rhover/embed";
import { createElement, type ReactElement, useEffect, useRef } from "react";

export { VERSION } from "@rhover/embed";

interface CommonProps {
  /** Your app's publishable key, `rho_live_pk_...` (production) or `rho_test_pk_...` (the sandbox). Never a secret key. */
  publishableKey?: string;
  /** The API origin: needed with a sandbox key (the console shows it); omit it with a live key. */
  apiOrigin?: string;
  /** A profession id from the catalog; omitted, Rhover's default (lawyer). */
  profession?: string;
  /** A practice area id to preselect; the person can change it on Rhover. */
  practiceArea?: string;
  /** A jurisdiction id to preselect; the person can change it on Rhover. */
  jurisdiction?: string;
  /** The button text, at most 60 characters. */
  label?: string;
  /** `light`, `dark` or `auto` (the default: the visitor's system setting). */
  theme?: "light" | "dark" | "auto";
  id?: string;
  className?: string;
  /**
   * Rhover opened in a new tab (or in this tab, when the browser allowed no new one and your page is not in a
   * frame). No detail is given.
   */
  onOpen?: () => void;
  /**
   * The widget could not start, or is configured wrongly; `reason` says why. `popup_blocked` means the browser
   * allowed no new tab and your page is in a frame, which Rhover never opens in.
   */
  onError?: (reason: string) => void;
}

export interface RhoverButtonProps extends CommonProps {
  /** Instead of a key: your own Website link's public reference (a lawyer's or firm's own site). */
  websiteLink?: string;
}

export type RhoverHelpPickerProps = CommonProps;

export interface RhoverSuggestProps extends CommonProps {
  /** Short text about the page (a title, a sentence) matched in the browser; it is never sent anywhere. */
  contextText?: string;
}

const ATTRIBUTES = {
  publishableKey: "publishable-key",
  websiteLink: "website-link",
  apiOrigin: "api-origin",
  profession: "profession",
  practiceArea: "practice-area",
  jurisdiction: "jurisdiction",
  label: "label",
  theme: "theme",
  contextText: "context-text",
} as const;

type AnyProps = RhoverButtonProps & RhoverSuggestProps;

function useRhoverElement(tag: string, props: AnyProps): ReactElement {
  const ref = useRef<HTMLElement>(null);
  useEffect(() => {
    defineElements();
  }, []);
  const { onOpen, onError } = props;
  useEffect(() => {
    const element = ref.current;
    if (!element) return;
    const opened = () => onOpen?.();
    const failed = (event: Event) => onError?.((event as CustomEvent<RhoverErrorDetail>).detail.reason);
    element.addEventListener("rhover:open", opened);
    element.addEventListener("rhover:error", failed);
    return () => {
      element.removeEventListener("rhover:open", opened);
      element.removeEventListener("rhover:error", failed);
    };
  }, [onOpen, onError]);
  const attributes: Record<string, unknown> = { ref };
  for (const [prop, attribute] of Object.entries(ATTRIBUTES)) {
    const value = props[prop as keyof typeof ATTRIBUTES];
    if (value !== undefined) attributes[attribute] = String(value);
  }
  if (props.id !== undefined) attributes.id = props.id;
  if (props.className !== undefined) attributes.className = props.className;
  return createElement(tag, attributes);
}

/** A button that starts a request on Rhover: a partner app's (publishable key) or your own site's (Website link). */
export function RhoverButton(props: RhoverButtonProps): ReactElement {
  return useRhoverElement("rhover-button", props);
}

/** A practice area and place picker from the public catalog, ending in the same start. Partner apps only. */
export function RhoverHelpPicker(props: RhoverHelpPickerProps): ReactElement {
  return useRhoverElement("rhover-help-picker", props);
}

/** A one-line suggestion shown only when the page's context clearly matches one practice area. Partner apps only. */
export function RhoverSuggest(props: RhoverSuggestProps): ReactElement {
  return useRhoverElement("rhover-suggest", props);
}
