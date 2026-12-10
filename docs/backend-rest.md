# Rhover from your backend (REST, JavaScript and TypeScript)

This guide calls Rhover's HTTP API from a server: with the JavaScript and TypeScript SDK
([`@rhover/sdk`](../packages/sdk-js)) or with plain HTTP. Every example below is a complete program in
[`examples/backend-rest/`](../examples/backend-rest), and CI runs each one against a local mock of the API built from
Rhover's OpenAPI document, so what you read here is what runs.

> **Status.** Rhover's production API and sandbox are not open to self-service developers yet, and nothing here is
> published to npm. The app routes (`/v1/app/operations/*`) belong to Rhover Connect's apps and keys, which are built
> but not live; the SDK describes them provisionally until Rhover's published API document does (see
> [`openapi/README.md`](../openapi/README.md)). The same holds for `handoff.create`, which starts a person's request on
> Rhover from your own link (phase 3, embeds and handoffs); web pages use the [embeddable components](embed.md).

## Two kinds of credential

| You want to | Credential | Client |
|---|---|---|
| Call Rhover as your **app**: its own record, the catalog it may use | the app's **secret key**, `rho_live_sk_...` (production) or `rho_test_sk_...` (sandbox), from the developer console | `new Rhover()` |
| Act **for one person** who signed in to Rhover through your app and allowed it | that person's **OAuth access token** for your app (`RhoverOAuth`) | `Rhover.forPerson({ accessToken, refresh })` |

A key identifies your app and never acts for a person: nothing about a person is reachable with it. Only a person's own
sign-in and their **Allow** on Rhover lets your app act for them, and only for the operations they allowed. Both
credentials are for servers. The SDK refuses to start in a browser, and Rhover refuses a secret key sent with a browser
`Origin`; web pages will use Rhover's embeddable components instead.

The key decides the environment. `rho_live_` keys call production, `https://mcp.rhover.ai`. `rho_test_` keys call the
sandbox, whose API origin the developer console shows: pass it as `baseUrl` or set `RHOVER_BASE_URL`. The SDK refuses a
test key against production, and never sends a credential over plain `http` except to this machine.

## Install

Rhover has published nothing to npm yet. Until this page says otherwise, install the SDK only from this repository,
built at its release tag:

```sh
git clone --depth 1 --branch sdk-v0.1.1 https://github.com/rhoverai/rhover-connect
cd rhover-connect
npm ci --ignore-scripts
npm run build --workspace @rhover/sdk
npm pack --workspace @rhover/sdk        # writes rhover-sdk-<version>.tgz here
cd ../your-app
npm install ../rhover-connect/rhover-sdk-*.tgz
```

The SDK supports Node 22.12 or later, and CI tests it on the latest Node 22 and Node 24. Running the `.ts` examples
below directly (`node catalog.ts`) needs Node 22.18 or later, which strips TypeScript types by default; on older
versions, compile them first. The SDK has no runtime dependencies and uses only `fetch` and Web Crypto, so Deno, Bun and
edge runtimes are expected to work, but they are not tested yet.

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

## A link from your emails or app

To send a person to Rhover from a link in your own emails or app, point the link at an endpoint of yours that calls
`handoff.create` at the moment of the click and redirects to the address it returns. On Rhover the person signs in,
writes the matter and approves the request themselves; your app never acts for them, and the handoff holds no personal
data. Never put a handoff address itself into an email or message: it must be opened within 30 minutes, works once,
and opens for one browser session only. A request the person confirms from it carries your partner's name, which you
see only in your monthly counts. Web pages use the [embeddable components](embed.md) instead.

