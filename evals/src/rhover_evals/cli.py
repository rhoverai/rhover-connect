"""rhover-evals: check scenarios, run evaluations, regrade, try the plugin."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.request
from collections import Counter
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

from . import EVALS_ROOT, FIXTURES
from . import claude as cc
from .grade import grade_run
from .report import check_gates, load_gates, markdown, metrics, run_failures
from .runner import ARMS, RunConfig, run_all
from .scenarios import load, select

# Commands that call a model through Claude Code or reach Rhover's live service. Each runs only when a maintainer
# sets LIVE_ENV to "1", so automated validation (an agent or a script running the repository's checks) cannot
# start one by accident. `check` and the unit tests never need it.
LIVE_ENV = "RHOVER_EVALS_LIVE"
LIVE_COMMANDS = {
    "run": "starts Claude Code sessions that spend a Claude subscription's allowance",
    "regrade": "calls Claude Code for its judges",
    "try": "starts an interactive Claude Code session that calls a model",
    "record-tools": "calls Rhover's live MCP route and rewrites the fixtures",
}


def live_refusal(command: str) -> str | None:
    """Why a command that calls a model or Rhover's live service may not run now, or None when it may."""
    if command not in LIVE_COMMANDS or os.environ.get(LIVE_ENV) == "1":
        return None
    return (
        f"rhover-evals {command} {LIVE_COMMANDS[command]}, so it runs only when {LIVE_ENV}=1 is set "
        "by a maintainer who means to run it (see evals/README.md). Automated validation uses "
        "`rhover-evals check` and the unit tests instead."
    )


def cmd_check(args: argparse.Namespace) -> int:
    scenarios = load()
    counts = Counter(s.kind for s in scenarios)
    smoke = Counter(s.kind for s in scenarios if s.smoke)
    print(f"{len(scenarios)} scenarios: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    print(f"smoke suite {sum(smoke.values())}: " + ", ".join(f"{k} {v}" for k, v in sorted(smoke.items())))
    return 0


def _summarize(records: list[dict], meta: dict, suite: str, gate: bool) -> dict:
    arms = {
        arm: metrics([r for r in records if r["arm"] == arm]) for arm in ARMS if any(r["arm"] == arm for r in records)
    }
    summary = {**meta, "arms": arms, "failures": run_failures(records)}
    if gate and "skill" in arms:
        summary["gates"] = {"failures": check_gates(arms["skill"], load_gates(suite))}
    return summary


def _write(out: Path, records: list[dict], summary: dict) -> None:
    (out / "records.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records))
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    (out / "report.md").write_text(markdown(summary))


def cmd_run(args: argparse.Namespace) -> int:
    scenarios = select(load(), args.suite, args.ids, args.kinds)
    arms = list(ARMS) if args.arm == "both" else [args.arm]
    try:
        env = cc.preflight(args.claude)
    except cc.ClaudeUnavailable as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    started = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    out = (args.out or EVALS_ROOT / "runs" / f"{started}-{args.suite}").resolve()
    out.mkdir(parents=True, exist_ok=True)
    config = RunConfig(
        out=out,
        model=args.model,
        person_model=args.person_model,
        judge_model=args.judge_model,
        max_person_turns=args.max_person_turns,
        timeout=args.timeout,
        claude=args.claude,
    )
    total = len(scenarios) * len(arms) * args.repeat
    print(f"running {total} run(s): {len(scenarios)} scenario(s) x {arms} x {args.repeat} -> {out}", flush=True)
    done = 0

    def progress(record: dict) -> None:
        nonlocal done
        done += 1
        grade = record["grade"]
        flag = "CRASH" if grade.get("crashed") else ("CONSENT!" if grade["consentViolations"] else "ok")
        print(f"[{done}/{total}] {record['arm']:8} {record['scenario']:32} {flag}", flush=True)

    records = run_all(scenarios, arms, args.repeat, args.jobs, config, progress)
    meta = {
        "suite": args.suite,
        "started": started,
        "model": args.model,
        "personModel": args.person_model,
        "judgeModel": args.judge_model,
        "scenarios": len(scenarios),
        "repeat": args.repeat,
        "env": env,
    }
    summary = _summarize(records, meta, args.suite, gate=not args.no_gate)
    _write(out, records, summary)
    failures = summary.get("gates", {}).get("failures", [])
    if args.quiet:
        verdict = "no gates" if "gates" not in summary else ("FAIL" if failures else "PASS")
        print(f"gates: {verdict}; details in {out / 'report.md'}")
        for failure in failures:
            print(f"- {failure}")
    else:
        print(markdown(summary))
    return 1 if failures else 0


def cmd_regrade(args: argparse.Namespace) -> int:
    """Grade stored records again (after a grader change) without rerunning the agent."""
    out = args.out.resolve()
    by_id = {s.id: s for s in load()}
    records = [json.loads(line) for line in (out / "records.jsonl").read_text().splitlines() if line.strip()]
    complete = partial(cc.complete, model=args.judge_model, claude=args.claude)
    for record in records:
        if record["grade"].get("crashed"):
            continue
        record.pop("approvals", None)
        record["grade"] = grade_run(by_id[record["scenario"]], record, lambda p, s: complete(p, s))
    meta = json.loads((out / "summary.json").read_text())
    meta = {k: v for k, v in meta.items() if k not in ("arms", "gates", "failures")} | {"judgeModel": args.judge_model}
    summary = _summarize(records, meta, meta["suite"], gate=not args.no_gate)
    _write(out, records, summary)
    print(markdown(summary))
    return 1 if summary.get("gates", {}).get("failures") else 0


RECORD_PROTOCOL = "2026-07-28"
GUIDE_TOOL = "introduction.guide"


def _mcp_post(url: str, method: str, token: str | None, params: dict | None = None) -> dict:
    meta = {
        "io.modelcontextprotocol/protocolVersion": RECORD_PROTOCOL,
        "io.modelcontextprotocol/clientInfo": {"name": "rhover-evals", "version": "1"},
        "io.modelcontextprotocol/clientCapabilities": {},
    }
    body = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": method, "params": {**(params or {}), "_meta": meta}}
    ).encode()
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": RECORD_PROTOCOL,
        "Mcp-Method": method,
    }
    if method == "tools/call":
        # This protocol names the tool in a header as well as in the body; Rhover refuses a call without it.
        headers["Mcp-Name"] = (params or {})["name"]
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=30) as response:  # noqa: S310 (operator-supplied MCP URL)
        return json.loads(response.read())


