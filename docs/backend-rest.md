# Rhover from your backend (REST, JavaScript and TypeScript)

This guide calls Rhover's HTTP API from a server: with the JavaScript and TypeScript SDK
([`@rhover/sdk`](../packages/sdk-js)) or with plain HTTP. Every example below is a complete program in
[`examples/backend-rest/`](../examples/backend-rest), and CI runs each one against a local mock of the API built from
Rhover's OpenAPI document, so what you read here is what runs.

> **Status.** Rhover's production API and sandbox are not open to self-service developers yet, and nothing here is
> published to npm. The app routes (`/v1/app/operations/*`) belong to Rhover Connect's apps and keys, which are built
> but not live; the SDK describes them provisionally until Rhover's published API document does (see
> [`openapi/README.md`](../openapi/README.md)).

## Two kinds of credential

| You want to | Credential | Client |
|---|---|---|
| Call Rhover as your **app**: its own record, the catalog it may use | the app's **secret key**, `rho_live_sk_...` (production) or `rho_test_sk_...` (sandbox), from the developer console | `new Rhover()` |
| Act **for one person** who signed in to Rhover through your app and allowed it | that person's **OAuth access token** for your app | `new RhoverForPerson({ accessToken })` |

A key identifies your app and never acts for a person: nothing about a person is reachable with it. Only a person's own
sign-in and their **Allow** on Rhover lets your app act for them, and only for the operations they allowed. Both
credentials are for servers. The SDK refuses to start in a browser, and Rhover refuses a secret key sent with a browser
`Origin`; web pages will use Rhover's embeddable components instead.

The key decides the environment. `rho_live_` keys call production, `https://mcp.rhover.ai`. `rho_test_` keys call the
sandbox, whose API origin the developer console shows: pass it as `baseUrl` or set `RHOVER_BASE_URL`. The SDK refuses a
test key against production, and never sends a credential over plain `http` except to this machine.

## Install

```sh
npm install @rhover/sdk   # after Rhover publishes it; until then, build packages/sdk-js from this repository
```

Node 22.12 or later, Deno, Bun and edge runtimes are supported; the SDK has no runtime dependencies.

## Your app and its catalog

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

Each operation is a method named after the operation (`profession.list` is `rhover.profession.list`), with its input
and output typed from Rhover's OpenAPI document. `rhover.call("app.get", {})` calls any operation by name.

## Without an SDK

Every operation is one JSON `POST` to `/v1/app/operations/{name}` (app routes) or `/v1/agent/operations/{name}`
(acting for a person), with `Authorization: Bearer ...`, `Content-Type: application/json` and
`Rhover-Contract-Version: 1`:

<!-- example: examples/backend-rest/curl.sh -->
```sh
#!/bin/sh
# The app routes without an SDK: one JSON POST per operation, from your server.
# RHOVER_BASE_URL is the API origin (production https://mcp.rhover.ai, or the sandbox's).
set -eu

call() {
  curl --silent --show-error --fail-with-body \
    --header "Authorization: Bearer $RHOVER_SECRET_KEY" \
    --header "Content-Type: application/json" \
    --header "Rhover-Contract-Version: 1" \
    --data "$2" \
    "$RHOVER_BASE_URL/v1/app/operations/$1"
  echo
}

call app.get '{}'
call specialty.list '{"profession": "lawyer"}'
```

## Sending a request for a person

The person signs in to Rhover through your app's OAuth client and allows it on Rhover. With their access token your
app can match lawyers, prepare a request and follow it. Sending a new request always waits for the person's approval on
Rhover:

<!-- example: examples/backend-rest/hire.ts -->
```ts
// A partner app sends an introduction request for a person who signed in to Rhover through it.
// The person approves the request on Rhover itself; your app can never approve for them.
// RHOVER_ACCESS_TOKEN is the person's OAuth access token for your app.
import { HumanActionRequiredError, newOperationId, RhoverForPerson } from "@rhover/sdk";

const rhover = new RhoverForPerson({ accessToken: process.env.RHOVER_ACCESS_TOKEN ?? "" });

// 1. Lawyers who can take the matter, in neutral rotation (ids copied from the catalog).
const match = await rhover.request.own.match({
  operationId: newOperationId(),
  matter: { practiceArea: "trademark_registration", jurisdiction: "US-CA" },
  matching: { kind: "rotation" },
});
if (match.outcome !== "matched" || match.selectionToken === null) throw new Error(`No match: ${match.reason}`);

// 2. Preview the request. Show the person all of it, and continue only if they agree.
const preview = await rhover.request.own.preview({
  operationId: newOperationId(),
  action: "create",
  selectionToken: match.selectionToken,
  recipientProfileIds: match.candidates.map((lawyer) => lawyer.profileId),
  request: {
    client: { kind: "requester" },
    otherParties: { state: "none" },
    story: "I run a small bakery and want to register its name as a trademark.",
  },
});
console.log(preview.preview.summary);

// 3. Confirm. A new request from a partner app is held until the person approves it on Rhover.
const confirmation = preview.confirmation.input;
try {
  await rhover.request.own.confirm(confirmation);
} catch (error) {
  if (!(error instanceof HumanActionRequiredError) || error.next === null || !("operation" in error.next)) throw error;
  console.log(`Ask the person to approve on Rhover: ${error.next.url}`);
  // 4. Read the approval until the person answers (here every few seconds).
  for (;;) {
    const approval = (await rhover.follow(error.next)) as { state: string };
    if (approval.state === "approved") break;
    if (approval.state !== "awaiting_approval") throw new Error(`Not sent: ${approval.state}`);
    await new Promise((resolve) => setTimeout(resolve, 3000));
  }
}

// 5. Repeat the identical confirm once: now it sends. Repeating it again never sends twice.
const sent = await rhover.request.own.confirm(confirmation);
console.log(`Request ${sent.requestId}: ${sent.outcome}`);
```

