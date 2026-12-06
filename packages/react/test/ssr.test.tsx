import { renderToString } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { RhoverButton, RhoverHelpPicker, RhoverSuggest } from "../src/index.js";

const KEY = `rho_live_pk_${"A".repeat(43)}`;

describe("server rendering", () => {
  it("outputs only the empty element with its attributes", () => {
    const html = renderToString(
      <RhoverButton
        publishableKey={KEY}
        practiceArea="trademark_registration"
        label="Talk to a lawyer"
        theme="dark"
        className="cta"
        onOpen={() => undefined}
      />,
    );
    expect(html).toBe(
      `<rhover-button publishable-key="${KEY}" practice-area="trademark_registration" label="Talk to a lawyer" theme="dark" class="cta"></rhover-button>`,
    );
  });

  it("renders the picker and the suggestion the same way", () => {
    expect(renderToString(<RhoverHelpPicker publishableKey={KEY} apiOrigin="http://localhost:9" />)).toBe(
      `<rhover-help-picker publishable-key="${KEY}" api-origin="http://localhost:9"></rhover-help-picker>`,
    );
    expect(renderToString(<RhoverSuggest publishableKey={KEY} contextText="a <b>trademark</b>" />)).toBe(
      `<rhover-suggest publishable-key="${KEY}" context-text="a &lt;b&gt;trademark&lt;/b&gt;"></rhover-suggest>`,
    );
  });
});
