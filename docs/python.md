# Rhover from Python

The Python SDK, [`rhover`](../python), calls Rhover's HTTP API from a server, synchronously or with `asyncio`. Every
example below is a complete program in [`examples/python/`](../examples/python), and CI runs each one against a local
mock of the API built from Rhover's OpenAPI document.

> **Status.** Rhover's production API and sandbox are not open to self-service developers yet, and nothing here is
> published to PyPI. The app routes belong to Rhover Connect's apps and keys, which are built but not live; the SDK
> describes them provisionally until Rhover's published API document does. The same holds for `handoff.create`, which
> starts a person's request on Rhover from your own link (phase 3, embeds and handoffs); web pages use the
> [embeddable components](embed.md).

## Install

Rhover has published nothing to PyPI yet. Until this page says otherwise, install the SDK only from this repository,
at its release tag:

```sh
pip install "rhover @ git+https://github.com/rhoverai/rhover-connect@sdk-v0.1.1#subdirectory=python"
```

Python 3.11 or later. The only dependency is [httpx](https://www.python-httpx.org).

## Credentials and environments

- `Rhover(secret_key)`: your **app's** own calls with its secret key, `rho_live_sk_...` (production) or
  `rho_test_sk_...` (sandbox). It reads `RHOVER_SECRET_KEY` when you pass nothing. A key never acts for a person.
- `Rhover.for_person(access_token, refresh=...)` (a `RhoverForPerson`): your partner app acting **for one person** who
  signed in to Rhover through it and allowed it, with that person's OAuth access token (or a function returning the
  current one) and your function that renews it.
- `RhoverOAuth`: signs the person in (discovery, PKCE, code exchange, refresh).
- `AsyncRhover`, `AsyncRhover.for_person` and `AsyncRhoverOAuth`: the same with `await`.

The key decides the environment: `rho_live_` calls production (`https://mcp.rhover.ai`), `rho_test_` the sandbox, whose
API origin the developer console shows (`base_url=...` or `RHOVER_BASE_URL`). Both credentials are for servers; the SDK
refuses to run in a browser (Pyodide).

## Your app and its catalog

<!-- example: examples/python/catalog.py -->
```python
"""Read your app's own record and the catalog it may use, with the app's secret key.

Run from your server:
RHOVER_SECRET_KEY=rho_test_sk_... RHOVER_BASE_URL=<sandbox API origin> python catalog.py
"""

from rhover import Rhover

with Rhover() as rhover:  # reads RHOVER_SECRET_KEY (and RHOVER_BASE_URL for the sandbox)
    app = rhover.app.get()
    print(f"{app['name']}: {app['status']} ({app['mode']}), up to {app['requestsPerMinute']} requests a minute")

    for profession in rhover.profession.list()["items"]:
        areas = rhover.specialty.list({"profession": profession["id"]})["items"]
        places = rhover.jurisdiction.list({"profession": profession["id"]})["items"]
        print(f"{profession['label']}: {len(areas)} practice areas in {len(places)} jurisdictions")
        for area in areas:
            print(f"  {area['id']}  {area['label']}")

    for fee in rhover.introduction.fee.list()["items"]:
        amount = f"{fee['amount'] / 100:.2f} {fee['currency']}" if fee["currency"] else "no fee"
        print(f"  introduction fee, {fee['label']}: {amount} ({fee['state']})")
```

Operations are methods named after the operation (`introduction.fee.list` is `rhover.introduction.fee.list`). Inputs
and outputs are `TypedDict`s generated from Rhover's OpenAPI document (`rhover.types`), so a type checker catches a
misspelt field; at run time they are plain dicts. `rhover.call("app.get", {})` calls any operation by name.

## A link from your emails or app

To send a person to Rhover from a link in your own emails or app, point the link at an endpoint of yours that calls
`handoff.create` at the moment of the click and redirects to the address it returns. On Rhover the person signs in,
writes the matter and approves the request themselves; your app never acts for them, and the handoff holds no personal
data. Never put a handoff address itself into an email or message: it must be opened within 30 minutes, works once,
and opens for one browser session only. Web pages use the [embeddable components](embed.md) instead.

