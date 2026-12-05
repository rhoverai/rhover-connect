"""The mock refuses what Rhover refuses, and never answers outside its document."""

import json
from pathlib import Path

import pytest
from rhover_connect_tools import openapi
from rhover_connect_tools.examples import example_key
from rhover_connect_tools.mock import MockServer, synthesize

REPO = Path(__file__).resolve().parents[2]
API = openapi.load(REPO)


@pytest.fixture
def server():
    return MockServer(API, mode="test")


def call(server, path, body=b"{}", token=None, **headers):
    h = {"Content-Type": "application/json", "Rhover-Contract-Version": "1", **headers}
    auth = [f"Bearer {token}"] if token is not None else []
    return server.answer(path, h, auth, body)


def test_app_routes_admit_only_a_secret_key_of_this_environment(server):
    path = "/v1/app/operations/app.get"
    assert call(server, path, token=example_key("test"))[0] == 200
    status, body, _ = call(server, path, token=example_key("live"))
    assert (status, body["error"]["reason"]) == (403, "key_environment_mismatch")
    status, body, headers = call(server, path, token=example_key("test").replace("_sk_", "_pk_"))
    assert (status, body["error"]["code"]) == (401, "authentication_required")
    assert headers["WWW-Authenticate"] == 'Bearer error="invalid_token"'
    assert call(server, path, token="person-token")[0] == 401
    assert call(server, path)[0] == 401
    status, body, _ = call(server, path, token=example_key("test"), Origin="https://shop.example.test")
    assert (status, body["error"]["reason"]) == (403, "key_browser_origin")


def test_person_routes_refuse_keys(server):
    assert call(server, "/v1/agent/operations/profession.list", token=example_key("test"))[0] == 401
    assert call(server, "/v1/agent/operations/profession.list", token="person-token")[0] == 200


def test_requests_are_validated_against_the_document(server):
    key = example_key("test")
    status, body, _ = call(server, "/v1/app/operations/app.get", b'{"unknown": 1}', token=key)
    assert (status, body["error"]["code"]) == (400, "invalid_input")
    status, body, _ = call(server, "/v1/app/operations/app.get", b"{}", token=key, **{"Rhover-Contract-Version": "2"})
    assert (status, body["error"]["field"]) == (400, "Rhover-Contract-Version")
    status, _, _ = call(server, "/v1/app/operations/app.get", b"[", token=key)
    assert status == 400
    status, _, _ = call(server, "/v1/app/operations/app.get", b"{" + b" " * 40_000 + b"}", token=key)
    assert status == 400
    assert call(server, "/v1/app/operations/nothing.here", token=key)[0] == 400


def test_every_operation_answers_within_its_output_schema(server):
    """Synthesized answers (operations without a handler) validate too."""
    for op in API.operations:
        value = synthesize(op.output_schema, API.document)
        errors = list(server.validator(op, "output").iter_errors(value))
        assert not errors, f"{op.key}: {errors[0].message}"


def test_faults_are_served_in_order(server):
    key = example_key("test")
    with server.lock:
        server.faults["app:app.get"] = __import__("collections").deque(
            [{"status": 503, "body": {"x": 1}, "headers": {"Retry-After": "1"}}, {"drop": True}]
        )
    assert call(server, "/v1/app/operations/app.get", token=key) == (503, {"x": 1}, {"Retry-After": "1"})
    assert call(server, "/v1/app/operations/app.get", token=key) is None
    assert call(server, "/v1/app/operations/app.get", token=key)[0] == 200
    assert [json.loads(r["body"]) for r in server.log] == [{}, {}, {}]
