# Rhover in ChatGPT and Codex

The Rhover Agent Plugin in [`plugin/`](../plugin) is one portable package for every client. This guide covers what this
repository adds for OpenAI's surfaces (ChatGPT and Codex), how to build the package for OpenAI's plugin directory, and
the install check the owner runs before any submission.

Nothing in this repository uploads, publishes or submits anything, and no command here connects to Rhover or OpenAI.

## The public address

ChatGPT, Codex and every other assistant except Claude connect to Rhover's one public MCP address,
`https://mcp.rhover.ai/mcp/directory`, which `plugin/mcp.json` names. It serves one fixed tool list to every caller,
and what a person may do with it follows their own Rhover account and what they allow on Rhover's page: a client's own
requests, and for a Rhover lawyer account also the requests sent to that lawyer and the lawyer's own profile.
Accepting a request, fees and payment, and Rhover staff work are not on it. The address `https://mcp.rhover.ai/mcp`
without `/directory` is for partner apps and the SDKs; a package for an assistant never names it. Claude alone reaches
the same directory at `https://mcp.rhover.ai/mcp/claude`, which asks for sign-in first
([docs/claude-and-claude-code.md](claude-and-claude-code.md)); nothing for ChatGPT or Codex names that address.

Rhover serves the public address only once it is switched on for an environment, and it is off by default. **Nothing
may be published, listed or submitted before Rhover has switched it on in production and the checks below have passed
against it.**

## What is in the repository

| Piece | Where | What it does |
|---|---|---|
| Listing data | `plugin/plugin.json`, under `extensions["com.openai"]` | The directory listing (name, subtitle, description, category, capabilities, links, starter prompts, colors, icons) and the onboarding skill. Agent Plugins [section 8](https://agent-plugins.org/specification#8-client-extensions) reserves this namespace for the client that owns it; other clients ignore it. |
| Icons | `plugin/com.openai/` | Logo and composer icon, light and dark, as square SVGs. They live in the namespace directory the specification requires for client-specific files. |
| Onboarding skill | `plugin/skills/rhover-get-started/` | What Rhover covers, connecting and Allow on Rhover's page, what a connection can do for a client and for a lawyer, approval and request emails. ChatGPT runs it when a person sets the plugin up; other clients load it like any skill. |
| Repository marketplace | `.agents/plugins/marketplace.json` | Lets ChatGPT desktop and Codex install the plugin from this repository. Its entry points at `./plugin`. |
| Submission settings | `submission/openai.toml` | Sign-in scopes, review cases and publication details, used only for the submission package. |
| Submission tool | `uv run rc-release --target openai ...` | Builds the submission ZIP and checks it offline. |

`uv run rc-validate` holds the listing to the directory's final submission limits (lengths, one-line fields, category,
HTTPS links, starter prompts without `@mentions`, brand-color contrast, square icons of at least 48 pixels) and checks
that the repository marketplace agrees with the package. CI runs it on every change.

## Why `plugin/mcp.json` has no OpenAI sign-in settings

OpenAI reads a server's sign-in settings from `extensions["com.openai"].auth` inside that server's entry in `mcp.json`.
Agent Plugins 1.0.0 closes server entries: an unknown field makes the entry invalid, so a conformant client other than
ChatGPT would skip Rhover's server. `plugin/mcp.json` therefore stays canonical, with no OpenAI fields, and the
submission tool adds the OpenAI block only to the package it builds for OpenAI's portal.

## Sign-in scopes

The scopes ChatGPT requests when a person signs in to Rhover are one setting, `sign_in_scopes` in
[`submission/openai.toml`](../submission/openai.toml). It is `openid`, `email` and `offline_access`: the verified
email lawyers already reply to, and no name or other profile data. This is the owner's choice of 2026-12-06 for what
account data ChatGPT receives at sign-in. Changing the setting changes only the submission package, never `plugin/`.

What the request gets today, as recorded from Rhover's server on a local test stack on 2026-12-13 (not from a real
ChatGPT): Rhover's sign-in accepts a request for exactly these three scopes on the public address and issues a
refresh token, but it **shares no email**. Its ID token carries no `email` or `email_verified` claim, it has no
UserInfo endpoint, and its metadata lists only `openid` and `offline_access`. So asking for `email` does no harm and
gives ChatGPT nothing, and any ChatGPT feature that needs a verified email from the app, such as a workspace's domain
restriction, will not work with Rhover until Rhover decides to share that claim. Do not tell a reviewer or a
workspace admin that Rhover provides an email. **Check the scopes again in the install check below** against the
service the package will point at.

## Build the submission package

