# Rhover from Python

The Python SDK, [`rhover`](../python), calls Rhover's HTTP API from a server, synchronously or with `asyncio`. Every
example below is a complete program in [`examples/python/`](../examples/python), and CI runs each one against a local
mock of the API built from Rhover's OpenAPI document.

> **Status.** Rhover's production API and sandbox are not open to self-service developers yet, and nothing here is
> published to PyPI. The app routes belong to Rhover Connect's apps and keys, which are built but not live; the SDK
> describes them provisionally until Rhover's published API document does.

## Install

```sh
pip install rhover   # after Rhover publishes it; until then, install python/ from this repository
```

Python 3.11 or later. The only dependency is [httpx](https://www.python-httpx.org).

## Credentials and environments

- `Rhover(secret_key)`: your **app's** own calls with its secret key, `rho_live_sk_...` (production) or
  `rho_test_sk_...` (sandbox). It reads `RHOVER_SECRET_KEY` when you pass nothing. A key never acts for a person.
- `RhoverForPerson(access_token)`: your partner app acting **for one person** who signed in to Rhover through it and
  allowed it, with that person's OAuth access token (or a function returning a current one).
- `AsyncRhover` and `AsyncRhoverForPerson`: the same with `await`.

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

## Sending a request for a person

<!-- example: examples/python/hire.py -->
```python
"""A partner app sends an introduction request for a person who signed in to Rhover through it.

The person approves the request on Rhover itself; your app can never approve
for them. RHOVER_ACCESS_TOKEN is the person's OAuth access token for your app.
"""

import os
import time

from rhover import HumanActionRequiredError, RhoverForPerson, new_operation_id

rhover = RhoverForPerson(os.environ["RHOVER_ACCESS_TOKEN"])

# 1. Lawyers who can take the matter, in neutral rotation (ids copied from the catalog).
match = rhover.request.own.match(
    {
        "operationId": new_operation_id(),
        "matter": {"practiceArea": "trademark_registration", "jurisdiction": "US-CA"},
        "matching": {"kind": "rotation"},
    }
)
if match["outcome"] != "matched" or match["selectionToken"] is None:
    raise SystemExit(f"No match: {match['reason']}")

# 2. Preview the request. Show the person all of it, and continue only if they agree.
preview = rhover.request.own.preview(
    {
        "operationId": new_operation_id(),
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

# 3. Confirm. A new request from a partner app is held until the person approves it on Rhover.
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

Each change carries an `operationId` (`new_operation_id()`): Rhover answers a repeat of the identical input with the
first result instead of acting twice, which is what makes the SDK's retries safe.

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

<!-- example: examples/python/webhook_receiver.py -->
```python
"""Receive Rhover webhooks: verify each delivery before trusting it, and handle each id once.

The signing scheme is provisional until Rhover approves design note D-285.
"""

import os
from http.server import BaseHTTPRequestHandler, HTTPServer

from rhover import webhooks

SECRET = os.environ["RHOVER_WEBHOOK_SECRET"]  # the endpoint's whsec_... signing secret
handled: set[str] = set()  # use your database in production


class Receiver(BaseHTTPRequestHandler):
    def do_POST(self) -> None:
        if self.path != "/webhooks/rhover":
            self.send_response(404)
            self.end_headers()
            return
        # The raw body, exactly as received: parsing and re-serializing would break the signature.
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        try:
            delivery = webhooks.verify(body, dict(self.headers.items()), SECRET)
        except webhooks.WebhookVerificationError:
            self.send_response(400)  # not from Rhover, altered, or too old: ignore it
            self.end_headers()
            return
        if delivery.id not in handled:
            handled.add(delivery.id)
            print("event", delivery.id, delivery.payload, flush=True)  # ids and coarse states only
        self.send_response(204)
        self.end_headers()


HTTPServer(("127.0.0.1", int(os.environ.get("PORT", "3000"))), Receiver).serve_forever()
```
