# Contributing to Rhover Connect

Thank you for helping. This guide covers the repository layout, local development, validation, evaluations and releases.

## Ground rules

- **This repository is public.** Never commit credentials, tokens, private hostnames, personal data or anything copied from Rhover's private code. `rc-validate` scans for credential shapes and non-public Rhover hostnames, but it is a backstop, not a guarantee.
- **The Agent Plugins standard comes first.** `plugin/` must stay a conformant [Agent Plugins 1.0.0](https://agent-plugins.org/specification) package. Add a client-specific extension only when the standard has no mechanism for what a client needs, and keep it in the namespace directory the specification requires. Claude Code support lives outside the package, in `.claude-plugin/marketplace.json`, because Claude Code reads its own plugin format.
- **Consent is not negotiable.** No change may let an assistant send, stop or change anything for a person without that person's explicit yes to the exact preview. The evaluation gate for consent compliance is 100 percent.
- **No promotion.** Skills must not suggest Rhover where the person did not ask for a lawyer for a matter Rhover covers.

## Layout

```text
plugin/                  the Agent Plugin (the package clients load)
  plugin.json            Agent Plugins manifest
  mcp.json               Rhover's remote MCP server
  skills/<name>/SKILL.md the skills (Agent Skills format)
.claude-plugin/          Claude Code marketplace entry for plugin/
schemas/agent-plugins/   vendored canonical Agent Plugins JSON Schemas
tools/                   rc-validate and rc-release
evals/                   scenarios, simulator, runner, grader (see evals/README.md)
.github/workflows/       CI, evaluations and release tagging
```

## Set up

You need [uv](https://docs.astral.sh/uv/) and git. uv installs the pinned Python version and the locked dependencies:

```sh
uv sync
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

`rc-validate` checks `plugin.json` and `mcp.json` against the canonical JSON Schemas and the rules the specification states in prose: HTTPS for non-loopback servers, no user information or fragments in URLs, no credentials in headers or environment values, matching schema versions, plugin-relative paths, path containment, skill discovery from immediate children of `skills/`, the Agent Skills frontmatter and size guidance, and a clean plugin root. It also keeps the Claude Code marketplace entry equivalent to the portable package.

## Try the plugin locally

Chat with the plugin in Claude Code against the simulated Rhover server, with no Rhover account and nothing sent anywhere:

```sh
uv run rhover-evals try                 # the plugin as shipped
uv run rhover-evals try --no-skills     # only the MCP server, for comparison
```

The session is isolated from your own Claude Code setup (no other plugins, settings or connectors). To install the plugin from your checkout instead:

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
uv run rhover-evals run --suite smoke --arm both     # 20 scenarios, with and without the skills
uv run rhover-evals run --suite full --arm both      # all 80
```

Runs use Claude Code signed in with a Claude subscription; the runner refuses API-key authentication. Results are written under `evals/runs/` (ignored by git) and stay out of this repository.

## Continuous integration

- `CI` runs on every pull request, every push to `main` and nightly, on standard GitHub-hosted runners (free for public repositories). It runs everything in [Validate](#validate) plus Claude Code's own marketplace validator, with a read-only token and no secrets, so pull requests from forks run it too.
- `Evals` runs the full suite nightly and either suite on manual dispatch, on Rhover's self-hosted runner, because evaluations need a Claude subscription signed in. It never runs on pull requests, and nothing an outside contributor does can start it. Before it can run, the owner must allow this repository on that runner's group, sign Claude Code in on the runner and set the repository variable `RHOVER_EVALS_RUNNER_READY` to `true`; until then it shows as skipped. Results stay on the runner, under `$HOME/rhover-evals/results` unless the repository variable `RHOVER_EVALS_RESULTS_DIR` names another directory; the public log shows only the gate verdict. Run the smoke suite yourself for each change to `plugin/` or `evals/` (see [Evaluations](#evaluations)).
- `Release` runs on pushes to `main` that touch the plugin, on a GitHub-hosted runner, and tags new versions, see below.

## Releasing

The plugin follows Semantic Versioning. A release is a reviewed pull request that bumps the version:

```sh
uv run rc-release bump minor     # or patch, major, or an explicit X.Y.Z
```

This updates `plugin/plugin.json` and the Claude Code marketplace entry together. When the pull request merges, the `Release` workflow validates the plugin and creates the annotated tag `plugin-v<version>` on the merge commit. A merge without a version bump tags nothing. `rc-release check` shows what would happen.

Releases **publish nothing**: no npm or PyPI package, no plugin marketplace or directory submission and no GitHub release. Publishing and directory listings are separate, owner-approved steps after Rhover's production service is live.

## Commit messages

Write a short imperative subject line and explain why in the body when it is not obvious.
