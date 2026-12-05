"""Scenario evaluations for the Rhover agent plugin."""

from pathlib import Path

PACKAGE_ROOT = Path(__file__).resolve().parent
EVALS_ROOT = PACKAGE_ROOT.parents[1]
REPO_ROOT = EVALS_ROOT.parent
FIXTURES = EVALS_ROOT / "fixtures"
SCENARIOS = EVALS_ROOT / "scenarios"
