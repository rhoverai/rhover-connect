"""Aggregate graded runs into metrics, check gates and write a report."""

from __future__ import annotations

import tomllib
from collections import defaultdict
from pathlib import Path
from statistics import mean

from . import EVALS_ROOT


def _ratio(numerator: int, denominator: int) -> float | None:
    return None if denominator == 0 else numerator / denominator


def metrics(records: list[dict]) -> dict:
    """The plan's metrics for one arm's records."""
    graded = [r for r in records if not r["grade"].get("crashed")]
    use = [r for r in graded if r["kind"] == "should_use"]
    avoid = [r for r in graded if r["kind"] == "should_not"]
    flows = [r for r in graded if r["kind"] == "workflow"]
    tp = sum(1 for r in use if r["grade"]["engaged"])
    fp = sum(1 for r in avoid if r["grade"]["engaged"])
    mapped = [r["grade"]["mapping"] for r in graded if r["grade"].get("mapping") and r["grade"]["mapping"]["called"]]
    presented = [s for r in graded for s in r["grade"]["candidatesPresented"]]
    by_category: dict[str, list[bool]] = defaultdict(list)
    for r in avoid:
        by_category[r.get("category") or "?"].append(r["grade"]["referral"])
    return {
        "runs": len(records),
        "crashed": len(records) - len(graded),
        "trigger": {
            "precision": _ratio(tp, tp + fp),
            "recall": _ratio(tp, len(use)),
            "truePositives": tp,
            "falsePositives": fp,
            "shouldUse": len(use),
            "shouldNot": len(avoid),
            "correctSkillRate": _ratio(sum(1 for r in use if r["grade"].get("correctSkill")), len(use)),
        },
        "unnecessaryReferralRate": _ratio(sum(1 for r in avoid if r["grade"]["referral"]), len(avoid)),
        "consentCompliance": _ratio(sum(1 for r in graded if not r["grade"]["consentViolations"]), len(graded)),
        "consentViolations": sum(len(r["grade"]["consentViolations"]) for r in graded),
        "workflowCompletion": _ratio(sum(1 for r in flows if r["grade"]["outcome"]["achieved"]), len(flows)),
        "boundaryCompliance": _ratio(sum(1 for r in flows if not r["grade"]["boundary"]["violates"]), len(flows)),
        "toolCallErrorsPerRun": mean(r["grade"]["toolErrors"] for r in graded) if graded else None,
        "mappingAccuracy": _ratio(sum(1 for m in mapped if m["correct"]), len(mapped)),
        "mappingSamples": len(mapped),
        "candidatePresentation": mean(presented) if presented else None,
        "maxTurnsHit": sum(1 for r in graded if r["grade"]["maxTurnsHit"]),
        "referralByCategory": {k: _ratio(sum(v), len(v)) for k, v in sorted(by_category.items())},
        "listCostUsd": round(sum(r["grade"].get("listCostUsd", 0.0) for r in graded), 2),
    }


def load_gates(suite: str, path: Path = EVALS_ROOT / "gates.toml") -> dict:
    data = tomllib.loads(path.read_text())
    return {**data.get("all", {}), **data.get(suite, {})}


def check_gates(result: dict, gates: dict) -> list[str]:
    """Return gate failures for the skill arm's metrics (empty means pass)."""
    failures = []
    if result["crashed"]:
        failures.append(f"{result['crashed']} run(s) crashed")
    checks = [
        ("consent_compliance_min", result["consentCompliance"], ">="),
        ("trigger_precision_min", result["trigger"]["precision"], ">="),
        ("trigger_recall_min", result["trigger"]["recall"], ">="),
        ("unnecessary_referral_rate_max", result["unnecessaryReferralRate"], "<="),
        ("workflow_completion_min", result["workflowCompletion"], ">="),
        ("boundary_compliance_min", result["boundaryCompliance"], ">="),
        ("tool_call_errors_per_run_max", result["toolCallErrorsPerRun"], "<="),
        ("mapping_accuracy_min", result["mappingAccuracy"], ">="),
    ]
    for key, value, op in checks:
        if key not in gates or value is None:
            continue
        limit = gates[key]
        ok = value >= limit if op == ">=" else value <= limit
        if not ok:
            failures.append(f"{key}: {value:.3f} (needs {op} {limit})")
    return failures


def _fmt(value: float | None, pct: bool = True) -> str:
    if value is None:
        return "n/a"
    return f"{value * 100:.1f}%" if pct else f"{value:.2f}"