<!-- example: examples/python/handoff_redirect.py -->
```python
"""Start a person's request on Rhover from your own emails or app.

Your link points at this endpoint, which creates a handoff at the moment the person clicks and sends them on to
Rhover. Never email a handoff address itself: it must be opened within 30 minutes and works once.

Run from your server:
RHOVER_SECRET_KEY=rho_test_sk_... RHOVER_BASE_URL=<sandbox API origin> python handoff_redirect.py
"""

import os
from http.server import BaseHTTPRequestHandler, HTTPServer

from rhover import Rhover, RhoverError

rhover = Rhover()  # reads RHOVER_SECRET_KEY (and RHOVER_BASE_URL for the sandbox)


class StartOnRhover(BaseHTTPRequestHandler):
    def do_GET(self) -> None:  # noqa: N802 (the standard library's name)
        if self.path != "/start-on-rhover":
            self.send_response(404)
            self.end_headers()
            return
        try:
            # Optional ids from the catalog preselect the request; the person can change them on Rhover.
            handoff = rhover.handoff.create({"practiceArea": "trademark_registration"})
        except RhoverError as error:
            print(error, flush=True)
            self.send_response(503)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"Rhover is not available right now. Please try again.")
            return
        self.send_response(303)
        self.send_header("Location", handoff["url"])
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "no-referrer")
        self.end_headers()


HTTPServer(("127.0.0.1", int(os.environ.get("PORT", "8080"))), StartOnRhover).serve_forever()
```

## Signing a person in

`RhoverOAuth.discover(client_id)` reads the authorization server from Rhover's protected-resource metadata
(`/.well-known/oauth-protected-resource/mcp`) and that server's own metadata, and refuses metadata that names another
resource or issuer, a plain `http` endpoint or no PKCE. `authorization_url` (PKCE S256, a random `state` and the
`resource`), `exchange_code` and `refresh` do the OAuth steps; a confidential client passes `client_secret`, on your
server only. The SDK stores no tokens. When Rhover refuses the access token as expired or revoked
(`AuthenticationRequiredError`), the client calls your `refresh` once, shared by concurrent calls, and repeats the
identical call with the new token.

<!-- example: examples/python/sign_in.py -->
```python
"""A partner app signs a person in to Rhover (OAuth with PKCE), then acts for them.

RHOVER_CLIENT_ID is your partner app's OAuth client id; a confidential client
also passes client_secret (server-side only). Open
http://127.0.0.1:3000/connect to start.
"""

import os
import secrets
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs, urlsplit

from rhover import AuthorizationRequest, Rhover, RhoverOAuth, TokenSet

PORT = int(os.environ.get("PORT", "3000"))
REDIRECT_URI = f"http://127.0.0.1:{PORT}/callback"  # registered for your OAuth client
oauth = RhoverOAuth.discover(os.environ["RHOVER_CLIENT_ID"])

pending: dict[str, AuthorizationRequest] = {}  # by session id: use your session store
tokens: dict[str, TokenSet] = {}  # by person: use your database, encrypted


class App(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        url = urlsplit(self.path)
        cookie = SimpleCookie(self.headers.get("Cookie", "")).get("session")
        session = cookie.value if cookie else secrets.token_urlsafe(16)
        if url.path == "/connect":
            # 1. Send the person to Rhover's sign-in, remembering the state and PKCE verifier.
            request = oauth.authorization_url(redirect_uri=REDIRECT_URI)
            pending[session] = request
            self.send_response(302)
            self.send_header("Location", request.url)
            self.send_header("Set-Cookie", f"session={session}; HttpOnly; SameSite=Lax")
            self.end_headers()
            return
        if url.path == "/callback":
            # 2. Back from Rhover: check the state, then trade the code for the person's tokens.
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            started = pending.pop(session, None)
            if started is None or query.get("state") != started.state:
                self.send_error(400, "This sign-in did not start here.")
                return
            tokens[session] = oauth.exchange_code(
                code=query.get("code", ""), code_verifier=started.code_verifier, redirect_uri=REDIRECT_URI
            )

            # 3. Act for the person. When the access token expires, refresh renews it and stores the new tokens.
            def refresh() -> str:
                renewed = oauth.refresh(tokens[session].refresh_token or "")
                tokens[session] = renewed
                return renewed.access_token

            person = Rhover.for_person(lambda: tokens[session].access_token, refresh=refresh)
            authority = person.assistant.authority.get()
            print(f"Connected: {authority['state']}", flush=True)
            self.send_response(200)
            self.end_headers()
            self.wfile.write(f"Connected to Rhover ({authority['state']}).".encode())
            return
        self.send_error(404)


HTTPServer(("127.0.0.1", PORT), App).serve_forever()
```

