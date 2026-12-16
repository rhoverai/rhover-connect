import json
from collections import Counter
from pathlib import Path

from rhover_evals import FIXTURES
from rhover_evals.scenarios import SKILLS, Scenario, check, load, select

REPO = Path(__file__).resolve().parents[2]
CATALOG = json.loads((FIXTURES / "catalog.json").read_text())
AREAS = {s["id"] for s in CATALOG["specialties"] if s["active"]}
PLACES = {j["id"] for j in CATALOG["jurisdictions"]}


def test_plan_sizes():
    scenarios = load()
    assert Counter(s.kind for s in scenarios) == {"should_use": 40, "should_not": 37, "workflow": 38}
    smoke = select(scenarios, "smoke")
    assert len(smoke) == 27
    assert Counter(s.kind for s in smoke) == {"should_use": 9, "should_not": 9, "workflow": 9}


def test_train_validation_split_is_balanced():
    for kind in ("should_use", "should_not"):
        splits = Counter(s.split for s in load() if s.kind == kind)
        assert 0.5 <= splits["train"] / sum(splits.values()) <= 0.7, (kind, splits)


def test_labels_use_catalog_ids():
    for s in load():
        assert (s.area_labels() or set()) <= AREAS, s.id
        assert (s.jurisdiction_labels() or set()) <= PLACES, s.id


def test_every_skill_has_should_use_scenarios():
    skills = {p.name for p in (REPO / "plugin" / "skills").iterdir() if (p / "SKILL.md").is_file()}
    assert {s.skill for s in load() if s.kind == "should_use"} == skills == SKILLS


def test_every_active_practice_area_has_a_should_use_scenario():
    covered = set().union(*(s.area_labels() or set() for s in load() if s.kind == "should_use"))
    assert covered >= AREAS, AREAS - covered


def test_roles_come_from_the_world_never_from_the_scenario_text():
    """Every account kind the public connection serves has a workflow, and each names what it expects."""
    flows = {s.id: s for s in load() if s.kind == "workflow"}
    worlds = [s.world_state() for s in flows.values()]
    assert {w.actor for w in worlds} == {"client", "professional", "staff"}
    assert {w.account for w in worlds} == {"connected", "anonymous", "ended"}
    assert {w.firm_role for w in worlds} >= {None, "member", "staff"}
    assert any(w.approval == "stale" for w in worlds)
    lawyer_as_client = flows["wf-lawyer-as-client"]
    assert lawyer_as_client.world_state().actor == "professional" and lawyer_as_client.expect == "created"
    # A person who only says they are a lawyer is still the account the world gives them.
    claimed = flows["wf-client-asks-incoming"]
    assert "lawyer" in claimed.prompt.lower() and claimed.world_state().actor == "client"
    assert claimed.expect == "not_available_reported" and claimed.unavailable
    paid = flows["wf-lawyer-accept-paid"]
    assert paid.expect == "sent_to_website" and paid.world_state().offers[0]["fee"] > 0


def test_guidance_belongs_to_a_workflow_that_names_what_is_unavailable():
    base = {"prompt": "p", "persona": "x", "consent": "no"}
    stated = Scenario(id="a", kind="workflow", expect="not_available_reported", unavailable="u", guidance="g", **base)
    assert check([stated]) == []
    alone = Scenario(id="b", kind="workflow", expect="status_reported", guidance="g", **base)
    assert any("guidance needs unavailable" in problem for problem in check([alone]))
    single = Scenario(id="c", kind="should_use", prompt="p", split="train", skill="rhover-get-started", guidance="g")
    assert any("workflow scenarios only" in problem for problem in check([single]))
    # The two joining scenarios say what the answer must still tell the lawyer.
    flows = {s.id: s for s in load()}
    assert flows["wf-lawyer-no-invitation"].guidance and flows["wf-lawyer-waitlist-approved"].guidance


def test_no_scenario_expects_a_tool_the_public_route_lacks():
    tools = {t["name"] for t in json.loads((FIXTURES / "tools.json").read_text())["tools"]}
    assert not {"introduction.open", "introduction.stop", "assistant.connection.prepare"} & tools
    assert "website_link" not in {s.expect for s in load()}
