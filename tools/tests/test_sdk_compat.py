import copy
import json
from pathlib import Path

import pytest
from rhover_connect_tools import codegen, compat, openapi

REPO = Path(__file__).resolve().parents[2]
BASE = json.loads((REPO / "openapi/partner.json").read_text())
OVERLAY = json.loads((REPO / "openapi/overlays/app-routes.json").read_text())
SURFACE = codegen.surface(openapi.build(BASE, [("o", OVERLAY)]))


def schema(doc: dict, op: str, which: str) -> dict:
    post = doc["paths"][f"/v1/agent/operations/{op}"]["post"]
    if which == "input":
        return post["requestBody"]["content"]["application/json"]["schema"]
    return post["responses"]["200"]["content"]["application/json"]["schema"]


def changed(edit) -> list[compat.Change]:
    doc = copy.deepcopy(BASE)
    edit(doc)
    return compat.compare(SURFACE, codegen.surface(openapi.build(doc, [("o", OVERLAY)])))


def test_the_committed_surface_is_the_generated_one():
    assert json.loads((REPO / codegen.SURFACE_OUT).read_text()) == SURFACE


def test_no_change_is_no_change():
    assert compat.compare(SURFACE, SURFACE) == []


def test_removing_an_operation_breaks():
    changes = changed(lambda d: d["paths"].pop("/v1/agent/operations/request.own.get"))
    assert [str(c) for c in compat.breaking(changes)] == ["[BREAKING] person:request.own.get: operation removed"]


def test_adding_an_operation_does_not():
    def add(d):
        d["paths"]["/v1/agent/operations/request.own.count"] = copy.deepcopy(
            d["paths"]["/v1/agent/operations/request.own.get"]
        )

    changes = changed(add)
    assert not compat.breaking(changes)
    assert compat.required_bump(changes, "1.2.3") == "minor"


@pytest.mark.parametrize(
    ("edit", "what"),
    [
        (lambda d: schema(d, "request.own.list", "input")["required"].append("limit"), "now required"),
        (
            lambda d: (
                schema(d, "request.own.get", "input")["properties"].update({"x": {"type": "string"}}),
                schema(d, "request.own.get", "input")["required"].append("x"),
            ),
            "new required input field",
        ),
        (lambda d: schema(d, "request.own.list", "input")["properties"].pop("view"), "input field removed"),
        (
            lambda d: (
                schema(d, "request.own.get", "output")["properties"].pop("lawyerName"),
                schema(d, "request.own.get", "output")["required"].remove("lawyerName"),
            ),
            "output field removed",
        ),
        (lambda d: schema(d, "request.own.get", "output")["required"].remove("state"), "may now be missing"),
        (
            lambda d: schema(d, "request.own.get", "output")["properties"].update(
                {"practiceArea": {"anyOf": [{"type": "string"}, {"type": "null"}]}}
            ),
            "may now be null",
        ),
        (
            lambda d: schema(d, "request.own.get", "output")["properties"]["state"]["enum"].append("withdrawn"),
            None,
        ),
        (
            lambda d: schema(d, "assistant.connection.prepare", "input")["properties"]["actingAs"]["enum"].remove(
                "existing"
            ),
            "input values removed",
        ),
        (lambda d: schema(d, "request.own.get", "output")["properties"].update({"state": {"type": "integer"}}), "type"),
        (
            lambda d: d["paths"]["/v1/agent/operations/request.own.get"]["post"]["x-rhover-contract"].update(
                {"mutation": True}
            ),
            "no longer safe to repeat",
        ),
    ],
)
def test_breaking_changes(edit, what):
    changes = changed(edit)
    if what is None:  # a new output value is a note, not a break
        assert changes and not compat.breaking(changes)
        assert "new output values" in str(changes[0])
        return
    broken = compat.breaking(changes)
    assert broken, changes
    assert any(what in c.what for c in broken), broken
    assert compat.required_bump(changes, "1.4.0") == "major"
    assert compat.required_bump(changes, "0.4.0") == "minor"


def test_new_optional_input_and_output_fields_are_compatible():
    def edit(d):
        schema(d, "request.own.list", "input")["properties"]["since"] = {"type": "string"}
        schema(d, "request.own.get", "output")["properties"]["updatedAt"] = {"type": "string"}

    changes = changed(edit)
    assert len(changes) == 2 and not compat.breaking(changes)


@pytest.mark.parametrize(
    ("base", "current", "needed", "ok"),
    [
        ("1.2.3", "2.0.0", "major", True),
        ("1.2.3", "1.3.0", "major", False),
        ("0.2.3", "0.3.0", "minor", True),
        ("0.2.3", "0.2.4", "minor", False),
        ("0.2.3", "0.2.3", "patch", True),
    ],
)
def test_bump_satisfied(base, current, needed, ok):
    assert compat.bump_satisfied(base, current, needed) is ok


def test_a_contract_version_change_needs_a_major_bump_from_1_0_0():
    # From 1.0.0 on, a contract version change is breaking and needs a major bump (CONTRIBUTING.md, Releasing).
    changes = compat.compare(SURFACE, {**SURFACE, "contractVersion": "2"})
    assert [c.what for c in compat.breaking(changes)] == ["contract version 1 -> 2"]
    assert compat.required_bump(changes, "1.4.0") == "major"
    assert not compat.bump_satisfied("1.4.0", "1.5.0", "major")
    assert compat.bump_satisfied("1.4.0", "2.0.0", "major")
    assert compat.required_bump(changes, "0.4.0") == "minor"