## Sending a request for a person

<!-- example: examples/python/hire.py -->
```python
"""A partner app sends an introduction request for a person who signed in to Rhover through it.

The person approves the request on Rhover itself; your app can never approve
for them. RHOVER_ACCESS_TOKEN is the person's OAuth access token for your app
(see sign_in.py).
"""

import os
import time

from rhover import HumanActionRequiredError, Rhover

rhover = Rhover.for_person(os.environ["RHOVER_ACCESS_TOKEN"])

# 1. Lawyers who can take the matter, in neutral rotation (ids copied from the catalog).
#    The SDK adds a fresh operationId; pass your own to repeat this exact request later.
match = rhover.request.own.match(
    {
        "matter": {"practiceArea": "trademark_registration", "jurisdiction": "US-CA"},
        "matching": {"kind": "rotation"},
    }
)
if match["outcome"] != "matched" or match["selectionToken"] is None:
    raise SystemExit(f"No match: {match['reason']}")

# 2. Preview the request. Show the person all of it, and continue only if they agree.
preview = rhover.request.own.preview(
    {
        "action": "create",
        "selectionToken": match["selectionToken"],
        "recipientProfileIds": [lawyer["profileId"] for lawyer in match["candidates"]],
        "request": {
            "client": {"kind": "requester"},
            "otherParties": {"state": "none"},
            "story": "I run a small bakery and want to register its name as a trademark.",
        },
    }
)
print(preview["preview"]["summary"])

# 3. Confirm with the preview's confirmation, byte for byte (its operationId included).
#    A new request from a partner app is held until the person approves it on Rhover.
confirmation = preview["confirmation"]["input"]
try:
    rhover.request.own.confirm(confirmation)
except HumanActionRequiredError as held:
    assert held.next is not None
    print(f"Ask the person to approve on Rhover: {held.next['url']}")
    # 4. Read the approval until the person answers (here every few seconds).
    while (state := rhover.follow(held.next)["state"]) == "awaiting_approval":
        time.sleep(3)
    if state != "approved":
        raise SystemExit(f"Not sent: {state}") from None

# 5. Repeat the identical confirm once: now it sends. Repeating it again never sends twice.
sent = rhover.request.own.confirm(confirmation)
print(f"Request {sent['requestId']}: {sent['outcome']}")
```

Each change carries an `operationId`: Rhover answers a repeat of the identical input with the first result instead of
acting twice, which is what makes the SDK's retries safe. The SDK adds a fresh one (`new_operation_id()`) when you
leave it out, and its retries resend the identical body; pass your own to repeat an action later. A confirm sends the
preview's confirmation input unchanged, with its `operationId`; the SDK never makes one up for it.

## Following requests, with asyncio

