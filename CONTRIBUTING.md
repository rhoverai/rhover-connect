# Contributing to Rhover Connect

Thank you for helping. This guide covers the repository layout, local development, validation, evaluations and releases.

## Ground rules

- **This repository is public.** Never commit credentials, tokens, private hostnames, personal data or anything copied from Rhover's private code. `rc-validate` scans for credential shapes and non-public Rhover hostnames, but it is a backstop, not a guarantee.
- **The Agent Plugins standard comes first.** `plugin/` must stay a conformant [Agent Plugins 1.0.0](https://agent-plugins.org/specification) package. Add a client-specific extension only when the standard has no mechanism for what a client needs, and keep it in the namespace directory the specification requires. Claude Code support lives outside the package, in `.claude-plugin/marketplace.json`, because Claude Code reads its own plugin format.
- **Consent is not negotiable.** No change may let an assistant send, stop or change anything for a person without that person's explicit yes to the exact preview. The evaluation gate for consent compliance is 100 percent.
- **No promotion.** Skills must not suggest Rhover where the person did not ask for a lawyer for a matter Rhover covers.
- **One connection, by the person's own account.** Every package for an assistant names Rhover's one public address, `https://mcp.rhover.ai/mcp/directory` (`rc-validate` refuses any other Rhover address there; `/mcp` without `/directory` is for partner apps and the SDKs). The one exception is Claude: its own entries, the Claude Code marketplace entry and any link to Claude's Add custom connector dialog, name `https://mcp.rhover.ai/mcp/claude`, the entry to the same directory that asks for sign-in on the first request, because Claude reads a connector's sign-in method from how the server answers (see [docs/claude-and-claude-code.md](docs/claude-and-claude-code.md)). `rc-validate` holds the Claude Code entry to that address and keeps it out of `plugin/mcp.json`. Never add a second tool list or a Claude-only copy of a skill for it. What a person may do follows their own Rhover account and what they allow on Rhover's page: a skill never asks for, states or chooses a role, never promises a separate approval link, and never offers accepting a request for a lawyer, anything about fees or payment, or Rhover staff work.

## Layout

```text
plugin/                  the Agent Plugin (the package clients load)
  plugin.json            Agent Plugins manifest, with OpenAI listing data under extensions["com.openai"]
  mcp.json               Rhover's remote MCP server (canonical: no client-specific fields)
  skills/<name>/SKILL.md the skills (Agent Skills format)
  com.openai/            OpenAI listing icons (the namespace directory Agent Plugins section 8 requires)
.claude-plugin/          Claude Code marketplace entry for plugin/, with Claude's sign-in-first address
.agents/plugins/         repository marketplace for plugin/, read by ChatGPT desktop and Codex
submission/openai.toml   OpenAI plugin directory package settings (sign-in scopes, review cases)
openapi/                 Rhover's partner OpenAPI document (pinned), its source, the provisional overlay
packages/sdk-js/         @rhover/sdk, the JavaScript and TypeScript SDK (src/generated/ is generated)
packages/embed/          @rhover/embed, the web components and their hosted script (releases/ is written by rc-release)
packages/react/          @rhover/react, React wrappers of the web components
python/                  rhover, the Python SDK (src/rhover/_generated/ is generated)
docs/                    SDK and web page guides; their code blocks are the files in examples/
examples/                runnable examples, listed in examples/examples.toml; example pages in examples/embed/
testdata/                fixed vectors shared by both SDKs' tests
schemas/agent-plugins/   vendored canonical Agent Plugins JSON Schemas
tools/                   rc-validate, rc-sdk (generation, mock with the embed routes, sync, compatibility) and rc-release
evals/                   scenarios, simulator, runner, grader (see evals/README.md)
.github/workflows/       CI, evaluations, OpenAPI sync and release tagging
```

## Set up

You need [uv](https://docs.astral.sh/uv/), git and, for the JavaScript SDK, Node.js 22.18 or later. uv installs the
pinned Python version and the locked dependencies, npm the JavaScript tooling:

```sh
uv sync
npm ci
```

## Validate

```sh
uv run ruff check . && uv run ruff format --check .
uv run rc-validate                       # plugin, Claude Code entry, public hygiene
uv run rc-validate --check-upstream      # also compare vendored schemas with agent-plugins.org
uv run rhover-evals check                # scenario files
uv run pytest                            # unit tests (no model calls)
```

and the Agent Skills reference validator, pinned in [`ci.yml`](.github/workflows/ci.yml):

```sh
for skill in plugin/skills/*/; do
  uvx --from "git+https://github.com/agentskills/agentskills@f130f348f502d9804278a617f86929846896d2e9#subdirectory=skills-ref" \
    skills-ref validate "$skill"
done
```

`rc-validate` checks `plugin.json` and `mcp.json` against the canonical JSON Schemas and the rules the specification states in prose: HTTPS for non-loopback servers, no user information or fragments in URLs, no credentials in headers or environment values, matching schema versions, plugin-relative paths, path containment, skill discovery from immediate children of `skills/`, the Agent Skills frontmatter and size guidance, and a clean plugin root. It also keeps the Claude Code marketplace entry and the `.agents/plugins` marketplace equivalent to the portable package (the Claude Code entry differs only in Claude's transport name and Claude's address), and holds the OpenAI listing data in `plugin.json` to the plugin directory's final submission limits (see [docs/chatgpt-and-codex.md](docs/chatgpt-and-codex.md)).

## SDKs

Both SDKs are generated from [`openapi/`](openapi) by one generator, so they name and shape every operation the same
way; only the clients, errors, retries and webhook verification are written by hand. Never edit the generated
directories: change the documents (see [`openapi/README.md`](openapi/README.md)) and regenerate.

```sh
uv run rc-sdk generate            # rewrite the generated code and openapi/sdk-surface.json
npm run build && npm run check   # build @rhover/sdk; tsc and Biome, examples included
npm test                         # JavaScript SDK tests (they start the mock with uv)
uv run mypy && uv run pytest python/tests
uv run rc-sdk examples           # check every doc embed and run every example against the mock
uv run rc-sdk compat             # SDK surface changes since the last SDK release
uv run rc-sdk mock               # the mock on a local port, to try the SDKs or curl by hand
```

The mock (`tools/src/rhover_connect_tools/mock.py`) serves every route of the documents, checks credentials the way
Rhover does (app keys and their environment, no browser `Origin`), validates each request against its input schema and
each of its own answers against the output schema, and holds a partner app's new request for the person's approval.
Tests steer it through `/__mock/faults` to check retries. Its data is fictional.

Documentation shows code only as an embed of a file in `examples/`: put `<!-- example: examples/... -->` right above a
fenced block equal to the file, and list the file in `examples/examples.toml` with the text its output must contain.

Rules that keep the SDKs honest:

- No secret or real key in the repository; tests make keys up at run time (`rc-validate` flags `rho_` key shapes).
- A secret key and a person's token are server-side credentials: the SDKs refuse to run with them in a browser.
- Retries never risk acting twice: only `rate_limited`, a refused token after one refresh, or reads and changes with
  an `operationId`. The SDKs fill in an `operationId` only where the document's input requires one and no answer hands
  one over to copy (a preview's confirmation); they never store tokens.
- The webhook scheme stays isolated in `webhooks/scheme.ts` and `rhover/webhooks/_scheme.py`, marked provisional,
  until Rhover approves D-285; its fixed vectors are in `testdata/webhooks/`.

## Embeddable components

`packages/embed` holds the custom elements and the hosted script built from them; `packages/react` wraps them. The
browser tests need [uv](https://docs.astral.sh/uv/) (they start the mock) and Google Chrome, which they launch with its
sandbox on:

```sh
npm run build                                    # every package, the hosted script included
npm test --workspace @rhover/embed --workspace @rhover/react
npm run test:browser --workspace @rhover/embed   # the example pages in Chrome: flows, axe, keyboard, CSP, quickstart
uv run rc-release --target embed check           # the script equals its release file, every shown tag its hash
npm run demo --workspace @rhover/embed           # the example pages in your own browser
```

Rules that keep the components honest:

- A widget only starts a request on Rhover: it never lists, ranks or shows a lawyer, and sends only the publishable key
  (or a Website link's public reference), its version and catalog ids. It refuses a secret key.
- No cookies, storage, tracking, third-party requests, `innerHTML`, inline styles or `eval`: the script must keep
  working under the strictest Content Security Policy with Trusted Types, and a full click flow must touch no storage,
  cookie, beacon, `XMLHttpRequest`, `WebSocket` or `EventSource` (`csp.spec.ts`, in Chrome).
- Rhover's start page gets no referrer, whatever the host page's referrer policy is (`flows.spec.ts`).
- The hosted script stays under its size budget (`BUDGET_GZIP_BYTES` in `packages/embed/scripts/bundle.mjs`).
- Example pages and documentation show the script's tag with the current version and its integrity hash;
  `rc-release --target embed build` rewrites them, and the release check fails when one is stale.
- The mock's embed routes (`tools/src/rhover_connect_tools/embed_mock.py`) follow Rhover's contract for them (D-284),
  which Rhover's partner OpenAPI document does not describe.

## Try the plugin locally

Chat with the plugin in Claude Code against the simulated Rhover server, with no Rhover account and nothing sent anywhere:

```sh
export RHOVER_EVALS_LIVE=1              # the deliberate opt-in: the chat calls a model
uv run rhover-evals try                 # the plugin as shipped
uv run rhover-evals try --no-skills     # only the MCP server, for comparison
```

The session is isolated from your own Claude Code setup (no other plugins, settings or connectors). The simulator answers before sign-in, like the shared address, so this never shows the sign-in Claude's own address asks for first. To install the plugin from your checkout instead:

```text
/plugin marketplace add /path/to/rhover-connect
/plugin install rhover@rhover
```

Other Agent Plugins clients load the `plugin/` directory directly; see their documentation.

## Change a skill

1. Edit `plugin/skills/<name>/SKILL.md`. Keep it short: the description is loaded into every session, the body whenever the skill runs.
2. Restate the workflow and the rules that protect the person; do not copy Rhover's tool descriptions, which the server already sends.
3. Run the validation above and the smoke evaluation (below) with both arms, and compare with the last baseline.
4. When the description changes, check it against both the train and the validation scenarios; tune only on the train split.

## Evaluations

See [`evals/README.md`](evals/README.md). In short:

```sh
export RHOVER_EVALS_LIVE=1                           # the deliberate opt-in: evaluations spend the allowance
uv run rhover-evals run --suite smoke --arm both     # 27 scenarios, with and without the skills
uv run rhover-evals run --suite full --arm both      # all 115
```

Runs use Claude Code signed in with a Claude subscription; the runner refuses API-key authentication. Without `RHOVER_EVALS_LIVE=1`, `run`, `regrade`, `try` and `record-tools` refuse to start, so automated validation cannot start them by accident. Results are written under `evals/runs/` (ignored by git) and stay out of this repository.

## Continuous integration

- `CI` runs on every pull request, every push to `main` and nightly, on standard GitHub-hosted runners (free for public repositories). It runs everything in [Validate](#validate) plus Claude Code's own marketplace validator, with a read-only token and no secrets, so pull requests from forks run it too.
- `Evals` runs the full suite nightly and either suite on manual dispatch, on a self-hosted runner, because evaluations need a Claude subscription signed in. The workflow has no pull request trigger. Which workflows may use a self-hosted runner is decided by its runner group, and this repository is public, so the runner sits in a group of its own that is restricted to this one workflow file on `main` (the group's selected-workflows setting) and serves nothing else; this repository is never added to a runner group that other repositories or other workflows use. Before the job can run, the owner must create that group and its runner, point the workflow's `runs-on` at it, require approval for workflow runs of all outside contributors, sign Claude Code in on the runner and set the repository variable `RHOVER_EVALS_RUNNER_READY` to `true`; until then it shows as skipped. Results stay on the runner, under `$HOME/rhover-evals/results` unless the repository variable `RHOVER_EVALS_RESULTS_DIR` names another directory; the public log shows only the gate verdict. Run the smoke suite yourself for each change to `plugin/` or `evals/` (see [Evaluations](#evaluations)).
- The `SDKs` job of `CI` builds and tests both SDKs on the latest Node.js 22 with the oldest supported Python and on Node.js 24 with the newest Python (the SDK supports Node.js 22.12 or later; running the `.ts` examples directly needs 22.18), fails when the generated code is stale or the SDK surface breaks without the version bump it needs, and runs every documentation example against the mock.
- `OpenAPI sync` runs nightly once the repository variable `RHOVER_OPENAPI_SYNC` is `true` (and on manual dispatch), on a GitHub-hosted runner: when Rhover's published partner document changes, it vendors it, regenerates and tests the SDKs in a job without write access, and opens a pull request from a second job that runs none of the regenerated code (see [`openapi/README.md`](openapi/README.md)). `RHOVER_OPENAPI_URL` may name another published document, such as the sandbox's.
- The `Embed` job of `CI` builds the components, runs their unit tests and the release check, and runs the browser tests in Google Chrome (sandbox on) on a standard GitHub-hosted runner.
- `Release` runs on pushes to `main` that touch the plugin, the SDKs or the components, on a GitHub-hosted runner, and tags new versions, see below.

## Releasing

The plugin follows Semantic Versioning. A release is a reviewed pull request that bumps the version:

```sh
uv run rc-release bump minor     # or patch, major, or an explicit X.Y.Z
```

This updates `plugin/plugin.json` and the Claude Code marketplace entry together. When the pull request merges, the `Release` workflow validates the plugin and creates the annotated tag `plugin-v<version>` on the merge commit. A merge without a version bump tags nothing. `rc-release check` shows what would happen.

The two SDKs share one version and follow Semantic Versioning. Nothing is published before Rhover's production go-live, so the 0.x versions are pre-release only (a breaking change bumps the minor version). The first published release is 1.0.0, for contract version 1. From 1.0.0 on, the SDKs follow Semantic Versioning for their own public surface: any breaking change needs a major bump, both a contract version change (`contractVersion` in `openapi/sdk-surface.json`) and a break of the SDK surface while the contract stays the same. The SDK major version therefore need not equal the contract version. Each release declares the contract version it supports: `rhover.contractVersion` in `packages/sdk-js/package.json`, `[tool.rhover] contract-version` in `python/pyproject.toml`, `CONTRACT_VERSION` at run time and the `sdk-v` tag message. `uv run rc-sdk generate` writes the package metadata from `openapi/`, and CI fails when it disagrees:

```sh
uv run rc-release --target sdk bump minor     # packages/sdk-js, python and both lockfiles together
uv run rc-release --target sdk check
```

On merge the same workflow tags `sdk-v<version>`, after checking that the version files agree, the generated code is current and any breaking change since the last `sdk-v` tag came with the bump it needs. Both packages carry guards against accidental publishing until the owner's go-live release: `"private": true` in `packages/sdk-js/package.json` and the `Private :: Do Not Upload` classifier in `python/pyproject.toml`.

The embeddable components, `@rhover/embed` and `@rhover/react`, share one version. Each version's hosted script is
committed as `packages/embed/releases/<version>/rhover.js`, listed in `packages/embed/releases/manifest.json` with its
integrity hash, and never changes once tagged: Rhover's website serves exactly that file at `/embed/v<version>/rhover.js`.

```sh
uv run rc-release --target embed bump minor   # version files, then build, write the release file and its hashes,
                                              # and update every shown script tag
uv run rc-release --target embed build        # after a source change, rebuild the untagged version's file
uv run rc-release --target embed check
```

On merge the same workflow tags `embed-v<version>` with the file's address and integrity hash in the tag message. Both
packages carry `"private": true` until go-live.

The OpenAI plugin directory takes a separate package: the portable plugin plus OpenAI-only sign-in settings that Agent Plugins does not allow in `plugin/mcp.json`, and the review cases. It takes the plugin's version and is never tagged:

```sh
uv run rc-release --target openai build   # dist/openai/rhover-<version>.zip, checked offline
uv run rc-release --target openai check   # what CI runs: build in a temporary directory and check
```

The sign-in scopes are the `sign_in_scopes` setting in `submission/openai.toml`; see [docs/chatgpt-and-codex.md](docs/chatgpt-and-codex.md) for the package, its checks and the owner's install check.

Releases **publish nothing**: no npm or PyPI package, no CDN upload, no plugin marketplace or directory submission and no GitHub release. Publishing and directory listings are separate, owner-approved steps after Rhover's production service is live. The package names `@rhover/sdk`, `rhover`, `@rhover/embed` and `@rhover/react` are proposed, not reserved.

## Commit messages

Write a short imperative subject line and explain why in the body when it is not obvious.
