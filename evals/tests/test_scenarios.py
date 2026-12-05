import json
from collections import Counter
from pathlib import Path

from rhover_evals import FIXTURES
from rhover_evals.scenarios import SKILLS, load, select

REPO = Path(__file__).resolve().parents[2]
CATALOG = json.loads((FIXTURES / "catalog.json").read_text())
AREAS = {s["id"] for s in CATALOG["specialties"] if s["active"]}
PLACES = {j["id"] for j in CATALOG["jurisdictions"]}


def test_plan_sizes():
    scenarios = load()
    assert Counter(s.kind for s in scenarios) == {"should_use": 34, "should_not": 33, "workflow": 20}
    smoke = select(scenarios, "smoke")
    assert len(smoke) == 22
    assert Counter(s.kind for s in smoke) == {"should_use": 8, "should_not": 8, "workflow": 6}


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
