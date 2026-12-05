# rhover

The official Python client for [Rhover Connect](https://github.com/rhoverai/rhover-connect): Rhover's API for apps and
partner apps, typed from Rhover's OpenAPI document. Server-side only, synchronous and `asyncio`, Python 3.11+, one
dependency (httpx).

> **Not published yet.** The package name is proposed and not reserved; Rhover publishes it when its production service
> goes live (until then the package carries the `Private :: Do Not Upload` classifier, which PyPI refuses). The webhook
> verification scheme is **provisional** until Rhover approves design note D-285.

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

- `Rhover()` / `AsyncRhover()`: your app's own calls with its secret key (`rho_live_sk_` production, `rho_test_sk_`
  sandbox with `base_url`). A key never acts for a person.
- `RhoverOAuth` / `AsyncRhoverOAuth`: sign a person in through your partner app (discovery, PKCE, code exchange,
  refresh).
- `Rhover.for_person(token, refresh=...)` / `AsyncRhover.for_person(...)`: a partner app acting for one person who
  allowed it on Rhover; an expired token is renewed through your `refresh` and the call repeated once.
- Typed errors per failure code, safe automatic retries, `paginate`, `follow(next)`, an `operationId` filled in where
  a change needs a fresh one (`new_operation_id()` to choose your own), `TypedDict` types in `rhover.types`.
- `rhover.webhooks.verify` / `rhover.webhooks.averify` (asyncio): check a delivery's signature and age, and refuse an
  id repeated within twice the tolerance through a pluggable `ReplayStore` / `AsyncReplayStore` (provisional scheme);
  keep handling idempotent for later repeats.

The guide, with every example CI runs: [docs/python.md](https://github.com/rhoverai/rhover-connect/blob/main/docs/python.md).

`rhover/_generated/` is generated from the repository's `openapi/` by `uv run rc-sdk generate`; do not edit it.

Licensed under the Apache License 2.0.
