# Rhover Connect

Rhover Connect lets AI assistants, agents, websites and apps help people reach licensed U.S. lawyers through [Rhover](https://rhover.ai), with the person's explicit approval at every step.

This repository holds the open-source parts of Rhover Connect under the Apache 2.0 license. Today it contains:

| Path | What it is |
|---|---|
| [`plugin/`](plugin) | The **Rhover Agent Plugin**: two skills and Rhover's remote MCP server, packaged to the [Agent Plugins 1.0.0](https://agent-plugins.org/specification) standard. |
| [`.claude-plugin/`](.claude-plugin) | A Claude Code marketplace entry for the same plugin (Claude Code reads its own plugin format). |
| [`evals/`](evals) | The evaluation harness: 80 public scenarios, a simulated Rhover MCP server, a Claude Code runner and the metrics. |
| [`schemas/`](schemas) | Vendored copies of the canonical Agent Plugins JSON Schemas used for validation. |
| [`tools/`](tools) | Validation and release tooling for this repository. |

JavaScript, TypeScript and Python client libraries and embeddable website components will join this repository later.

> **Status.** The plugin is complete and validated, but Rhover's production MCP endpoint (`https://mcp.rhover.ai/mcp`) is not open yet. Until it is, the plugin installs and its skills load, but signing in to Rhover does not work. Nothing here is published to a package registry or plugin directory yet.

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

## Evaluations

The skills are measured against 80 realistic scenarios: 30 where the plugin should take part, 30 near misses where it should not, and 20 multi-turn hiring and follow-up conversations with a simulated person. The metrics are trigger precision and recall, the unnecessary referral rate, consent compliance (a hard gate at 100 percent), workflow completion, tool-call errors and practice-area and state mapping accuracy, each compared with a no-skill baseline. See [`evals/README.md`](evals/README.md).

## Contributing and security

See [CONTRIBUTING.md](CONTRIBUTING.md) for development, validation, evaluations and releases, and [SECURITY.md](SECURITY.md) to report a vulnerability.

## License

[Apache License 2.0](LICENSE).
