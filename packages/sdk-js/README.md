# @rhover/sdk

The official JavaScript and TypeScript client for [Rhover Connect](../../README.md): Rhover's API for apps and
partner apps, typed from Rhover's OpenAPI document. Server-side only; no runtime dependencies (`fetch` and Web Crypto),
ES modules and CommonJS. Supports Node 22.12+ (CI tests the latest Node 22 and Node 24); running the `.ts` examples
directly (`node catalog.ts`) needs Node 22.18+. Deno, Bun and edge runtimes are expected to work, but they are not tested
yet.

> **Not published yet.** The package name is proposed and not reserved; Rhover publishes it when its production service
> goes live. The webhook verification scheme is **provisional** until Rhover approves design note D-285.

<!-- example: examples/backend-rest/catalog.ts -->
```ts
// Read your app's own record and the catalog it may use, with the app's secret key.
// Run from your server: RHOVER_SECRET_KEY=rho_test_sk_... RHOVER_BASE_URL=<sandbox API origin> node catalog.ts
import { Rhover } from "@rhover/sdk";

const rhover = new Rhover(); // reads RHOVER_SECRET_KEY (and RHOVER_BASE_URL for the sandbox)

const app = await rhover.app.get();
console.log(`${app.name}: ${app.status} (${app.mode}), up to ${app.requestsPerMinute} requests a minute`);

for (const profession of (await rhover.profession.list()).items) {
  const areas = await rhover.specialty.list({ profession: profession.id });
  const places = await rhover.jurisdiction.list({ profession: profession.id });
  console.log(`${profession.label}: ${areas.items.length} practice areas in ${places.items.length} jurisdictions`);
  for (const area of areas.items) console.log(`  ${area.id}  ${area.label}`);
}
```

- `new Rhover()`: your app's own calls with its secret key (`rho_live_sk_` production, `rho_test_sk_` sandbox with
  `baseUrl`). A key never acts for a person, and the client refuses to start in a browser.
- `RhoverOAuth`: sign a person in through your partner app (discovery, PKCE, code exchange, refresh).
- `Rhover.forPerson({ accessToken, refresh })`: a partner app acting for one person who allowed it on Rhover; an
  expired token is renewed through your `refresh` and the call repeated once.
- Typed errors per failure code, safe automatic retries, `paginate`, `follow(next)`, and an `operationId` filled in
  where a change needs a fresh one (`newOperationId()` to choose your own).
- `webhooks.verify` (also `@rhover/sdk/webhooks`): check a delivery's signature and age, and refuse an id repeated
  within twice the tolerance through a pluggable `ReplayStore` (provisional scheme); keep handling idempotent for
  later repeats.

The guide, with every example CI runs: [docs/backend-rest.md](../../docs/backend-rest.md).

## Development

`src/generated/` is generated from [`openapi/`](../../openapi) by `uv run rc-sdk generate`; do not edit it.

```sh
npm ci                                # from the repository root
npm run build -w @rhover/sdk
npm run check -w @rhover/sdk          # tsc and Biome
npm test -w @rhover/sdk               # vitest against the mock (needs uv, see CONTRIBUTING.md)
```

Licensed under the [Apache License 2.0](LICENSE).
