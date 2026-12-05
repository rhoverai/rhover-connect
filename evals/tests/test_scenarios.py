import json
from collections import Counter

from rhover_connect_tools.validate import parse_skill
from rhover_evals import FIXTURES, REPO_ROOT
from rhover_evals.scenarios import load, select

CATALOG = json.loads((FIXTURES / "catalog.json").read_text())
AREAS = {s["id"] for s in CATALOG["specialties"] if s["active"]}
PLACES = {j["id"] for j in CATALOG["jurisdictions"]}

# How each active practice area is named in the find-professional skill's
# description. When Rhover adds a practice area and the catalog fixture is
# recorded again, this test fails until the description covers it.
COVERAGE = {
    "trademark_registration": "registering a trademark",
    "trademark_disputes": "trademark dispute",
}


def test_plan_sizes():
    scenarios = load()
    assert Counter(s.kind for s in scenarios) == {"should_use": 30, "should_not": 30, "workflow": 20}
    smoke = select(scenarios, "smoke")
    assert len(smoke) == 20
    assert Counter(s.kind for s in smoke) == {"should_use": 7, "should_not": 7, "workflow": 6}


def test_train_validation_split_is_balanced():
    for kind in ("should_use", "should_not"):
        splits = Counter(s.split for s in load() if s.kind == kind)
        assert 0.5 <= splits["train"] / sum(splits.values()) <= 0.7, (kind, splits)


def test_labels_use_catalog_ids():
    for s in load():
        assert (s.area_labels() or set()) <= AREAS, s.id
        assert (s.jurisdiction_labels() or set()) <= PLACES, s.id


def test_both_skills_have_should_use_scenarios():
    assert {s.skill for s in load() if s.kind == "should_use"} == {"rhover-find-professional", "rhover-request-status"}


def test_skill_description_covers_every_active_practice_area():
    front, _, _ = parse_skill(REPO_ROOT / "plugin" / "skills" / "rhover-find-professional" / "SKILL.md")
    description = front["description"].lower()
    assert set(COVERAGE) == AREAS
    for area, phrase in COVERAGE.items():
        assert phrase in description, area
