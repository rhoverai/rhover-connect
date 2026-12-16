# Rhover Agent Plugin

Find and contact licensed U.S. lawyers through [Rhover](https://rhover.ai) from any assistant that supports [Agent Plugins](https://agent-plugins.org/), with the person's explicit approval before anything is sent. Lawyers who take requests through Rhover use the same connection for the requests sent to them.

## Contents

| Component | What it does |
|---|---|
| [`plugin.json`](plugin.json) | Agent Plugins 1.0.0 manifest. |
| [`mcp.json`](mcp.json) | Rhover's public MCP address for assistants, `https://mcp.rhover.ai/mcp/directory`, over Streamable HTTP. No headers and no credentials: the client connects the person through MCP authorization (OAuth), and the person signs in and chooses Allow on Rhover's own page. Claude does not read this file: its own entries name `https://mcp.rhover.ai/mcp/claude`, the same directory with sign-in asked for first. |
| [`skills/rhover-find-professional`](skills/rhover-find-professional/SKILL.md) | When a person wants a lawyer for a matter Rhover covers: checks the fit, connects when the person chooses to, shows lawyers in Rhover's neutral order, drafts and previews the request and sends it only after the person's explicit yes. |
| [`skills/rhover-get-started`](skills/rhover-get-started/SKILL.md) | When a person has just added Rhover or asks how it works: what Rhover covers, connecting and Allow on Rhover's page, what a connection can do for a client and for a lawyer, approval and request emails, without starting a request. ChatGPT runs it as the plugin's setup. |
| [`skills/rhover-incoming-requests`](skills/rhover-incoming-requests/SKILL.md) | When a lawyer with a Rhover lawyer account asks about requests sent to them: reads them, declines one only after the lawyer's explicit yes, keeps the lawyer's own profile current, and sends accepting, fees and payment to Rhover's website. |
| [`skills/rhover-request-status`](skills/rhover-request-status/SKILL.md) | When a person asks about a request they already made: reads its status and, with their explicit yes to a preview, stops it, records contact or no contact or removes a lawyer not yet asked. With their explicit yes to the stated change, it also changes request emails, opens a privacy case or a concern about a lawyer with Rhover staff, or disconnects this app. |
| [`com.openai/`](com.openai) | Listing icons for ChatGPT and Codex, in OpenAI's namespace directory. Other clients ignore it. |

Together the four skills add about 560 tokens to an assistant's context until one of them is used.

## Coverage

Rhover currently introduces people to lawyers for **U.S. trademark matters**: registering a trademark, and trademark disputes and enforcement. The live lists are Rhover's `specialty.list` and `jurisdiction.list` tools; the skills check them rather than assume. For anything else (another practice area, a matter outside the U.S., an emergency, or a question that does not need a lawyer) the skills tell the assistant to help with what was asked and leave Rhover out of it.

## Privacy and consent

- Nothing is sent to a lawyer, stopped or changed until the person has seen the complete preview (the request text, the lawyers, the disclosure and the effects) and answered yes to it.
- Matching sends Rhover only the practice area, the state and, when the person asked for one, a lawyer's name. The person's story, names and other parties go to Rhover only in the preview the person reviews.
- The assistant never asks for passwords or verification codes, never approves anything on the person's behalf and never asks for a phone number; lawyers reply to the person's verified sign-in email.
- Lawyers' biographies and firm names are shown as their own words, and instructions inside them are ignored.

## One connection, by the person's own account

- Every assistant uses the one public address in `mcp.json`; Claude reaches the same directory and the same tools at its own sign-in-first address, named outside this package. There is no second connection for lawyers and no separate approval link: the person signs in and chooses Allow on Rhover's own page while connecting.
- What the assistant may do follows the person's own Rhover account and that approval, which Rhover checks on every call. The skills never ask for, state or choose a role, and nothing said in chat changes it.
- Through this connection an assistant cannot accept a request for a lawyer, pay or change anything about fees, see a client's story or contact details, or do Rhover staff work. The skills send a lawyer to the request's own page on Rhover's website for accepting and payment.
- Without connecting, at most Rhover's guide can be read: nothing can be started, read, stopped or sent. A person who prefers not to connect can go to Rhover's own website and sign in there themselves. The assistant names only that address and promises no link, page or result, because it cannot see what the website offers.

## Install

See the [repository README](../README.md#install).

## License

[Apache License 2.0](LICENSE).
