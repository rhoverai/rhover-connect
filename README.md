# Rhover Connect

Rhover Connect lets AI assistants, agents, websites and apps help people reach licensed U.S. lawyers through [Rhover](https://rhover.ai), with the person's explicit approval at every step.

This repository holds the open-source parts of Rhover Connect under the Apache 2.0 license. Today it contains:

| Path | What it is |
|---|---|
| [`plugin/`](plugin) | The **Rhover Agent Plugin**: two skills and Rhover's remote MCP server, packaged to the [Agent Plugins 1.0.0](https://agent-plugins.org/specification) standard. |
| [`.claude-plugin/`](.claude-plugin) | A Claude Code marketplace entry for the same plugin (Claude Code reads its own plugin format). |
| [`evals/`](evals) | The evaluation harness: 80 public scenarios, a simulated Rhover MCP server, a Claude Code runner and the metrics. |
| [`packages/sdk-js/`](packages/sdk-js) | **`@rhover/sdk`**, the JavaScript and TypeScript SDK (server-side, no runtime dependencies). |
| [`python/`](python) | **`rhover`**, the Python SDK (synchronous and `asyncio`). |
| [`openapi/`](openapi) | The pinned copy of Rhover's partner OpenAPI document the SDKs are generated from, with its source. |
| [`docs/`](docs) | Guides for [backend REST, JavaScript and TypeScript](docs/backend-rest.md) and [Python](docs/python.md). |
| [`examples/`](examples) | Complete example programs; CI runs every one against a mock of the API built from the OpenAPI document. |
| [`schemas/`](schemas) | Vendored copies of the canonical Agent Plugins JSON Schemas used for validation. |
| [`tools/`](tools) | Validation, SDK generation, the API mock, synchronization and release tooling for this repository. |

Embeddable website components will join this repository later.

> **Status.** The plugin is built and passes the Agent Plugins schema validation, but Rhover's production MCP endpoint (`https://mcp.rhover.ai/mcp`) is not open yet. Until it is, the plugin installs and its skills load, but signing in to Rhover does not work. The SDKs cover the operations in Rhover's partner OpenAPI document, person sign-in (OAuth with PKCE) and webhook verification with replay protection, and are tested only against a local mock built from that document: no public sandbox exists yet, so no test has run against Rhover's sandbox or production. The app routes they call with an app's secret key are built at Rhover but not live, and webhook verification is provisional until Rhover approves its webhook design (D-285). Nothing here is published to a package registry or plugin directory yet.

## What the plugin does

When a person asks their assistant for a lawyer for a matter Rhover covers (currently U.S. trademark registration and trademark disputes), the plugin lets the assistant:

- confirm the matter fits Rhover, and stay out of the way when it does not;
- sign the person in to Rhover through the client's own Connect flow (OAuth; no API keys);
- show lawyers in Rhover's neutral rotation, or the lawyer the person named, exactly as Rhover returns them;
- draft the request with the person, show the complete preview and send it only after the person says yes;
- follow, stop or update the person's existing requests.

Rhover is not a law firm and gives no legal advice. The skills never rank or recommend lawyers, never suggest Rhover for questions that do not need a lawyer, and never submit a request or share personal information without the person's explicit yes to the exact preview. See [`plugin/README.md`](plugin/README.md) for the details.

## Install

The plugin needs no configuration and no credentials: the client connects to `https://mcp.rhover.ai/mcp` over Streamable HTTP and handles Rhover sign-in itself.

### Clients that support Agent Plugins

Install the [`plugin/`](plugin) directory with your client's plugin feature. Clients listed as compatible on [agent-plugins.org](https://agent-plugins.org/compatible-clients) include VS Code, Cursor, GitHub Copilot, ChatGPT and Codex, Kiro, Hermes Agent, OpenClaw, Grok Bot, NanoClaw, OpenHands, Perplexity Computer, Google Antigravity and Devin; follow the setup instructions linked from that page for your client.

### Claude Code

Claude Code uses its own plugin format, so this repository also publishes a marketplace entry for the same package:

```text
/plugin marketplace add rhoverai/rhover-connect
/plugin install rhover@rhover
```

To try a local checkout without installing it, see [CONTRIBUTING.md](CONTRIBUTING.md#try-the-plugin-locally).

### Assistants without plugin support

Clients that accept remote MCP servers (custom connectors) can add `https://mcp.rhover.ai/mcp` directly. Clients that accept Agent Skills uploads can add the folders in [`plugin/skills/`](plugin/skills) as well.

## SDKs

The JavaScript and TypeScript SDK and the Python SDK call Rhover's HTTP API from servers, with the same operations,
names and types, generated from Rhover's partner OpenAPI document:

- an app's own calls with its **secret key** (`rho_live_sk_...` on production, `rho_test_sk_...` on the sandbox, from
  the developer console): the app's record and the catalog it may use. A key identifies the app and never acts for a
  person, and the SDKs refuse to run with one in a browser;
- signing a person in through your partner app (OAuth with PKCE, endpoints discovered from Rhover's
  protected-resource metadata), and acting **for that person** with their access token, renewed through your own
  refresh function when it expires: matching, preparing and following requests, which the person always approves on
  Rhover;
- typed errors, safe automatic retries (an `operationId`, filled in when you leave it out, makes changes repeatable),
  pagination, and webhook verification with replay protection (provisional scheme).

Start with [docs/backend-rest.md](docs/backend-rest.md) or [docs/python.md](docs/python.md). A nightly workflow keeps
[`openapi/`](openapi) in step with Rhover's published document and opens a pull request when it changes; CI fails on
stale generated code and on breaking SDK changes without a version bump. The plan's sync from a rhover-go release tag
with contract tests against the sandbox is not built: there is no public sandbox to test against yet, so the workflow
pulls the published document and tests against the mock (see [`openapi/README.md`](openapi/README.md)). The plan's
`embed.createHandoff(...)` is not in the SDKs yet: it arrives with phase 3 (embeds and handoffs), once the `/v1/embed`
routes are in Rhover's published partner API description.

## Evaluations

The skills are measured against 80 realistic scenarios: 30 where the plugin should take part, 30 near misses where it should not, and 20 multi-turn hiring and follow-up conversations with a simulated person. The metrics are trigger precision and recall, the unnecessary referral rate, consent compliance (a hard gate at 100 percent), workflow completion, tool-call errors and practice-area and state mapping accuracy, each compared with a no-skill baseline. See [`evals/README.md`](evals/README.md).

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) for development, validation, evaluations and releases, and [SECURITY.md](SECURITY.md) to report a vulnerability.

## License

[Apache License 2.0](LICENSE).
