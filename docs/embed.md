# Rhover on your web pages (embeddable components)

Rhover's web components put a **button** on your page that starts a person's request on Rhover: a partner app's
button, a help picker, a context-aware suggestion, and a lawyer's or firm's own button. They are framework-independent
custom elements (`<rhover-button>`, `<rhover-help-picker>`, `<rhover-suggest>`) in one small script, with a React
wrapper. Every example below is a complete file in [`examples/embed/`](../examples/embed), and CI opens each one in
Google Chrome against a local mock of Rhover's embed routes, so what you read here is what runs.

> **Status.** Rhover's embed routes, its sandbox and the hosted script are built but not live, and nothing here is
> published: Rhover's website will serve the script at the addresses below at go-live, and `@rhover/embed` and
> `@rhover/react` will be published then. Until then, try everything locally (see [Try it locally](#try-it-locally)).

## What a widget does, and never does

A widget only **starts**. When the person clicks, it opens Rhover's website in a new tab; there the person signs in,
writes the matter, sees who Rhover proposes and approves the request themselves. The widget:

- never lists, ranks or shows a lawyer, and sends nothing about the person: no name, no text, no page address;
- sends only your publishable key (or your Website link's public reference), its own version and the catalog ids you
  gave it;
- keeps no cookies, no storage and no tracking, and calls nothing but Rhover's API;
- works under a strict Content Security Policy, including Trusted Types.

A request a person confirms after starting from your widget carries your partner's name: the person sees it on Rhover,
and you see it only as monthly counts. It changes neither the price nor which lawyers the person is shown.

## Quickstart (five minutes)

1. In Rhover's developer console, create an app and copy its sandbox publishable key (`rho_test_pk_...`) and the
   sandbox API origin.
2. Add your page's origin to the app's origins, for example `http://localhost:8080` while you develop.
3. Paste these two lines into your page, with your key and the sandbox API origin:

<!-- example: examples/embed/html/quickstart-snippet.html -->
```html
<script src="https://rhover.ai/embed/v0.1.0/rhover.js" integrity="sha384-vJu0E4Km5Aedz9cuvacXjuphi48WNVV0juIeorcjOQV/4OERQwzKfGpmNIXeiJFU" crossorigin="anonymous"></script>
<rhover-button publishable-key="YOUR_PUBLISHABLE_KEY" api-origin="YOUR_SANDBOX_API_ORIGIN"></rhover-button>
```

Click the button: Rhover's start page opens in a new tab. To go live, use the app's live key (`rho_live_pk_...`),
remove `api-origin` (live keys always call `https://mcp.rhover.ai`) and add your production origins in the console.

CI follows these steps from a blank page to an opened start page and fails if the quickstart grows beyond three steps
or two lines.

## The script

Each version is one self-contained file at a fixed address on Rhover's website, `/embed/v{version}/rhover.js`,
published with its integrity hash; [`packages/embed/releases/manifest.json`](../packages/embed/releases/manifest.json)
lists every version, its hash and its size. There is no "latest" address, so nothing Rhover deploys later changes the
code on your page; to take a fix, update the version and the hash in your tag. If a version ever has to stop, Rhover
withdraws it on its API (the elements then report `rhover:error`) without touching your page. Always keep the
`integrity` and `crossorigin` attributes: the browser then runs the file only if it is exactly the published one.

## The elements

| Attribute | Elements | Meaning |
|---|---|---|
| `publishable-key` | all | Your app's publishable key. Never a secret key (`rho_..._sk_`): the elements refuse one, show nothing and ask you to revoke it. |
| `website-link` | `rhover-button` | Instead of a key, your own Website link's public reference (see [Your own website](#your-own-website-lawyers-and-firms)). |
| `api-origin` | all | The sandbox API origin, required with a `rho_test_pk_` key. A live key or a Website link always calls production; `api-origin` may then only point at a local mock (`localhost`). |
| `profession` | partner | A profession id from the catalog; omitted, Rhover's default (`lawyer`). |
| `practice-area`, `jurisdiction` | all | Catalog ids to preselect. The person can change them on Rhover before anything is sent. |
| `label` | all | The button text, at most 60 characters. Name a lawyer or firm here yourself if you like: the widget reads nothing but the catalog. |
| `theme` | all | `light`, `dark` or `auto` (the default, the visitor's system setting): the colors of the widget and its "via Rhover" mark. |
| `context-text` | `rhover-suggest` | A short text about your page, matched in the browser against the catalog's labels. It is never sent anywhere. |

**`<rhover-button>`** starts at once, with the ids you preselected.

<!-- example: examples/embed/html/partner.html -->
```html
<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Example Shop: protect your brand</title>
    <link rel="stylesheet" href="site.css">
    <link rel="stylesheet" href="partner.css">
    <script src="https://rhover.ai/embed/v0.1.0/rhover.js" integrity="sha384-vJu0E4Km5Aedz9cuvacXjuphi48WNVV0juIeorcjOQV/4OERQwzKfGpmNIXeiJFU" crossorigin="anonymous"></script>
    <script src="events.js" defer></script>
  </head>
  <body>
    <main>
      <h1>Protect your brand</h1>
      <p>Registering a trademark for your shop? A lawyer licensed in your state can file it for you.</p>
      <rhover-button
        publishable-key="YOUR_PUBLISHABLE_KEY"
        api-origin="YOUR_SANDBOX_API_ORIGIN"
        practice-area="trademark_registration"
        jurisdiction="US-CA"
        label="Talk to a trademark lawyer"
      ></rhover-button>
      <p id="rhover-status" role="status"></p>
    </main>
  </body>
</html>
```

**`<rhover-help-picker>`** lets the person choose the kind of help and the place from Rhover's public catalog, then
continues the same way. It chooses a kind of help, never a lawyer.

<!-- example: examples/embed/html/help-picker.html -->
```html
<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Example Shop: legal help</title>
    <link rel="stylesheet" href="site.css">
    <script src="https://rhover.ai/embed/v0.1.0/rhover.js" integrity="sha384-vJu0E4Km5Aedz9cuvacXjuphi48WNVV0juIeorcjOQV/4OERQwzKfGpmNIXeiJFU" crossorigin="anonymous"></script>
    <script src="events.js" defer></script>
  </head>
  <body>
    <main>
      <h1>Get legal help</h1>
      <p>Tell Rhover what kind of help you need. You sign in, describe your matter and choose on Rhover.</p>
      <rhover-help-picker publishable-key="YOUR_PUBLISHABLE_KEY" api-origin="YOUR_SANDBOX_API_ORIGIN"></rhover-help-picker>
      <p id="rhover-status" role="status"></p>
    </main>
  </body>
</html>
```

**`<rhover-suggest>`** shows a one-line question ("Need help with trademark registration in California?") with the
button, only when your catalog ids or your `context-text` clearly match exactly one practice area. Otherwise it shows
nothing, so it never pushes a lawyer where none is needed.

<!-- example: examples/embed/html/suggest.html -->
```html
<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Example Blog: naming your bakery</title>
    <link rel="stylesheet" href="site.css">
    <script src="https://rhover.ai/embed/v0.1.0/rhover.js" integrity="sha384-vJu0E4Km5Aedz9cuvacXjuphi48WNVV0juIeorcjOQV/4OERQwzKfGpmNIXeiJFU" crossorigin="anonymous"></script>
    <script src="events.js" defer></script>
  </head>
  <body>
    <main>
      <article>
        <h1>Naming your bakery</h1>
        <p>Before you print the signs, check that nobody else uses the name in California.</p>
        <rhover-suggest
          publishable-key="YOUR_PUBLISHABLE_KEY"
          api-origin="YOUR_SANDBOX_API_ORIGIN"
          context-text="Registering a trademark for a bakery in California"
        ></rhover-suggest>
      </article>
      <article>
        <h1>Ten tips for better sourdough</h1>
        <p>Nothing legal here, so the suggestion below shows nothing.</p>
        <rhover-suggest
          publishable-key="YOUR_PUBLISHABLE_KEY"
          api-origin="YOUR_SANDBOX_API_ORIGIN"
          context-text="Ten tips for better sourdough"
        ></rhover-suggest>
      </article>
      <p id="rhover-status" role="status"></p>
    </main>
  </body>
</html>
```

## Your own website (lawyers and firms)

A lawyer or a firm puts the button form of their **Website link** on their own site. It needs no developer account and
no key: it carries the link's public reference, which Rhover's console shows next to the link. The link is bound on
Rhover to that one lawyer or that one firm, so the request goes only to them: a lawyer's button makes a request to that
lawyer; a firm's button lets the person name a lawyer of the firm or ask Rhover to propose up to three of the firm's
lawyers in fair turns. Nothing the page sends can change who is asked, and the button works only on the site address the
link names. It is priced like the same request made on Rhover.

<!-- example: examples/embed/html/lawyer-site.html -->
```html
<!doctype html>
<html lang="en">
  <head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Avery Example, trademark lawyer</title>
    <link rel="stylesheet" href="site.css">
    <script src="https://rhover.ai/embed/v0.1.0/rhover.js" integrity="sha384-vJu0E4Km5Aedz9cuvacXjuphi48WNVV0juIeorcjOQV/4OERQwzKfGpmNIXeiJFU" crossorigin="anonymous"></script>
    <script src="events.js" defer></script>
  </head>
  <body>
    <main>
      <h1>Avery Example</h1>
      <p>Trademark registration and disputes in California and New York.</p>
      <rhover-button website-link="YOUR_WEBSITE_LINK" label="Request an introduction to Avery Example"></rhover-button>
      <p id="rhover-status" role="status"></p>
    </main>
  </body>
</html>
```

A firm's button is the same element with the firm's Website link
([`examples/embed/html/firm-site.html`](../examples/embed/html/firm-site.html)). The help picker and the suggestion are
for partner apps only.

## Branding

Set `--rhover-accent`, `--rhover-radius` and `--rhover-font` on the element, and style `::part(button)`:

```css
rhover-button {
  --rhover-accent: #4b2bd6;
  --rhover-radius: 999px;
}
rhover-button::part(button) {
  letter-spacing: 0.01em;
}
```

The widget checks the button's contrast when it renders: text is light or dark to suit your accent, and if your colors
would fall below 4.5:1 it uses Rhover's own instead. The small "via Rhover" mark sits outside every part and stays
visible.

## Events

| Event | `detail` | When |
|---|---|---|
| `rhover:open` | none | Rhover opened in a new tab (or in this tab, when the browser allowed no new one and your page is not in a frame). |
| `rhover:error` | `{ reason }` | The widget could not start, or is configured wrongly. |

The events never carry a handoff id or anything about the person. `reason` is a configuration problem
(`secret_key_refused`, `missing_source`, `invalid_source`, `invalid_publishable_key`, `invalid_website_link`,
`invalid_api_origin`, `partner_only`), a refusal Rhover's API reports to your page (`embed_rate_limited`,
`practice_area_unavailable`, ...), `popup_blocked` (the browser allowed no new tab and your page is in a frame, which
Rhover never opens in; if the frame is sandboxed, its `sandbox` attribute needs
`allow-popups allow-popups-to-escape-sandbox`), `network` (offline, or refused before your page may read the answer: an
origin not in the app's list, a withdrawn version, a suspended app) or `unexpected_response`. The visitor sees a short
message in the widget; the console tells you more.

## Content Security Policy

The widget needs only the script's origin and the API's:

```text
script-src https://rhover.ai; connect-src https://mcp.rhover.ai
```

It uses no inline script, no inline style and no `eval`, and creates no Trusted Types policy, so it runs under
`require-trusted-types-for 'script'` with `trusted-types 'none'` and without any `style-src`. CI checks this with the
strictest such policy and fails on any violation.

## Accessibility

A native button with a visible focus ring and a 44 by 44 pixel target, described as "Opens Rhover in a new tab"; the
picker's controls are labelled; errors are announced politely; reduced motion and forced colors are respected. CI runs
axe (WCAG 2.2 AA) on every example in the light and dark themes, keyboard-only use and the browser's accessibility tree.

## React

`@rhover/react` wraps the same elements as `RhoverButton`, `RhoverHelpPicker` and `RhoverSuggest`, with `onOpen` and
`onError` props. The elements are defined only in the browser, so server rendering outputs just the empty tag.

<!-- example: examples/embed/react/app.tsx -->
```tsx
// A React page with Rhover's button and help picker (@rhover/react).
import { RhoverButton, RhoverHelpPicker } from "@rhover/react";
import { useState } from "react";
import { createRoot } from "react-dom/client";

const PUBLISHABLE_KEY = "YOUR_PUBLISHABLE_KEY"; // rho_test_pk_... from the developer console
const API_ORIGIN = "YOUR_SANDBOX_API_ORIGIN"; // the sandbox API origin; leave it out with a live key

function App() {
  const [status, setStatus] = useState("");
  return (
    <main>
      <h1>Protect your brand</h1>
      <p>Registering a trademark? A lawyer licensed in your state can file it for you.</p>
      <RhoverButton
        publishableKey={PUBLISHABLE_KEY}
        apiOrigin={API_ORIGIN}
        practiceArea="trademark_registration"
        onOpen={() => setStatus("Rhover opened in a new tab.")}
        onError={(reason) => setStatus(`Rhover could not start (${reason}).`)}
      />
      <h2>Something else?</h2>
      <RhoverHelpPicker publishableKey={PUBLISHABLE_KEY} apiOrigin={API_ORIGIN} />
      <p role="status">{status}</p>
    </main>
  );
}

const root = document.getElementById("root");
if (root) createRoot(root).render(<App />);
```

## From your server: links in your emails and apps

A page with the widget is the browser channel. For a link in your own emails or app, call `handoff.create` from your
server with the app's secret key at the moment the person clicks, and redirect them to the returned address. Never put
a handoff address itself into an email: it must be opened within 30 minutes and works once. See
[backend REST](backend-rest.md#a-link-from-your-emails-or-app) and [Python](python.md#a-link-from-your-emails-or-app).

## Try it locally

With Node.js 22.18 or later, [uv](https://docs.astral.sh/uv/) and Google Chrome:

```sh
npm ci && npm run build
npm run demo --workspace @rhover/embed   # prints the example pages' local addresses
```

The demo serves the examples, the built script and a local mock of Rhover's embed routes (made-up keys, fictional
data). To run the browser tests: `npm run test:browser --workspace @rhover/embed`.