<!-- example: examples/backend-rest/handoff-redirect.ts -->
```ts
// Start a person's request on Rhover from your own emails or app: your link points at this endpoint, which creates a
// handoff at the moment the person clicks and sends them on to Rhover. Never email a handoff address itself: it must be
// opened within 30 minutes and works once.
// Run from your server: RHOVER_SECRET_KEY=rho_test_sk_... RHOVER_BASE_URL=<sandbox API origin> node handoff-redirect.ts
import { createServer } from "node:http";
import { Rhover, RhoverError } from "@rhover/sdk";

const rhover = new Rhover(); // reads RHOVER_SECRET_KEY (and RHOVER_BASE_URL for the sandbox)

createServer(async (req, res) => {
  if (req.method !== "GET" || req.url !== "/start-on-rhover") {
    res.writeHead(404).end();
    return;
  }
  try {
    // Optional ids from the catalog preselect the request; the person can change them on Rhover.
    const handoff = await rhover.handoff.create({ practiceArea: "trademark_registration" });
    res.writeHead(303, { Location: handoff.url, "Cache-Control": "no-store", "Referrer-Policy": "no-referrer" });
    res.end();
  } catch (error) {
    console.error(error instanceof RhoverError ? error.message : error);
    res.writeHead(503, { "Content-Type": "text/plain" }).end("Rhover is not available right now. Please try again.");
  }
}).listen(Number(process.env.PORT ?? 8080), () => console.log("listening"));
```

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

## Signing a person in

The person signs in to Rhover through your app's OAuth client and allows it on Rhover. `RhoverOAuth.discover` reads
the authorization server from Rhover's protected-resource metadata (`/.well-known/oauth-protected-resource/mcp`) and
that server's own metadata, and refuses metadata that names another resource or issuer, a plain `http` endpoint or no
PKCE. Then `authorizationUrl` (PKCE S256, a random `state` and the `resource`), `exchangeCode` and `refresh` do the
OAuth steps. The SDK stores no tokens: keep them in your database. `Rhover.forPerson` takes the access token and your
`refresh` function; when Rhover refuses the token as expired or revoked (`authentication_required`), the client calls
`refresh` once, shared by concurrent calls, and repeats the identical call with the new token.

<!-- example: examples/backend-rest/sign-in.ts -->
```ts
// A partner app signs a person in to Rhover (OAuth with PKCE), then acts for them.
// RHOVER_CLIENT_ID is your partner app's OAuth client id; a confidential client also passes
// clientSecret (server-side only). Open http://127.0.0.1:3000/connect to start.
import { randomUUID } from "node:crypto";
import { createServer } from "node:http";
import { type AuthorizationRequest, Rhover, RhoverOAuth, type TokenSet } from "@rhover/sdk";

const port = Number(process.env.PORT ?? 3000);
const redirectUri = `http://127.0.0.1:${port}/callback`; // registered for your OAuth client
const oauth = await RhoverOAuth.discover({ clientId: process.env.RHOVER_CLIENT_ID ?? "" });

const pending = new Map<string, AuthorizationRequest>(); // by session id: use your session store
const tokens = new Map<string, TokenSet>(); // by person: use your database, encrypted

