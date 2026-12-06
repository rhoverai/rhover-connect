# @rhover/react

React components for Rhover's embeddable widgets: `RhoverButton`, `RhoverHelpPicker` and `RhoverSuggest`, thin
wrappers over the custom elements of [`@rhover/embed`](../embed). They start a person's request on
[Rhover](https://rhover.ai) in a new tab and never show a lawyer.

> **Status.** Not published yet, and Rhover's embed routes are not live. npm will carry this package at go-live.

```tsx
import { RhoverButton } from "@rhover/react";

<RhoverButton
  publishableKey="rho_live_pk_..."
  practiceArea="trademark_registration"
  onOpen={() => console.log("Rhover opened")}
  onError={(reason) => console.warn(reason)}
/>;
```

Props mirror the elements' attributes (`publishableKey`, `websiteLink`, `apiOrigin`, `profession`, `practiceArea`,
`jurisdiction`, `label`, `theme`, and `contextText` for the suggestion), with `onOpen` and `onError` for the events.
The elements are defined only in the browser, after mounting, so server rendering outputs just the empty tag. React 18
or later. The guide: [docs/embed.md](../../docs/embed.md#react).