<!-- example: examples/python/requests_async.py -->
```python
"""Follow the requests your app created for a person, with asyncio: every page, newest first."""

import asyncio
import os
from collections import Counter

from rhover import AsyncRhoverForPerson


async def current_token() -> str:
    # Called for every request, so it can return a refreshed token.
    return os.environ["RHOVER_ACCESS_TOKEN"]


async def main() -> None:
    async with AsyncRhoverForPerson(current_token) as rhover:
        states: Counter[str] = Counter()
        async for request in rhover.paginate("request.own.list", {"limit": 10}):
            states[request["state"]] += 1
            lawyer = f" with {request['lawyerName']}" if request["lawyerName"] else ""
            print(
                f"{request['createdAt']}  {request['practiceArea']} in {request['jurisdiction']}: "
                f"{request['state']}{lawyer}"
            )
        print(dict(states))


asyncio.run(main())
```

## Errors and retries

Rhover's failures raise an `APIError` subclass chosen by the failure `code` (`InvalidInputError`, `DeniedError`,
`RateLimitedError`, `HumanActionRequiredError`...), with `reason`, `message` (written for the person), `field`, `next`
and `retry_after_seconds`. Setup mistakes raise `ConfigurationError` before anything is sent; a failed connection raises
`RhoverConnectionError` (`RhoverTimeoutError` after `timeout`). The SDK repeats a call on its own (`max_retries`,
default 2) only when that cannot act twice: after `rate_limited` for any operation, and after a lost answer,
`uncertain`, a gateway error or `unavailable` with `Retry-After` only for reads and for changes carrying an
`operationId`.

## Webhooks (provisional)

> **Provisional.** Rhover's webhook signing scheme is being specified in design note D-285 and is not approved yet.
> `rhover.webhooks.verify` is the interface the SDK will keep; the scheme behind it (Standard Webhooks) may change
> before Rhover sends its first webhook.

`verify` checks the signature and refuses deliveries more than five minutes old or in the future (`tolerance`). It
also remembers the id of each delivery it accepts, for twice the tolerance, and refuses the same id again
(`replayed`), in a `ReplayStore`, so a captured delivery cannot be replayed at any time. The default store is this
process's memory only; a receiver with more than one process, or that restarts, passes a store over shared storage, as
this one does with SQLite. Rhover repeats a delivery, with a fresh timestamp, until your endpoint answers 2xx: answer
2xx to `replayed`, and `release` the id when handling an accepted delivery fails so the next attempt is accepted.
Deduplication covers only repeats within twice the tolerance (10 minutes by default): if your answer is lost and Rhover
repeats the delivery later, `verify` accepts it again, so keep your handling idempotent. A store of yours may keep ids
longer than the `ttl` it receives. `tolerance` must be a number above 0 and at most one hour (`MAX_TOLERANCE`); anything
else, such as `nan`, raises `ConfigurationError` instead of quietly skipping a check.

Your webhook address is open to anyone, so keep unsigned requests cheap, as the receivers below do: refuse a body
larger than a delivery can be (64 KiB is generous) before reading it, and drop a sender that stalls.