createServer(async (req, res) => {
  const url = new URL(req.url ?? "/", redirectUri);
  const session = /(?:^|;\s*)session=([\w-]+)/.exec(req.headers.cookie ?? "")?.[1] ?? randomUUID();
  if (url.pathname === "/connect") {
    // 1. Send the person to Rhover's sign-in, remembering the state and PKCE verifier.
    const request = await oauth.authorizationUrl({ redirectUri });
    pending.set(session, request);
    res.writeHead(302, { Location: request.url, "Set-Cookie": `session=${session}; HttpOnly; SameSite=Lax` }).end();
    return;
  }
  if (url.pathname === "/callback") {
    // 2. Back from Rhover: check the state, then trade the code for the person's tokens.
    const request = pending.get(session);
    pending.delete(session);
    if (request === undefined || url.searchParams.get("state") !== request.state) {
      res.writeHead(400).end("This sign-in did not start here.");
      return;
    }
    const code = url.searchParams.get("code") ?? "";
    tokens.set(session, await oauth.exchangeCode({ code, codeVerifier: request.codeVerifier, redirectUri }));

    // 3. Act for the person. When the access token expires, refresh renews it and stores the new tokens.
    const person = Rhover.forPerson({
      accessToken: () => tokens.get(session)?.accessToken ?? "",
      refresh: async () => {
        const renewed = await oauth.refresh(tokens.get(session)?.refreshToken ?? "");
        tokens.set(session, renewed);
        return renewed.accessToken;
      },
    });
    const authority = await person.assistant.authority.get();
    console.log(`Connected: ${authority.state}`);
    res.writeHead(200).end(`Connected to Rhover (${authority.state}).`);
    return;
  }
  res.writeHead(404).end();
}).listen(port, "127.0.0.1");
```

A confidential client passes `clientSecret` to `discover`; like every credential here it stays on your server.

## Sending a request for a person

With the person's access token your app can match lawyers, prepare a request and follow it. Sending a new request
always waits for the person's approval on Rhover:

<!-- example: examples/backend-rest/hire.ts -->
```ts
// A partner app sends an introduction request for a person who signed in to Rhover through it.
// The person approves the request on Rhover itself; your app can never approve for them.
// RHOVER_ACCESS_TOKEN is the person's OAuth access token for your app (see sign-in.ts).
import { HumanActionRequiredError, Rhover } from "@rhover/sdk";

const rhover = Rhover.forPerson({ accessToken: process.env.RHOVER_ACCESS_TOKEN ?? "" });

// 1. Lawyers who can take the matter, in neutral rotation (ids copied from the catalog).
//    The SDK adds a fresh operationId; pass your own to repeat this exact request later.
const match = await rhover.request.own.match({
  matter: { practiceArea: "trademark_registration", jurisdiction: "US-CA" },
  matching: { kind: "rotation" },
});
if (match.outcome !== "matched" || match.selectionToken === null) throw new Error(`No match: ${match.reason}`);

