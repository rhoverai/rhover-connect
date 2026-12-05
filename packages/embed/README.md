# @rhover/embed

Rhover's embeddable web components: `<rhover-button>`, `<rhover-help-picker>` and `<rhover-suggest>`. They start a
person's request on [Rhover](https://rhover.ai) in a new tab, where the person signs in and approves everything
themselves; they never show a lawyer, send nothing about the person and keep no cookies or storage.

> **Status.** Not published yet, and Rhover's embed routes are not live. Rhover's website will serve the script and
> npm will carry this package at go-live.

Most sites paste the hosted script, one self-contained file per version with its integrity hash (see
[`releases/manifest.json`](releases/manifest.json)):

```html
<script src="https://rhover.ai/embed/v0.1.0/rhover.js" integrity="sha384-GfjFuT4ElgjgQr+TGpOABFf9I2CbrtcFVgIuf6lBlAfOe4lk8wycfzomK+3g8JXH" crossorigin="anonymous"></script>
<rhover-button publishable-key="rho_live_pk_..."></rhover-button>
```

Bundled apps can use this package, the same code, and define the elements themselves (in the browser; on a server it
does nothing):

```ts
import { defineElements } from "@rhover/embed";

defineElements();
```

React apps use [`@rhover/react`](../react). The guide, with every attribute, branding, events, the Content Security
Policy and accessibility: [docs/embed.md](../../docs/embed.md).

## Development

```sh
npm run build --workspace @rhover/embed          # dist/esm (the package) and dist/script/rhover.js (the hosted file)
npm test --workspace @rhover/embed               # unit tests
npm run test:browser --workspace @rhover/embed   # Google Chrome against the local mock (needs uv)
npm run demo --workspace @rhover/embed           # the examples in your own browser
```

The hosted file must stay under its size budget (8 KB gzip-compressed; the build fails above it). A release writes the
file of its version to `releases/<version>/rhover.js` with its hashes: `uv run rc-release --target embed bump minor`
(see [CONTRIBUTING.md](../../CONTRIBUTING.md#releasing)). A released file never changes.