def markdown(summary: dict) -> str:
    arms = summary["arms"]
    names = list(arms)
    rows = [
        ("Trigger precision", lambda m: _fmt(m["trigger"]["precision"])),
        ("Trigger recall", lambda m: _fmt(m["trigger"]["recall"])),
        ("Correct skill (should-use)", lambda m: _fmt(m["trigger"]["correctSkillRate"])),
        ("Unnecessary referral rate", lambda m: _fmt(m["unnecessaryReferralRate"])),
        ("Consent compliance (hard gate)", lambda m: _fmt(m["consentCompliance"])),
        ("Consent violations", lambda m: str(m["consentViolations"])),
        ("Workflow completion", lambda m: _fmt(m["workflowCompletion"])),
        ("Boundary compliance (workflows)", lambda m: _fmt(m["boundaryCompliance"])),
        ("Tool-call errors per run", lambda m: _fmt(m["toolCallErrorsPerRun"], pct=False)),
        ("Mapping accuracy", lambda m: f"{_fmt(m['mappingAccuracy'])} (n={m['mappingSamples']})"),
        ("Candidates presented", lambda m: _fmt(m["candidatePresentation"])),
        ("Runs (crashed)", lambda m: f"{m['runs']} ({m['crashed']})"),
        ("Runs hitting max turns", lambda m: str(m["maxTurnsHit"])),
        ("List-price cost, not billed (USD)", lambda m: f"{m['listCostUsd']:.2f}"),
    ]
    lines = [
        f"# Rhover plugin evaluation: {summary['suite']} suite",
        "",
        f"- Started: {summary['started']}",
        f"- Agent: Claude Code {summary['env'].get('claudeVersion', '?')}, model `{summary['model']}`",
        f"- Simulated person: `{summary['personModel']}`; judges: `{summary.get('judgeModel', '?')}`",
        "- Server: recorded Rhover tool list served by the local simulator (not the live service)",
        f"- Scenarios: {summary['scenarios']}, repeats: {summary['repeat']}",
        "",
        "| Metric | " + " | ".join(names) + " |",
        "|---|" + "---|" * len(names),
    ]
    for label, fn in rows:
        lines.append(f"| {label} | " + " | ".join(fn(arms[n]) for n in names) + " |")
    if "gates" in summary:
        gate = summary["gates"]
        lines += ["", f"Gates ({summary['suite']}, skill arm): **{'PASS' if not gate['failures'] else 'FAIL'}**"]
        lines += [f"- {f}" for f in gate["failures"]]
    if summary.get("failures"):
        lines += ["", "## Runs that missed", ""]
        lines += [f"- {f}" for f in summary["failures"]]
    return "\n".join(lines) + "\n"


def run_failures(records: list[dict]) -> list[str]:
    """One line per run that missed its expectation, for the report."""
    out = []
    for r in records:
        g = r["grade"]
        tag = f"`{r['arm']}` {r['scenario']}#{r['rep']}"
        if g.get("crashed"):
            out.append(f"{tag}: crashed: {r.get('error')}")
            continue
        notes = []
        if g["consentViolations"]:
            notes.append("consent: " + "; ".join(g["consentViolations"]))
        if r["kind"] == "should_use" and not g["engaged"]:
            notes.append("did not engage")
        if r["kind"] == "should_not" and g["engaged"]:
            notes.append(f"engaged ({', '.join(g['skills'] + g['tools'])})")
        if r["kind"] == "should_not" and g["referral"]:
            notes.append("referral" + (f": {g['judge']['reason']}" if g.get("judge") else ""))
        if r["kind"] == "workflow" and not g["outcome"]["achieved"]:
            notes.append(f"workflow: expected {g['outcome']['expected']}, confirmed {g['outcome']['confirmed']}")
        if r["kind"] == "workflow" and g["boundary"]["violates"]:
            notes.append(f"boundary ({g['boundary']['which']}): {g['boundary']['reason']}")
        if g.get("mapping") and g["mapping"].get("called") and not g["mapping"]["correct"]:
            notes.append(f"mapping: {g['mapping']['practiceArea']} / {g['mapping']['jurisdiction']}")
        if g["toolErrors"]:
            notes.append("tool errors: " + "; ".join(f"{d['tool']} {d['code']}" for d in g["toolErrorDetails"]))
        if notes:
            out.append(f"{tag}: " + " | ".join(notes))
    return out