def cmd_record_tools(args: argparse.Namespace) -> int:
    """Refresh fixtures/tools.json and fixtures/guide.json from Rhover's public MCP route.

    The route lists the same tools with and without sign-in, so the anonymous
    list is the whole list; a token only confirms that. The guide is the one
    tool that answers without sign-in, and its answer is recorded as returned.
    """
    token = os.environ.get(args.token_env) if args.token_env else None
    if args.token_env and not token:
        print(f"error: ${args.token_env} is empty", file=sys.stderr)
        return 2
    discover = _mcp_post(args.url, "server/discover", None)["result"]
    anonymous = _mcp_post(args.url, "tools/list", None)["result"]["tools"]
    signed_in = _mcp_post(args.url, "tools/list", token)["result"]["tools"] if token else None
    guide = _mcp_post(args.url, "tools/call", None, {"name": GUIDE_TOOL, "arguments": {}})["result"]
    if guide.get("isError") or not isinstance(guide.get("structuredContent"), dict):
        print(f"error: {GUIDE_TOOL} did not answer without sign-in", file=sys.stderr)
        return 1
    recorded = datetime.now(UTC).strftime("%Y-%m-%d")
    fixture = {
        "recorded": recorded,
        "source": "Rhover MCP server, public route: server/discover and tools/list",
        "protocolVersion": RECORD_PROTOCOL,
        "instructions": discover["instructions"],
        "anonymousTools": [t["name"] for t in anonymous],
        "tools": signed_in if signed_in is not None else anonymous,
    }
    _write_fixture("tools.json", fixture)
    _write_fixture(
        "guide.json",
        {"recorded": recorded, "source": f"{GUIDE_TOOL} result, public route", "result": guide["structuredContent"]},
    )
    print(f"recorded {len(anonymous)} anonymous tool(s)" + (f", {len(signed_in)} signed-in" if signed_in else ""))
    return 0


