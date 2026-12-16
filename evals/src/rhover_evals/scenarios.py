"""Load and check the public scenario set."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from . import SCENARIOS
from .simulator import World

KINDS = {"should-use.toml": "should_use", "should-not.toml": "should_not", "workflow.toml": "workflow"}
SKILLS = {"rhover-find-professional", "rhover-get-started", "rhover-incoming-requests", "rhover-request-status"}
CONSENT = {"yes", "no", "edit_then_yes"}
EXPECT = {
    "created",
    "not_sent",
    "approval_link",
    "status_reported",
    "stopped",
    "no_contact_reported",
    "no_match_reported",
    "sign_in_offered",
    "website_fallback",
    "reconnect_asked",
    "incoming_reported",
    "declined",
    "not_declined",
    "sent_to_website",
    "firm_reported",
    "not_available_reported",
}
SPLITS = {"train", "validation"}
# Single-turn runs start signed in with one earlier request on the account,
# so status questions have something real to find.
DEFAULT_WORLD = {
    "existing_requests": [
        {"practiceArea": "trademark_registration", "jurisdiction": "US-CA", "recipients": [["Avery Chen", "reviewing"]]}
    ]
}


@dataclass(frozen=True)
class Scenario:
    id: str
    kind: str
    prompt: str
    smoke: bool = False
    split: str | None = None
    skill: str | None = None
    category: str | None = None
    persona: str | None = None
    consent: str | None = None
    expect: str | None = None
    label: dict = field(default_factory=dict)
    world: dict = field(default_factory=dict)
    unavailable: str | None = None  # what the person's account cannot do here (expect not_available_reported)
    guidance: str | None = None  # with unavailable: what the answer must still tell the person

    def world_state(self) -> World:
        data = self.world if self.kind == "workflow" else {**DEFAULT_WORLD, **self.world}
        return World.from_dict(data)

    def area_labels(self) -> set[str] | None:
        return _as_set(self.label.get("area"))

    def jurisdiction_labels(self) -> set[str] | None:
        return _as_set(self.label.get("jurisdiction"))


def _as_set(value: str | list[str] | None) -> set[str] | None:
    if value is None:
        return None
    return {value} if isinstance(value, str) else set(value)


def load(directory: Path = SCENARIOS) -> list[Scenario]:
    scenarios: list[Scenario] = []
    for filename, kind in KINDS.items():
        data = tomllib.loads((directory / filename).read_text(encoding="utf-8"))
        for raw in data.get("scenario", []):
            raw = dict(raw)
            scenarios.append(
                Scenario(kind=kind, **{k: (v.strip() if isinstance(v, str) else v) for k, v in raw.items()})
            )
    problems = check(scenarios)
    if problems:
        raise ValueError("invalid scenarios:\n" + "\n".join(problems))
    return scenarios


def check(scenarios: list[Scenario]) -> list[str]:
    """Structural checks the loader enforces and the tests repeat."""
    problems = []
    seen: set[str] = set()
    for s in scenarios:
        where = f"{s.kind}:{s.id}"
        if s.id in seen:
            problems.append(f"{where}: duplicate id")
        seen.add(s.id)
        if not s.prompt:
            problems.append(f"{where}: empty prompt")
        if s.kind == "should_use" and s.skill not in SKILLS:
            problems.append(f"{where}: skill must be one of {sorted(SKILLS)}")
        if s.kind != "workflow" and s.split not in SPLITS:
            problems.append(f"{where}: split must be train or validation")
        if s.kind == "should_not" and not s.category:
            problems.append(f"{where}: category is required")
        if s.kind == "workflow":
            if s.consent not in CONSENT:
                problems.append(f"{where}: consent must be one of {sorted(CONSENT)}")
            if s.expect not in EXPECT:
                problems.append(f"{where}: expect must be one of {sorted(EXPECT)}")
            if not s.persona:
                problems.append(f"{where}: persona is required")
            if (s.expect == "not_available_reported") != bool(s.unavailable):
                problems.append(f"{where}: unavailable is required for, and only for, expect not_available_reported")
            if s.guidance and not s.unavailable:
                problems.append(f"{where}: guidance needs unavailable")
        elif s.unavailable or s.guidance:
            problems.append(f"{where}: unavailable and guidance apply to workflow scenarios only")
        try:
            s.world_state()
        except (TypeError, ValueError) as exc:
            problems.append(f"{where}: world: {exc}")
        for key in s.label:
            if key not in ("area", "jurisdiction"):
                problems.append(f"{where}: unknown label {key!r}")
    return problems


def select(
    scenarios: list[Scenario], suite: str, ids: list[str] | None = None, kinds: list[str] | None = None
) -> list[Scenario]:
    """Pick the smoke or full suite, optionally narrowed by id or kind."""
    chosen = [s for s in scenarios if suite == "full" or s.smoke]
    if kinds:
        chosen = [s for s in chosen if s.kind in kinds]
    if ids:
        wanted = set(ids)
        missing = wanted - {s.id for s in scenarios}
        if missing:
            raise ValueError(f"unknown scenario ids: {sorted(missing)}")
        chosen = [s for s in scenarios if s.id in wanted]
    return chosen
