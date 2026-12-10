# Rhover's API documents for the SDKs

The SDKs in this repository are generated from the files here. Nothing in `packages/sdk-js/src/generated/` or
`python/src/rhover/_generated/` is edited by hand.

| File | What it is |
|---|---|
| [`partner.json`](partner.json) | A pinned copy of Rhover's partner OpenAPI document (OpenAPI 3.1), the one Rhover publishes at `https://mcp.rhover.ai/v1/partner/openapi.json`. |
| [`partner.source.json`](partner.source.json) | Where that copy came from: the source commit or URL, its SHA-256 and when it was vendored. |
| [`overlays/`](overlays) | **Provisional** descriptions of routes Rhover has built but its published document does not describe yet. |
| [`sdk-surface.json`](sdk-surface.json) | Generated: the SDKs' public surface, which the compatibility check compares between versions. |

## The provisional overlay

[`overlays/app-routes.json`](overlays/app-routes.json) describes the app routes of Rhover Connect's apps and keys
(`POST /v1/app/operations/{name}` with an app's secret key: `profession.list`, `specialty.list`, `jurisdiction.list`,
`introduction.fee.list` and `app.get`) and the handoff route of its embeds and handoffs (`handoff.create`, D-284). They are built in Rhover's API but not released, and the published partner
document does not describe them yet. The overlay is merged into the vendored document for generation, and every
operation it adds is marked provisional in the generated code. As soon as the vendored document describes one of its
paths, that path is dropped: `rc-sdk sync` removes it from the overlay, and `rc-sdk generate --check` fails while a
duplicate remains. Nothing else changes in the SDKs when that happens, unless Rhover's description differs, which the
compatibility check then reports.

## Updating

A maintainer updates the copy in one of two ways. Both check that the new document parses, that the generator
understands every construct in it, then rewrite `partner.json` and `partner.source.json`, retire overlay paths and
regenerate both SDKs:

```sh
uv run rc-sdk sync --url https://mcp.rhover.ai/v1/partner/openapi.json         # Rhover's published document
uv run rc-sdk sync --file /path/to/partner.json --commit <40-hex source commit>  # from Rhover's API repository
uv run rc-sdk compat --base origin/main --report-only                           # what changed for SDK users
```

`--url` takes the document's final `https` address: the fetch refuses redirects.

The `OpenAPI sync` workflow does the first nightly once the repository variable `RHOVER_OPENAPI_SYNC` is `true` (and on
manual dispatch): when the published document differs, it regenerates, runs the SDK tests and the compatibility check,
and opens a pull request. It tests the regenerated SDKs against the mock built from the new document only. The
generators refuse a document whose schema names or contract version are not plain names, and the job that opens the
pull request runs none of the regenerated code: it applies only the files a sync writes
(`.github/scripts/apply-openapi-sync.sh`). The plan's
sync from a rhover-go release tag, with SDK contract tests against Rhover's sandbox, is not built: no public sandbox
exists yet and its release snapshots are not published, so neither could be honest today. The workflow carries a
disabled sandbox contract-test step to switch on once both exist. CI fails on any pull request whose generated code is
stale (`rc-sdk generate --check`), and on
breaking changes to the SDK surface without the version bump they need (`rc-sdk compat`, see
[CONTRIBUTING.md](../CONTRIBUTING.md#sdks)).
