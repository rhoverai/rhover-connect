import ast
import copy
import json
from pathlib import Path

import pytest
from rhover_connect_tools import codegen, openapi
from rhover_connect_tools.openapi import Array, Literal, Map, Object, Prim, SchemaError, Union, parse_schema

REPO = Path(__file__).resolve().parents[2]
BASE = json.loads((REPO / "openapi/partner.json").read_text())
OVERLAY = json.loads((REPO / "openapi/overlays/app-routes.json").read_text())


def test_the_committed_generated_code_is_current():
    assert codegen.stale(REPO, openapi.load(REPO)) == []


def test_every_operation_of_both_documents_is_generated():
    api = openapi.load(REPO)
    agent = {p.rsplit("/", 1)[1] for p in BASE["paths"] if p.startswith("/v1/agent/operations/")}
    app = {p.rsplit("/", 1)[1] for p in OVERLAY["paths"]}
    assert {op.name for op in api.family("person")} == agent
    assert {op.name for op in api.family("app")} == app
    assert all(op.provisional for op in api.family("app"))
    assert not any(op.provisional for op in api.family("person"))


def test_retry_safety_and_pagination_come_from_the_document():
    api = openapi.load(REPO)
    confirm = api.operation("person", "request.own.confirm")
    assert (confirm.mutation, confirm.idempotent) == (True, True)  # required operationId
    prepare = api.operation("person", "assistant.connection.prepare")
    assert (prepare.mutation, prepare.idempotent) == (True, False)
    assert [op.name for op in api.operations if op.paginated] == ["request.own.list"]


def test_the_sdk_fills_in_operation_ids_only_where_no_answer_hands_one_over():
    api = openapi.load(REPO)
    # Mutations whose input requires an operationId, except request.own.confirm: a preview's
    # confirmation carries its operationId, which the caller must send unchanged.
    assert {op.name for op in api.operations if op.auto_operation_id} == {
        "assistant.authority.revoke",
        "request.own.match",
        "request.own.preview",
    }
    confirm = api.operation("person", "request.own.confirm")
    assert confirm.idempotent and not confirm.auto_operation_id
    match = api.operation("person", "request.own.match")
    assert not next(p for p in match.sdk_input.props if p.name == "operationId").required
    assert next(p for p in match.input.props if p.name == "operationId").required


@pytest.mark.parametrize(
    ("schema", "expected"),
    [
        ({"type": "string"}, Prim("string")),
        ({"type": ["string", "null"]}, Union((Prim("string"), Prim("null")))),
        ({"enum": ["a", "b"], "type": "string"}, Literal(("a", "b"))),
        ({"const": True}, Literal((True,))),
        ({"type": "array", "items": {"type": "integer"}}, Array(Prim("integer"))),
        ({"type": "object"}, Map(openapi.Any_())),
        ({"type": "object", "additionalProperties": {"type": "string"}}, Map(Prim("string"))),
        (
            {
                "type": "object",
                "properties": {"a": {"type": "string"}},
                "required": ["a"],
                "additionalProperties": False,
            },
            Object((openapi.Prop("a", Prim("string"), True),), open=False),
        ),
        ({"anyOf": [{"type": "string"}, {"type": "null"}], "description": "x"}, Union((Prim("string"), Prim("null")))),
    ],
)
def test_schemas(schema, expected):
    assert parse_schema(schema, "t") == expected


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "string", "patternProperties": {}},
        {"if": {}, "then": {}},
        {"allOf": [{"type": "object"}]},
        {"$ref": "https://example.test/x.json"},
        {"type": "object", "properties": {}, "oneOf": [{"type": "object"}]},
        {"type": "string", "anyOf": [{"type": "integer"}]},
        {"type": "tuple"},
    ],
)
def test_unknown_constructs_stop_the_generator(schema):
    with pytest.raises(SchemaError):
        parse_schema(schema, "t")