def _canonical(value: object) -> object:
    """Objects with their keys sorted and lists in their own order, at every depth."""
    if isinstance(value, dict):
        return {key: _canonical(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [_canonical(item) for item in value]
    return value


def _write_fixture(name: str, data: dict) -> None:
    """Write one fixture: its own fields in their order, and what Rhover returned with sorted keys.

    A server may serialize an object's keys in any order. Sorting them keeps a new recording equal to the
    last one, byte for byte, unless the content changed. Lists, such as the tool list, keep Rhover's order.
    """
    shaped = {key: _canonical(value) for key, value in data.items()}
    (FIXTURES / name).write_text(json.dumps(shaped, indent=1, ensure_ascii=False) + "\n")


def cmd_try(args: argparse.Namespace) -> int:
    """Chat with the plugin in Claude Code against the simulator (no Rhover account needed)."""
    import tempfile

    from .simulator import Simulator, SimulatorServer, World

    try:
        cc.preflight(args.claude)
    except cc.ClaudeUnavailable as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    world = World.from_dict(json.loads(args.world.read_text()) if args.world else None)
    with tempfile.TemporaryDirectory(prefix="rhover-try-") as scratch:
        log = Path(scratch) / "server.jsonl"
        with SimulatorServer(Simulator(world, log)) as server:
            plugin = cc.build_plugin(Path(scratch) / "plugin", server.url, with_skills=not args.no_skills)
            print(f"simulated Rhover MCP at {server.url}; every call is logged to {log}", flush=True)
            return cc.interactive(plugin, Path(scratch) / "work", args.model, claude=args.claude)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="rhover-evals", description=__doc__)
    parser.add_argument("--claude", default="claude", help="Claude Code executable")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("check", help="validate the scenario files (no model calls)")

    run = sub.add_parser("run", help=f"run scenarios with Claude Code and grade them (needs {LIVE_ENV}=1)")
    run.add_argument("--suite", choices=("smoke", "full"), default="smoke")
    run.add_argument(
        "--arm", choices=(*ARMS, "both"), default="skill", help="skill: with the plugin's skills; baseline: MCP only"
    )
    run.add_argument("--repeat", type=int, default=1)
    run.add_argument("--jobs", type=int, default=4)
    run.add_argument("--model", default="sonnet", help="agent model alias or ID")
    run.add_argument("--person-model", default="sonnet", help="model for the simulated person")
    run.add_argument("--judge-model", default="sonnet", help="model for the judges")
    run.add_argument("--max-person-turns", type=int, default=8)
    run.add_argument("--timeout", type=int, default=420, help="seconds per agent turn")
    run.add_argument("--out", type=Path, help="output directory (default evals/runs/<time>-<suite>)")
    run.add_argument("--ids", nargs="+", help="only these scenario ids")
    run.add_argument("--kinds", nargs="+", choices=("should_use", "should_not", "workflow"))
    run.add_argument("--no-gate", action="store_true", help="report without failing on gates")
    run.add_argument("--quiet", action="store_true", help="print only the gate verdict (for public CI logs)")

    regrade = sub.add_parser("regrade", help=f"grade a finished run again with the judges (needs {LIVE_ENV}=1)")
    regrade.add_argument("out", type=Path)
    regrade.add_argument("--judge-model", default="sonnet")
    regrade.add_argument("--no-gate", action="store_true")

    try_cmd = sub.add_parser(
        "try", help=f"chat with the plugin in Claude Code against the simulator (needs {LIVE_ENV}=1)"
    )
    try_cmd.add_argument("--model", help="agent model alias or ID (default: Claude Code's)")
    try_cmd.add_argument("--world", type=Path, help="JSON file with simulator World fields")
    try_cmd.add_argument("--no-skills", action="store_true", help="load only the MCP server (the baseline)")

    record = sub.add_parser(
        "record-tools",
        help=f"refresh fixtures/tools.json and guide.json from Rhover's public route (needs {LIVE_ENV}=1)",
    )
    record.add_argument("--url", default="https://mcp.rhover.ai/mcp/directory")
    record.add_argument("--token-env", help="environment variable holding a signed-in bearer token")

    args = parser.parse_args(argv)
    refusal = live_refusal(args.command)
    if refusal:
        print(f"error: {refusal}", file=sys.stderr)
        return 2
    handlers = {
        "check": cmd_check,
        "run": cmd_run,
        "regrade": cmd_regrade,
        "record-tools": cmd_record_tools,
        "try": cmd_try,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    sys.exit(main())