// 2. Preview the request. Show the person all of it, and continue only if they agree.
const preview = await rhover.request.own.preview({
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

// 3. Confirm with the preview's confirmation, byte for byte (its operationId included).
//    A new request from a partner app is held until the person approves it on Rhover.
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
(`repeated: true`) instead of acting twice. The SDK puts a fresh one (`newOperationId()`) in a change that needs one
when you leave it out, and its own retries resend the identical body. Pass your own to repeat an action later, for
example after your process restarted. A confirm is different: send the preview's confirmation input unchanged, with
its `operationId`; the SDK never makes one up for it.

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

Verify every delivery with the raw body before trusting it and reject anything `verify` refuses. `verify` also
remembers the id of each delivery it accepts and refuses the same id again (`replayed`), in a `ReplayStore`. The
default store is this process's memory only; a receiver with more than one process, or that restarts, passes a store
over shared storage, as this one does with SQLite:

<!-- example: examples/backend-rest/webhook-receiver.ts -->
```ts
// Receive Rhover webhooks: verify each delivery before trusting it, and skip repeats of one already handled.
// verify skips repeats within twice its tolerance (10 minutes); keep handling idempotent for later ones.
// The signing scheme is provisional until Rhover approves design note D-285.
import { createServer, type IncomingMessage } from "node:http";
import { DatabaseSync } from "node:sqlite";
import { webhooks } from "@rhover/sdk";

const secret = process.env.RHOVER_WEBHOOK_SECRET ?? ""; // the endpoint's whsec_... signing secret
// Anyone can reach this address, so nothing unsigned may cost much: a delivery holds ids and coarse states only
// and is far smaller than this, and a sender that stalls is dropped.
const MAX_BODY_BYTES = 64 * 1024;
const REQUEST_TIMEOUT_MS = 10_000;

// Accepted delivery ids, in a database every process of the receiver shares and that survives
// restarts (the SDK's default store is this process's memory only). Any SQL database works the
// same way; with Redis, claim is SET key 1 NX EX ttl and release is DEL key.
const db = new DatabaseSync(process.env.RHOVER_WEBHOOK_DB ?? "rhover-webhooks.sqlite");
db.exec("CREATE TABLE IF NOT EXISTS webhook_ids (id TEXT PRIMARY KEY, expires_at INTEGER NOT NULL)");
const replayStore: webhooks.ReplayStore = {
  claim(id, ttlSeconds) {
    const now = Math.floor(Date.now() / 1000);
    db.prepare("DELETE FROM webhook_ids WHERE expires_at <= ?").run(now);
    const added = db.prepare("INSERT OR IGNORE INTO webhook_ids (id, expires_at) VALUES (?, ?)");
    return Number(added.run(id, now + ttlSeconds).changes) === 1;
  },
  release(id) {
    db.prepare("DELETE FROM webhook_ids WHERE id = ?").run(id);
  },
};

/** The raw body, or null when it is larger than a delivery can be (declared so, or found so while reading). */
async function readBody(req: IncomingMessage): Promise<Buffer | null> {
  if (Number(req.headers["content-length"] ?? 0) > MAX_BODY_BYTES) return null;
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of req) {
    size += (chunk as Buffer).length;
    if (size > MAX_BODY_BYTES) return null;
    chunks.push(chunk as Buffer);
  }
  return Buffer.concat(chunks);
}

createServer({ requestTimeout: REQUEST_TIMEOUT_MS, connectionsCheckingInterval: 1000 }, async (req, res) => {
  if (req.method !== "POST" || req.url !== "/webhooks/rhover") {
    res.writeHead(404).end();
    return;
  }
  let body: Buffer | null;
  try {
    body = await readBody(req);
  } catch {
    return; // the sender hung up before finishing: nobody is left to answer
  }
  if (body === null) {
    // Too large to be a delivery: refuse it without reading the rest or verifying anything.
    res.writeHead(413, { Connection: "close" }).end(() => req.destroy());
    return;
  }
  let delivery: webhooks.WebhookDelivery;
  try {
    // The raw body, exactly as received: parsing and re-serializing would break the signature.
    delivery = await webhooks.verify({ payload: body, headers: req.headers, secret, replayStore });
  } catch (error) {
    if (error instanceof webhooks.WebhookVerificationError && error.reason === "replayed") {
      res.writeHead(204).end(); // already accepted: acknowledge it, do nothing again
      return;
    }
    // Not from Rhover, altered, or too old: ignore it.
    res.writeHead(error instanceof webhooks.WebhookVerificationError ? 400 : 500).end();
    return;
  }
  try {
    console.log("event", delivery.id, delivery.payload); // ids and coarse states only: read details from Rhover
    res.writeHead(204).end();
  } catch {
    replayStore.release(delivery.id); // handling failed: accept Rhover's next attempt
    res.writeHead(500).end();
  }
}).listen(Number(process.env.PORT ?? 3000), "127.0.0.1");
```

`verify` refuses deliveries more than five minutes old or in the future (`toleranceSeconds`), and remembers ids for
twice that, so a captured delivery cannot be replayed at any time. Rhover repeats a delivery, with a fresh timestamp,
until your endpoint answers 2xx: answer 2xx to `replayed`, and `release` the id when handling an accepted delivery
fails so the next attempt is accepted. Deduplication covers only repeats within twice the tolerance (10 minutes by
default): if your answer is lost and Rhover repeats the delivery later, `verify` accepts it again, so keep your
handling idempotent. A store of yours may keep ids longer than the `ttlSeconds` it receives. `toleranceSeconds` must be
a number above 0 and at most one hour (`MAX_TOLERANCE_SECONDS`); anything else, such as `NaN` from an unset environment
variable, throws a `ConfigurationError` instead of quietly skipping a check.

Your webhook address is open to anyone, so keep unsigned requests cheap, as the receiver above does: refuse a body
larger than a delivery can be (64 KiB is generous) before reading it, and drop a sender that stalls.