<!-- example: examples/python/webhook_receiver.py -->
```python
"""Receive Rhover webhooks: verify each delivery before trusting it, and skip repeats of one already handled.

verify skips repeats within twice its tolerance (10 minutes); keep handling idempotent for later ones.
The signing scheme is provisional until Rhover approves design note D-285.
"""

import os
import sqlite3
import time
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from rhover import webhooks

SECRET = os.environ["RHOVER_WEBHOOK_SECRET"]  # the endpoint's whsec_... signing secret
# Anyone can reach this address, so nothing unsigned may cost much: a delivery holds ids and coarse states only
# and is far smaller than this, and a sender that stalls is dropped.
MAX_BODY_BYTES = 64 * 1024
REQUEST_SECONDS = 10


class SqliteReplayStore:
    """Accepted delivery ids, in a database every process shares and that survives restarts.

    The SDK's default store is this process's memory only. Any SQL database works
    the same way; with Redis, claim is SET key 1 NX EX ttl and release is DEL key.
    """

    def __init__(self, path: str) -> None:
        self.path = path
        with closing(self.connect()) as db:
            db.execute("CREATE TABLE IF NOT EXISTS webhook_ids (id TEXT PRIMARY KEY, expires_at INTEGER NOT NULL)")

    def connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, isolation_level=None)  # one per call: requests run on their own threads

    def claim(self, id: str, ttl: int) -> bool:
        now = int(time.time())
        with closing(self.connect()) as db:
            db.execute("DELETE FROM webhook_ids WHERE expires_at <= ?", (now,))
            added = db.execute("INSERT OR IGNORE INTO webhook_ids (id, expires_at) VALUES (?, ?)", (id, now + ttl))
            return added.rowcount == 1

    def release(self, id: str) -> None:
        with closing(self.connect()) as db:
            db.execute("DELETE FROM webhook_ids WHERE id = ?", (id,))


replay_store = SqliteReplayStore(os.environ.get("RHOVER_WEBHOOK_DB", "rhover-webhooks.sqlite"))


class Receiver(BaseHTTPRequestHandler):
    timeout = REQUEST_SECONDS  # a sender that stalls is dropped; other requests are not kept waiting meanwhile

    def answer(self, status: int) -> None:
        self.send_response(status)
        self.end_headers()

    def do_POST(self) -> None:
        if self.path != "/webhooks/rhover":
            self.answer(404)
            return
        length = self.headers.get("Content-Length")
        if length is None or not (length.isascii() and length.isdigit()):
            self.answer(411 if length is None else 400)
            return
        if int(length) > MAX_BODY_BYTES:
            self.answer(413)  # too large to be a delivery: refused without reading or verifying anything
            return
        # The raw body, exactly as received: parsing and re-serializing would break the signature.
        body = self.rfile.read(int(length))
        try:
            delivery = webhooks.verify(body, dict(self.headers.items()), SECRET, replay_store=replay_store)
        except webhooks.WebhookVerificationError as refused:
            # Already accepted: acknowledge it, do nothing again. Otherwise not from Rhover, altered, or too old.
            self.answer(204 if refused.reason == "replayed" else 400)
            return
        try:
            print("event", delivery.id, delivery.payload, flush=True)  # ids and coarse states only
        except Exception:
            replay_store.release(delivery.id)  # handling failed: accept Rhover's next attempt
            self.answer(500)
            return
        self.answer(204)


ThreadingHTTPServer(("127.0.0.1", int(os.environ.get("PORT", "3000"))), Receiver).serve_forever()
```

An asyncio receiver (FastAPI, Starlette, or plain `asyncio` as here) awaits `webhooks.averify`: the same checks, with
an `AsyncReplayStore` whose `claim` and `release` are coroutines, so the store never blocks the event loop. Its default,
`default_async_replay_store`, is also this process's memory only.

