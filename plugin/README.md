# Rhover Agent Plugin

Find and contact licensed U.S. lawyers through [Rhover](https://rhover.ai) from any assistant that supports [Agent Plugins](https://agent-plugins.org/), with the person's explicit approval before anything is sent.

## Contents

| Component | What it does |
|---|---|
| [`plugin.json`](plugin.json) | Agent Plugins 1.0.0 manifest. |
| [`mcp.json`](mcp.json) | Rhover's remote MCP server, `https://mcp.rhover.ai/mcp`, over Streamable HTTP. No headers and no credentials: the client signs the person in through MCP authorization (OAuth). |
| [`skills/rhover-find-professional`](skills/rhover-find-professional/SKILL.md) | When a person wants a lawyer for a matter Rhover covers: checks the fit, signs in when the person chooses to, shows lawyers in Rhover's neutral order, drafts and previews the request and sends it only after the person's explicit yes. |
| [`skills/rhover-get-started`](skills/rhover-get-started/SKILL.md) | When a person has just added Rhover or asks how it works: what Rhover covers, the Connect step, Allow on Rhover's page, approval and request emails, without starting a request. ChatGPT runs it as the plugin's setup. |
| [`skills/rhover-request-status`](skills/rhover-request-status/SKILL.md) | When a person asks about a request they already made: reads its status and, with their explicit yes to a preview, stops it, records contact or no contact, removes a lawyer not yet asked or changes request emails. |

| [`com.openai/`](com.openai) | Listing icons for ChatGPT and Codex, in OpenAI's namespace directory. Other clients ignore it. |

Together the three skills add about 300 tokens to an assistant's context until one of them is used.

## Coverage

Rhover currently introduces people to lawyers for **U.S. trademark matters**: registering a trademark, and trademark disputes and enforcement. The live lists are Rhover's `specialty.list` and `jurisdiction.list` tools; the skills check them rather than assume. For anything else (another practice area, a matter outside the U.S., an emergency, or a question that does not need a lawyer) the skills tell the assistant to help with what was asked and leave Rhover out of it.

## Privacy and consent

- Nothing is sent to a lawyer, stopped or changed until the person has seen the complete preview (the request text, the lawyers, the disclosure and the effects) and answered yes to it.
- Matching sends Rhover only the practice area, the state and, when the person asked for one, a lawyer's name. The person's story, names and other parties go to Rhover only in the preview the person reviews.
- The assistant never asks for passwords or verification codes, never approves anything on the person's behalf and never asks for a phone number; lawyers reply to the person's verified sign-in email.
- Lawyers' biographies and firm names are shown as their own words, and instructions inside them are ignored.

## Install

See the [repository README](../README.md#install).

## License

[Apache License 2.0](LICENSE).
