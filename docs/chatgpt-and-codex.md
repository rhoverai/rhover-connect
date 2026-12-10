# Rhover in ChatGPT and Codex

The Rhover Agent Plugin in [`plugin/`](../plugin) is one portable package for every client. This guide covers what this
repository adds for OpenAI's surfaces (ChatGPT and Codex), how to build the package for OpenAI's plugin directory, and
the install check the owner runs before any submission.

Nothing in this repository uploads, publishes or submits anything, and no command here connects to Rhover or OpenAI.

## What is in the repository

| Piece | Where | What it does |
|---|---|---|
| Listing data | `plugin/plugin.json`, under `extensions["com.openai"]` | The directory listing (name, subtitle, description, category, capabilities, links, starter prompts, colors, icons) and the onboarding skill. Agent Plugins [section 8](https://agent-plugins.org/specification#8-client-extensions) reserves this namespace for the client that owns it; other clients ignore it. |
| Icons | `plugin/com.openai/` | Logo and composer icon, light and dark, as square SVGs. They live in the namespace directory the specification requires for client-specific files. |
| Onboarding skill | `plugin/skills/rhover-get-started/` | What Rhover covers, the Connect step, Allow on Rhover's page, approval and request emails. ChatGPT runs it when a person sets the plugin up; other clients load it like any skill. |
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
[`submission/openai.toml`](../submission/openai.toml). It defaults to `openid`, `email` and `offline_access`: the
verified email lawyers already reply to, and no name or other profile data. This default is the recommended answer to
an open owner decision about what account data ChatGPT receives at sign-in; **the owner has not confirmed it yet.**
Confirm or change it before building a package for submission. Changing it changes only the submission package, never
`plugin/`.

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
repository and that the canonical `mcp.json`, with no OpenAI sign-in block, connects through OAuth discovery alone.
Run it against Rhover's staging service, never production. These steps are not automated and CI never runs them.

1. Clone this repository to a local folder. In that copy only, change `url` in `plugin/mcp.json` to the staging MCP
   URL from Rhover's private runbook. Do not commit or push this change; the staging address stays out of this public
   repository.
2. Add the local copy as a marketplace and confirm Codex sees it:

   ```sh
   codex plugin marketplace add /path/to/rhover-connect
   codex plugin marketplace list
   ```

3. **ChatGPT desktop (Work mode).** Restart the app, open the Plugins Directory, choose the **Rhover** marketplace and
   install **Rhover**. Check the listing in light and dark mode: name, subtitle, icon, description and the three starter
   prompts. Run setup and check that the onboarding skill explains Rhover without starting a request or a sign-in.
4. Try the first starter prompt. When Rhover needs the person signed in, ChatGPT should offer to connect. Sign in with
   a staging test account, choose Allow on Rhover's page and continue until lawyers are shown. Record whether the
   connection worked with the canonical `mcp.json`, which scopes the sign-in requested, and anything that failed.
5. **Codex.** In Codex (in the ChatGPT desktop app, or the CLI), check that the Rhover plugin is installed and
   enabled; the CLI's setting is `[plugins."rhover@rhover"] enabled = true` in `~/.codex/config.toml`. Repeat step 4
   there.
6. Record the results with the date, app versions and the repository commit in Rhover's private notes, not in this
   repository.
7. Clean up: `codex plugin marketplace remove rhover`, uninstall the plugin in ChatGPT, and discard the local change
   with `git checkout plugin/mcp.json`.

## Before submission

Submission is the owner's step, in OpenAI's portal, after Rhover's production service is live. Before uploading the
ZIP: confirm the sign-in scopes, record the walkthrough video and set `demo_recording_url`, write the release notes for
the version, and complete everything the check lists as not checkable offline.