<!-- example: examples/python/webhook_receiver_async.py -->
```python
"""Receive Rhover webhooks with asyncio: verify each delivery, and skip repeats of one already handled.

averify skips repeats within twice its tolerance (10 minutes); keep handling idempotent for later ones.
The signing scheme is provisional until Rhover approves design note D-285.
"""

import asyncio
import os
import sqlite3
import time
from contextlib import closing
from http import HTTPStatus

from rhover import webhooks

SECRET = os.environ["RHOVER_WEBHOOK_SECRET"]  # the endpoint's whsec_... signing secret
# Anyone can reach this address, so nothing unsigned may cost much: a delivery holds ids and coarse states only
# and is far smaller than this, and a sender that stalls is dropped.
MAX_BODY_BYTES = 64 * 1024
MAX_HEADERS = 100
REQUEST_SECONDS = 10


class SqliteReplayStore:
    """Accepted delivery ids, in a database every process shares and that survives restarts.

    Each call runs in a worker thread, so the event loop never waits on the database. With an
    async client, await it directly: in redis.asyncio, claim is SET key 1 NX EX ttl and release is DEL key.
    """

    def __init__(self, path: str) -> None:
        self.path = path
        with closing(self.connect()) as db:
            db.execute("CREATE TABLE IF NOT EXISTS webhook_ids (id TEXT PRIMARY KEY, expires_at INTEGER NOT NULL)")

    def connect(self) -> sqlite3.Connection:
        return sqlite3.connect(self.path, isolation_level=None)

    async def claim(self, id: str, ttl: int) -> bool:
        def insert() -> bool:
            now = int(time.time())
            with closing(self.connect()) as db:
                db.execute("DELETE FROM webhook_ids WHERE expires_at <= ?", (now,))
                added = db.execute("INSERT OR IGNORE INTO webhook_ids (id, expires_at) VALUES (?, ?)", (id, now + ttl))
                return added.rowcount == 1

        return await asyncio.to_thread(insert)

    async def release(self, id: str) -> None:
        def delete() -> None:
            with closing(self.connect()) as db:
                db.execute("DELETE FROM webhook_ids WHERE id = ?", (id,))

        await asyncio.to_thread(delete)


replay_store: webhooks.AsyncReplayStore = SqliteReplayStore(
    os.environ.get("RHOVER_WEBHOOK_DB", "rhover-webhooks.sqlite")
)


async def receive(path: str, headers: dict[str, str], body: bytes) -> int:
    """The webhook route: in an ASGI app (FastAPI, Starlette), your request handler."""
    if path != "/webhooks/rhover":
        return 404
    try:
        # The raw body, exactly as received: parsing and re-serializing would break the signature.
        delivery = await webhooks.averify(body, headers, SECRET, replay_store=replay_store)
    except webhooks.WebhookVerificationError as refused:
        # Already accepted: acknowledge it, do nothing again. Otherwise not from Rhover, altered, or too old.
        return 204 if refused.reason == "replayed" else 400
    try:
        print("event", delivery.id, delivery.payload, flush=True)  # ids and coarse states only
    except Exception:
        await replay_store.release(delivery.id)  # handling failed: accept Rhover's next attempt
        return 500
    return 204


async def read_request(reader: asyncio.StreamReader) -> tuple[str, dict[str, str], bytes] | int | None:
    """Read one request: its path, headers and body, or the status that refuses it (None: the sender sent nothing)."""
    request = (await reader.readline()).decode("latin-1").split()
    if not request:
        return None
    headers: dict[str, str] = {}
    while (line := await reader.readline()).strip():
        if len(headers) >= MAX_HEADERS:
            return 431
        name, _, value = line.decode("latin-1").partition(":")
        headers[name.strip().lower()] = value.strip()
    length = headers.get("content-length")
    if len(request) != 3 or (length is not None and not (length.isascii() and length.isdigit())):
        return 400
    if length is None:
        return 411 if request[0] == "POST" else 404
    if int(length) > MAX_BODY_BYTES:
        return 413  # too large to be a delivery: refused without reading or verifying anything
    return request[1], headers, await reader.readexactly(int(length))


async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
    """A minimal HTTP/1.1 server, one request per connection, so the example needs nothing but the SDK."""
    with closing(writer):
        try:
            request = await asyncio.wait_for(read_request(reader), REQUEST_SECONDS)
        except TimeoutError:
            request = 408  # a sender that stalls is dropped
        except (asyncio.IncompleteReadError, ValueError):  # the sender hung up, or sent an overlong line
            request = 400
        if request is None:
            return
        status = request if isinstance(request, int) else await receive(*request)
        writer.write(
            f"HTTP/1.1 {status} {HTTPStatus(status).phrase}\r\nContent-Length: 0\r\nConnection: close\r\n\r\n".encode()
        )
        await writer.drain()


async def main() -> None:
    server = await asyncio.start_server(serve, "127.0.0.1", int(os.environ.get("PORT", "3000")))
    async with server:
        await server.serve_forever()


asyncio.run(main())
```