`operationId` makes a change safe to repeat: Rhover answers a repeat of the identical input with the first result
(`repeated: true`) instead of acting twice. Generate a fresh one with `newOperationId()` for each new action, and copy
the one in a preview's confirmation unchanged.

## Following requests

`paginate` follows `cursor` while `hasMore`:

<!-- example: examples/backend-rest/requests.ts -->
```ts
// Follow the requests your app created for a person: every page, newest first.
import { RhoverForPerson } from "@rhover/sdk";

const rhover = new RhoverForPerson({
  // A function is called for every request, so it can return a refreshed token.
  accessToken: async () => process.env.RHOVER_ACCESS_TOKEN ?? "",
});

const counts = new Map<string, number>();
for await (const request of rhover.paginate("request.own.list", { limit: 10 })) {
  counts.set(request.state, (counts.get(request.state) ?? 0) + 1);
  const lawyer = request.lawyerName ? ` with ${request.lawyerName}` : "";
  console.log(`${request.createdAt}  ${request.practiceArea} in ${request.jurisdiction}: ${request.state}${lawyer}`);
}
console.log(Object.fromEntries(counts));
```

## Errors and retries

Rhover's failures, `{"ok": false, "error": {"code", "reason", "message", "field", "next", ...}}`, are thrown as an
`APIError` subclass chosen by `code`: `InvalidInputError`, `AuthenticationRequiredError`, `DeniedError`,
`RateLimitedError`, `HumanActionRequiredError` and so on. `error.reason` is the precise cause (for example
`key_environment_mismatch` or `profession_unavailable`), `error.failure.message` is written to be shown to the person,
and `error.next` is what to do next. Configuration mistakes throw `ConfigurationError` before anything is sent; a
connection that fails throws `RhoverConnectionError` (`RhoverTimeoutError` after `timeoutMs`).

The SDK repeats a call on its own, at most `maxRetries` times (default 2), only when that cannot do anything twice:

- after `rate_limited`, for any operation, waiting `retryAfterSeconds` (a wait over 60 seconds is thrown to you
  instead);
- after a lost answer, `uncertain`, a gateway error or `unavailable` with `Retry-After`, only for reads and for
  changes that carry an `operationId`, with the identical body.

## Webhooks (provisional)

> **Provisional.** Rhover's webhook signing scheme is being specified in design note D-285 and is not approved yet.
> `webhooks.verify` is the interface the SDK will keep, but the scheme behind it (the
> [Standard Webhooks](https://www.standardwebhooks.com) scheme) may change before Rhover sends its first webhook. Do
> not build on the exact headers or signature format yet.

Verify every delivery with the raw body before trusting it, reject anything `verify` refuses, and handle each delivery
id once:

<!-- example: examples/backend-rest/webhook-receiver.ts -->
```ts
// Receive Rhover webhooks: verify each delivery before trusting it, and handle each id once.
// The signing scheme is provisional until Rhover approves design note D-285.
import { createServer } from "node:http";
import { webhooks } from "@rhover/sdk";

const secret = process.env.RHOVER_WEBHOOK_SECRET ?? ""; // the endpoint's whsec_... signing secret
const handled = new Set<string>(); // use your database in production

createServer(async (req, res) => {
  if (req.method !== "POST" || req.url !== "/webhooks/rhover") {
    res.writeHead(404).end();
    return;
  }
  const chunks: Buffer[] = [];
  for await (const chunk of req) chunks.push(chunk as Buffer);
  try {
    // The raw body, exactly as received: parsing and re-serializing would break the signature.
    const delivery = await webhooks.verify({ payload: Buffer.concat(chunks), headers: req.headers, secret });
    if (!handled.has(delivery.id)) {
      handled.add(delivery.id);
      console.log("event", delivery.id, delivery.payload); // ids and coarse states only: read details from Rhover
    }
    res.writeHead(204).end();
  } catch (error) {
    if (error instanceof webhooks.WebhookVerificationError) {
      res.writeHead(400).end(); // not from Rhover, altered, or too old: ignore it
      return;
    }
    res.writeHead(500).end();
  }
}).listen(Number(process.env.PORT ?? 3000), "127.0.0.1");
```

`verify` refuses deliveries more than five minutes old or in the future (`toleranceSeconds`), so a recorded delivery
cannot be replayed later.
