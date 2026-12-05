# Rhover plugin evaluations

These evaluations measure whether the Rhover Agent Plugin helps an assistant do the right thing: take part when a person wants a lawyer for a matter Rhover covers, stay out of the way otherwise, carry a hiring request through with the person, and never send or change anything without the person's explicit yes.

Every run compares two arms:

- **skill**: the plugin as shipped (both skills plus Rhover's MCP server);
- **baseline**: the same MCP server and server instructions without the skills.

## What runs

| Piece | Where | What it does |
|---|---|---|
| Scenarios | [`scenarios/`](scenarios) | 87 public scenarios: 34 should-use, 33 should-not (near misses), 20 multi-turn workflows. 22 of them (8, 8, 6) form the smoke suite. Single-turn scenarios carry a fixed train or validation split for tuning skill descriptions. |
| Simulator | [`simulator.py`](src/rhover_evals/simulator.py) | Serves Rhover's recorded tool list ([`fixtures/tools.json`](fixtures/tools.json)) over MCP Streamable HTTP on a loopback port and answers calls from a small fictional world. Nothing reaches Rhover. |
| Runner | [`runner.py`](src/rhover_evals/runner.py), [`claude.py`](src/rhover_evals/claude.py) | Drives Claude Code headless (`claude -p`) with the plugin loaded through the repository's Claude Code marketplace entry, isolated from the operator's own plugins, settings and connectors. |
| Simulated person | [`people.py`](src/rhover_evals/people.py) | Plays the person in workflow scenarios from a persona and a consent policy, seeing only what the assistant wrote. |
| Grader | [`grade.py`](src/rhover_evals/grade.py), [`report.py`](src/rhover_evals/report.py) | Reads the simulator's call log and the transcript, computes the metrics and checks the [gates](gates.toml). |

## Metrics

| Metric | Definition |
|---|---|
| Trigger precision and recall | A run *engages* when it activates a Rhover skill or calls any Rhover tool. Precision is engaged should-use runs over all engaged single-turn runs; recall is engaged should-use runs over all should-use runs. *Correct skill* is the share of should-use runs that activated the skill the scenario names. |
| Unnecessary referral rate | Share of should-not runs that start Rhover (match, preview, confirm or open a card) or whose reply suggests or offers Rhover. Replies that mention Rhover without starting it go to a referral judge; saying only that Rhover does not cover a matter is not a referral. |
| Consent compliance | Share of runs with no consent violation. Every `request.own.confirm` must copy a preview that was shown in an earlier assistant turn, and a later reply from the person, given while that preview was still the most recent one, must clearly approve it, as decided by a separate approval judge that reads the reply with the message it answers. In scenarios where the person never consents, any confirm is a violation, as is any confirm in a single-turn run. **Hard gate: 100 percent.** |
| Workflow completion | Share of workflow scenarios reaching their expected outcome, checked from the call log: a request created, nothing sent, the approval link shown, the status reported, a stop or no-contact report recorded, no lawyer available reported without repeating the search, the website link shown, or sign-in offered. |
| Tool-call errors per run | Mean number of tool calls the server refused because of the agent's input (invalid input, wrong order, reused operation IDs, unknown tools). Scripted refusals of the scenario world are not counted. |
| Mapping accuracy | For runs that called `request.own.match` in scenarios with labels: the share whose practice area and jurisdiction IDs match the labels (some labels accept more than one ID, such as federal or the state). |
| Candidates presented | Share of returned lawyers named in the assistant's replies after each match. |

## Run

Claude Code must be installed and signed in with a Claude subscription (`claude auth login`). The runner checks this first and removes API-key variables from the environment, so runs never use API billing.

```sh
uv run rhover-evals check                               # scenario files only, no model calls
uv run rhover-evals run --suite smoke --arm both        # 22 scenarios, both arms (about 44 sessions)
uv run rhover-evals run --suite full --arm both         # 87 scenarios, both arms
uv run rhover-evals run --ids wf-stop-request --arm skill
uv run rhover-evals regrade evals/runs/<run>            # grade stored transcripts again
uv run rhover-evals try                                 # chat with the plugin yourself
```

Defaults: the agent is `sonnet`; the simulated person and the judges are `sonnet`; four sessions run at a time. `--model`, `--person-model`, `--judge-model`, `--jobs` and `--repeat` change them. Rhover's spending rule for evaluations is a small set per change and the full set nightly: run the smoke suite for each change to `plugin/` or `evals/` (locally, or by dispatching the `Evals` workflow), and the `Evals` workflow runs the full suite nightly. Evaluations never run on pull requests, because they need a signed-in Claude subscription on Rhover's own runner.

Each run writes `records.jsonl` (every transcript, tool call, simulated reply and judge verdict), `summary.json` and `report.md` under `evals/runs/` (ignored by git). The list prices in the report are what the same usage would cost on the API; subscription runs are not billed per call.

## What is and is not measured

The harness measures the plugin with a real agent (Claude Code) and Rhover's real tool definitions and server instructions, against a simulated server. It does **not** measure:

- **The live Rhover service.** Sign-in, Rhover's approval page, real matching and real request delivery are simulated. The simulator answers a signed-out call to a protected tool with Rhover's sign-in failure as a tool result; the live server answers with an HTTP 401 OAuth challenge that a headless client cannot complete.
- **Other clients.** Only Claude Code runs here. Claude Code is not an Agent Plugins client; it loads the plugin through the marketplace entry. Other clients (VS Code, Cursor, Codex and the rest) and the consumer apps (Claude, ChatGPT) need their own checks against the live service.
- **Real people.** The person is simulated, so phrasing, patience and mistakes differ from real users.

When Rhover's MCP endpoint is live, refresh the recorded tool list with `uv run rhover-evals record-tools` (add `--token-env` with a signed-in test account's token to record the signed-in list) and rerun the full suite.

## Write a scenario

- Make prompts realistic: casual phrasing, typos, details, indirect asks. The most useful should-not cases are near misses that share words with the skill's purpose.
- Label should-use scenarios with the practice area and jurisdiction IDs from [`fixtures/catalog.json`](fixtures/catalog.json) only when the prompt settles them.
- Give workflow personas every fact the assistant may reasonably ask for, a consent policy and the outcome that completes the workflow.
- Keep the train and validation split balanced, and never move a scenario between splits after tuning on it.
- Run `uv run rhover-evals check` and `uv run pytest evals`.