```sh
uv run rc-release --target openai build    # writes dist/openai/rhover-<version>.zip and checks it
uv run rc-release --target openai check    # builds in a temporary directory and checks (what CI runs)
uv run rc-release --target openai check dist/openai/rhover-<version>.zip   # check an existing ZIP
```

The ZIP holds the portable package from `plugin/`, byte for byte, except two files:

- `mcp.json` gains, on Rhover's one server, `extensions["com.openai"].auth` with `type: "oauth"`, Client ID
  Metadata Document registration (`client.mode: "cimd"`, always; the package carries no client ID) and the sign-in
  scopes as `defaultScopes`;
- `plugin.json` gains `review` (five positive and three negative cases, and the walkthrough video link once recorded)
  and `publication` (countries and release notes) under `extensions["com.openai"]`. Each case's prompt is copied from
  the evaluation scenario it names, so reviewers try what the [evaluations](../evals/README.md) measure.

The build is reproducible (sorted entries, fixed timestamps and modes), and hidden files such as `.DS_Store` are left
out. The version is the plugin's version
(`rc-release bump` changes both); the OpenAI target never tags.

The offline check applies every rule a file can show: the archive limits and entry paths, the package identity, the
listing limits and images, the skills, one remote HTTPS server without headers, a valid OAuth block without a client
ID or secret, exactly five positive and three negative cases with the fields each needs, release notes, country codes,
no lifecycle hooks or registered-app references, no `clientSecret`, `test_credentials` or `reviewer_instructions`,
and no credential-shaped text. It reports a missing walkthrough video as a warning. It lists what only OpenAI's portal
or Rhover's live service can show: identity and attestations, domain verification, the tool scan, annotation
justifications, reviewer credentials, the skill safety scans and reachable listing pages.

## Install check (owner-run)

Before Rhover's first submission, the owner checks that ChatGPT desktop and Codex install the plugin from this
repository and that the canonical `mcp.json`, with no OpenAI sign-in block, connects through OAuth discovery alone. No real ChatGPT,
Codex, Claude or Grok Bot has connected to the public address yet: until this check has run, everything this
repository says about a host is from Rhover's own tests with clients shaped like it.
Run it against Rhover's staging service, never production, after Rhover has switched the public address on there.
These steps are not automated and CI never runs them.

1. Clone this repository to a local folder. In that copy only, change `url` in `plugin/mcp.json` to the staging
   address of the public route (the one that ends in `/mcp/directory`) from Rhover's private runbook. Do not commit or
   push this change; the staging address stays out of this public repository.
2. Add the local copy as a marketplace and confirm Codex sees it:

   ```sh
   codex plugin marketplace add /path/to/rhover-connect
   codex plugin marketplace list
   ```

3. **ChatGPT desktop (Work mode).** Restart the app, open the Plugins Directory, choose the **Rhover** marketplace and
   install **Rhover**. Check the listing in light and dark mode: name, subtitle, icon, description and the three starter
   prompts. Run setup and check that the onboarding skill explains Rhover without starting a request or a sign-in.
4. Try the first starter prompt. When Rhover needs the person signed in, ChatGPT should offer to connect. Sign in with
   a staging test client account, choose Allow on Rhover's page in that same visit and continue until lawyers are
   shown. The assistant should give no separate approval link and ask for no account type. Record whether the
   connection worked with the canonical `mcp.json`, which scopes the sign-in requested and accepted, and anything that
   failed.
5. Disconnect, then connect again with a staging test lawyer account. Ask whether new requests are waiting, and ask
   to accept one: the assistant should read the lawyer's own requests through the same connection, and for accepting
   it should only point to the request's page on Rhover's website. Ask the same lawyer to find a lawyer for a matter
   of their own: the client steps should work on the same connection.
6. **Codex.** In Codex (in the ChatGPT desktop app, or the CLI), check that the Rhover plugin is installed and
   enabled; the CLI's setting is `[plugins."rhover@rhover"] enabled = true` in `~/.codex/config.toml`. Repeat steps 4
   and 5 there.
7. Record the results with the date, app versions and the repository commit in Rhover's private notes, not in this
   repository.
8. Clean up: `codex plugin marketplace remove rhover`, uninstall the plugin in ChatGPT, and discard the local change
   with `git checkout plugin/mcp.json`.

## Before submission

Submission is the owner's step, in OpenAI's portal, after Rhover's production service is live with the public address
switched on and the install check above passed against it. Before uploading the ZIP: check that the address in the
ZIP's `mcp.json` is the public one, that Rhover's sign-in accepted the scopes, record the walkthrough video and set `demo_recording_url`, write the release notes for
the version, and complete everything the check lists as not checkable offline.