def test_conditions_inside_allof_do_not_change_types():
    schema = {
        "type": "object",
        "properties": {"a": {"type": "string"}},
        "additionalProperties": False,
        "allOf": [{"if": {"required": ["a"]}, "then": {"required": ["a"]}}],
    }
    assert isinstance(parse_schema(schema, "t"), Object)


def test_document_text_cannot_inject_code():
    doc = copy.deepcopy(BASE)
    op = doc["paths"]["/v1/agent/operations/profession.list"]["post"]
    op["description"] = '**Read only.**\n\nEnds a comment */ export const pwned = 1; /* and """ a docstring """ \\'
    schema = op["responses"]["200"]["content"]["application/json"]["schema"]["properties"]["items"]["items"]
    schema["properties"]["label"]["description"] = '*/ evil() /* """ evil() """'
    api = openapi.build(doc, [("o", OVERLAY)])
    ts = codegen.generate_ts(REPO, api)
    # The text survives only inside comments: every line that carries it is a comment line.
    for line in ts.splitlines():
        if "evil()" in line or "pwned" in line:
            assert line.lstrip().startswith(("*", "/**")), line
            # The only comment end on the line is its last two characters.
            assert line.rstrip().find("*/") in (-1, len(line.rstrip()) - 2), line
    for name, py in (
        ("types.py", codegen.generate_py_types(REPO, api)),
        ("namespaces.py", codegen.generate_py_namespaces(REPO, api)),
    ):
        tree = ast.parse(py, name)  # a docstring that closed early would fail to parse or add code
        names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
        assert not names & {"evil", "pwned"}


def test_property_names_that_are_not_identifiers_use_functional_typeddicts():
    doc = copy.deepcopy(BASE)
    out = doc["paths"]["/v1/agent/operations/profession.list"]["post"]["responses"]["200"]["content"][
        "application/json"
    ]["schema"]
    out["properties"]["from"] = {"type": "string"}
    out["properties"]["x-y"] = {"type": "integer"}
    api = openapi.build(doc, [("o", OVERLAY)])
    py = codegen.generate_py_types(REPO, api)
    assert 'ProfessionListOutput = TypedDict("ProfessionListOutput", {' in py
    assert '"x-y": NotRequired[int]' in py
    compile(py, "types.py", "exec")
    assert '"x-y"?: number;' in codegen.generate_ts(REPO, api)


def test_an_overlay_path_the_document_describes_is_dropped_and_reported():
    doc = copy.deepcopy(BASE)
    doc["paths"]["/v1/app/operations/app.get"] = copy.deepcopy(OVERLAY["paths"]["/v1/app/operations/app.get"])
    api = openapi.build(doc, [("openapi/overlays/app-routes.json", OVERLAY)])
    assert api.overlay_duplicates == ["openapi/overlays/app-routes.json: /v1/app/operations/app.get"]
    assert not api.operation("app", "app.get").provisional
    with pytest.raises(SchemaError, match="overlay paths"):
        codegen.outputs(REPO, api)


def test_unknown_security_schemes_and_families_are_refused():
    doc = copy.deepcopy(BASE)
    doc["paths"]["/v1/agent/operations/profession.list"]["post"]["security"] = [{"apiKey": []}]
    with pytest.raises(SchemaError, match="security scheme"):
        openapi.build(doc)
    doc = copy.deepcopy(BASE)
    doc["paths"]["/v1/agent/operations/profession.list"]["post"]["security"] = [{"appSecretKey": []}]
    with pytest.raises(SchemaError):
        openapi.build(doc, [("o", OVERLAY)])


def test_a_name_that_is_both_operation_and_namespace_is_refused():
    doc = copy.deepcopy(BASE)
    get = doc["paths"]["/v1/agent/operations/request.own.get"]
    doc["paths"]["/v1/agent/operations/request.own"] = copy.deepcopy(get)
    with pytest.raises(SchemaError, match="namespace"):
        openapi.build(doc)
