# Rhover in Claude

Claude connects to Rhover at an address of its own, `https://mcp.rhover.ai/mcp/claude`. It is a second entry to the
same directory as the shared address, `https://mcp.rhover.ai/mcp/directory`: the same tools, the same sign-in on
Rhover's own pages, and the same rule that what a person may do follows their own Rhover account and what they allow
there. The one difference is when Rhover asks for sign-in. The shared address answers before sign-in, so an assistant
can list the tools and read Rhover's guide first. Claude's address asks for sign-in on the first request, before it
lists a tool or returns the guide.

This guide covers adding Rhover in Claude's apps and in Claude Code, what sign-in shares, the two checks to run before
anything is announced, and moving an existing connection to the new address.

Nothing in this repository installs, publishes or submits anything, and no command here runs by itself.

> **Status.** Rhover has not opened this address yet: it has to be deployed, switched on and checked in production
> first. Until then the steps below do not connect. No Claude app has connected to it, and what this guide says about
> Claude's own screens comes from Claude's documentation, not from a test of Claude's hosted apps.

## Why Claude has its own address

Claude reads how a connector signs in from the server's own answers. By Claude's documentation, it starts sign-in only
when a request fails with HTTP `401` and a `WWW-Authenticate` challenge
([Authentication for connectors](https://claude.com/docs/connectors/building/authentication)), and the Add custom
connector dialog marks the sign-in choice it read from the server as **Detected**
([Add a connector that isn't in the directory](https://claude.com/docs/connectors/custom/add-unlisted)). A server that
answers the first request without that challenge looks like a server without sign-in: the dialog shows **No sign-in**
as detected, and the person has to know to choose OAuth instead.

The shared address is built to answer first, so Claude's address answers every request without a valid sign-in,
the first one included, with that challenge. The address alone decides this. Nothing a request says about its client
does, because any client can claim any name.

Every other assistant keeps the shared address, and nothing changes for it: ChatGPT and Codex
([docs/chatgpt-and-codex.md](chatgpt-and-codex.md)), the other Agent Plugins clients, and custom connectors in other
assistants. `plugin/mcp.json` names the shared address and stays as it is.

## Add Rhover in Claude (web, desktop and mobile)

Rhover is not in Claude's Connectors Directory, so a person adds it as a custom connector.

1. Open this link. It opens Claude's Add custom connector dialog with the name and the address filled in:

   ```text
   https://claude.ai/customize/connectors?modal=add-custom-connector&connectorName=Rhover&connectorUrl=https%3A%2F%2Fmcp.rhover.ai%2Fmcp%2Fclaude
   ```

   Or open Claude's Connectors page yourself, choose **Add**, then **Add custom connector**, and enter
   `https://mcp.rhover.ai/mcp/claude`.
2. Keep the sign-in choice Claude marks **Detected**, which should be OAuth, and leave the other settings as Claude
   selected them. Rhover needs no client ID, client secret, API key or request header.
3. Choose **Add**, then **Connect**. Claude opens Rhover's page: sign in there and choose **Allow**.

The link only fills in the form. Claude shows that the values came from a link, and nothing is added until the person
confirms. `rc-validate` holds every such link in this repository to Claude's three documented parameters and to this
address.

On a Team or Enterprise plan an Owner adds the connector for the organization, and each member then connects with
their own Rhover account. The same link on the admin path opens the organization's dialog:

```text
https://claude.ai/admin-settings/connectors?modal=add-custom-connector&connectorName=Rhover&connectorUrl=https%3A%2F%2Fmcp.rhover.ai%2Fmcp%2Fclaude
```

A connector carries no skills. Where Claude accepts Agent Skills uploads, add the folders in
[`plugin/skills/`](../plugin/skills) as well.

## Claude Code

Install the plugin from this repository's Claude Code marketplace entry,
[`.claude-plugin/marketplace.json`](../.claude-plugin/marketplace.json), which names Claude's address:

```text
/plugin marketplace add rhoverai/rhover-connect
/plugin install rhover@rhover
```

Rhover then shows as needing sign-in. Run `/mcp`, choose the Rhover server and sign in: Claude Code opens Rhover's
page, where you sign in and choose **Allow**. Until then Claude Code lists no Rhover tool, and the skills tell the
person to connect first.

To add only the connection, without the skills:

```sh
claude mcp add --transport http rhover https://mcp.rhover.ai/mcp/claude
```

## What sign-in shares

A person signs in on Rhover's own pages, never in chat. Rhover knows the verified email the person signed in with, and
lawyers reply to that address. Rhover's sign-in shares no email, name or other profile data with Claude: its ID token
carries no email claim and it has no UserInfo endpoint, as recorded for the same sign-in in
[docs/chatgpt-and-codex.md](chatgpt-and-codex.md#sign-in-scopes). Claude receives only the access to call Rhover's
tools for that person, which the person can withdraw at any time.

## Check before anything is announced

There are two checks, named for what each needs. Neither is automated and CI runs neither.

### Public check (no account)

It shows that the address asks for sign-in first. It needs no account and changes nothing. Run it once Rhover has
switched the address on:

```sh
curl -si https://mcp.rhover.ai/mcp/claude \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18","capabilities":{},"clientInfo":{"name":"check","version":"0"}}}'
```

Expect all of these:

- status `401`, with no tool list, guide or server instructions in the body;
- a `WWW-Authenticate: Bearer` header whose `resource_metadata` is
  `https://mcp.rhover.ai/.well-known/oauth-protected-resource/mcp/claude`;
- that metadata document answering `200`, with `resource` exactly `https://mcp.rhover.ai/mcp/claude`;
- the same request to `https://mcp.rhover.ai/mcp/directory` still answering `200`. That difference is the point, and
  the shared address must keep answering this way for every other assistant.

Claude Code shows the same thing from a Claude client, still without an account:

```sh
claude mcp add --transport http rhover-check https://mcp.rhover.ai/mcp/claude
claude mcp list        # expect: rhover-check ... ! Needs authentication
claude mcp remove rhover-check
```

This check does not show Claude's Add custom connector dialog. Only the signed-in check does.

### Signed-in check (owner-run, staging account)

Run it against Rhover's staging service, never production, with staging test accounts, after Rhover has switched the
address on there. The staging address is in Rhover's private runbook and stays out of this public repository.

1. **Claude Code.** In a local copy of this repository only, change `url` in `.claude-plugin/marketplace.json` to the
   staging address that ends in `/mcp/claude`. Do not commit or push it. Start Claude Code with a clean profile (an
   empty folder in the `CLAUDE_CONFIG_DIR` environment variable), then:

   ```text
   /plugin marketplace add /path/to/rhover-connect
   /plugin install rhover@rhover
   ```

   Check that Rhover shows as needing sign-in before anything else, sign in from `/mcp` with a staging test client
   account and choose **Allow** on Rhover's page. Ask what Rhover covers and whether you have any requests. The
   assistant should give no separate approval link and ask for no account type.
2. **Claude's apps.** Add the staging address as a custom connector, by hand. Record which sign-in choice the dialog
   marks **Detected** before you change anything: this is the observation the address exists for. Then connect, sign
   in, choose **Allow** and ask the same two questions.
3. Disconnect and repeat with a staging test lawyer account: the same connection should also read the requests sent
   to that lawyer, and for accepting one it should only point to the request's page on Rhover's website.
4. Record the results with the date, the app versions and the repository commit in Rhover's private notes, not in
   this repository.
5. Clean up: remove the connector in Claude, and in Claude Code run `/plugin uninstall rhover@rhover` and
   `/plugin marketplace remove rhover`, then discard the local change with
   `git checkout .claude-plugin/marketplace.json`.

## Move an existing connection to the new address

This applies to a Claude connection that was added with the shared address, `https://mcp.rhover.ai/mcp/directory`.
Each address is its own connection: a sign-in for one is not accepted at the other, so moving means signing in and
choosing **Allow** once more. A person's requests live on their Rhover account, not in the connection, so nothing is
lost, sent again or stopped.

- **Claude's apps.** Claude cannot change a custom connector's address or sign-in settings after it is added
  ([Remove a connector](https://claude.com/docs/connectors/custom/add-unlisted#remove-a-connector)). Remove the old
  Rhover connector, then add Rhover again as above. Do not keep both, or Claude sees every Rhover tool twice.
- **Claude Code, the plugin.** Refresh the marketplace and install again. This works whether or not the plugin's
  version number changed:

  ```text
  /plugin uninstall rhover@rhover
  /plugin marketplace update rhover
  /plugin install rhover@rhover
  ```

  Then sign in from `/mcp`. Claude Code keeps sign-ins per address, so the earlier one is not reused.
- **Claude Code, a server added by hand.** Run `claude mcp remove` with the name you gave it, then add the new address
  as above.

Removing a connector in Claude does not by itself withdraw what the person allowed on Rhover. To end that first, ask
the assistant on the old connection to disconnect Rhover: it does so only after the person's explicit yes.

Other assistants and anything else that uses the shared address need no change.
