import json
import time
from typing import Any

import httpx
import pytest
import rhover
from conftest import Mock, failure, make_key
from rhover import (
    APIError,
    AuthenticationRequiredError,
    ConfigurationError,
    DeniedError,
    HumanActionRequiredError,
    InvalidInputError,
    OperationConflictError,
    RateLimitedError,
    Rhover,
    RhoverConnectionError,
    RhoverForPerson,
    RhoverTimeoutError,
    UnavailableError,
    UnexpectedResponseError,
)
from rhover._generated.operations import APP_OPERATIONS


def app(mock: Mock, **options: Any) -> Rhover:
    return Rhover(make_key("test"), base_url=mock.url, **options)


def person(mock: Mock, **options: Any) -> RhoverForPerson:
    return RhoverForPerson("person-token", base_url=mock.url, **options)


# -- app routes -------------------------------------------------------------


def test_reads_the_app_and_the_catalog(mock: Mock) -> None:
    with app(mock) as client:
        me = client.app.get()
        assert (me["status"], me["mode"], me["professions"]) == ("active", "test", ["lawyer"])
        assert [p["id"] for p in client.profession.list()["items"]] == ["lawyer"]
        assert client.specialty.list()["items"]
        assert client.jurisdiction.list({"profession": "lawyer"})["profession"] == "lawyer"
        assert client.introduction.fee.list()["items"][0]["currency"] == "USD"
        assert client.call("app.get", {}) == me


def test_creates_a_handoff_for_the_person_to_open(mock: Mock) -> None:
    with app(mock) as client:
        handoff = client.handoff.create({"practiceArea": "trademark_registration", "jurisdiction": "US-CA"})
        assert handoff["handoffId"].startswith("hof_") and len(handoff["handoffId"]) == 47
        assert handoff["url"] == f"{mock.url}/start/{handoff['handoffId']}"
        assert handoff["expiresAt"].endswith("Z")
        assert client.handoff.create()["handoffId"] != handoff["handoffId"]
        assert APP_OPERATIONS["handoff.create"].provisional is True
        with pytest.raises(InvalidInputError) as caught:
            client.handoff.create({"practiceArea": "astrology"})
        assert (caught.value.reason, caught.value.field) == ("practice_area_unavailable", "practiceArea")
    sent = [r for r in mock.requests if r["path"] == "/v1/app/operations/handoff.create"]
    assert json.loads(sent[0]["body"]) == {"practiceArea": "trademark_registration", "jurisdiction": "US-CA"}
    assert "origin" not in sent[0]["headers"]


def test_sends_the_key_the_contract_version_and_no_origin(mock: Mock) -> None:
    key = make_key("test")
    Rhover(key, base_url=mock.url).app.get()
    [sent] = mock.requests
    assert sent["path"] == "/v1/app/operations/app.get"
    assert sent["headers"]["authorization"] == f"Bearer {key}"
    assert sent["headers"]["rhover-contract-version"] == rhover.CONTRACT_VERSION
    assert sent["headers"]["user-agent"].startswith(f"rhover-python/{rhover.__version__} ")
    assert "origin" not in sent["headers"]
    assert json.loads(sent["body"]) == {}


def test_failures_become_typed_errors(mock: Mock) -> None:
    client = app(mock)
    with pytest.raises(InvalidInputError) as info:
        client.specialty.list({"profession": "doctor"})
    error = info.value
    assert isinstance(error, APIError)
    assert (error.status, error.code, error.reason, error.field) == (
        400,
        "invalid_input",
        "profession_unavailable",
        "profession",
    )
    assert error.operation == "specialty.list"
    assert "specialty.list: invalid_input (profession_unavailable)" in str(error)
    with pytest.raises(InvalidInputError) as other:
        client.app.get({"appId": "00000000-0000-4000-8000-000000000000"})
    assert other.value.reason == "app_not_found"


def test_a_key_of_the_other_environment_is_refused(mock: Mock) -> None:
    with pytest.raises(DeniedError) as info:
        Rhover(make_key("live"), base_url=mock.url).app.get()
    assert (info.value.status, info.value.reason) == (403, "key_environment_mismatch")


def test_unknown_operations_and_large_bodies_are_refused_before_sending(mock: Mock) -> None:
    client = app(mock)
    with pytest.raises(ConfigurationError):
        client.call("request.own.list", {})  # type: ignore[call-overload]
    with pytest.raises(InvalidInputError) as info:
        client.specialty.list({"profession": "x" * 40_000})
    assert (info.value.status, info.value.reason) == (None, "request_too_large")
    assert mock.requests == []


# -- retries ----------------------------------------------------------------


def test_rate_limited_is_waited_out_and_repeated_identically(mock: Mock) -> None:
    mock.fault(
        "app",
        "app.get",
        {"status": 429, "body": failure("rate_limited", reason="app_rate_limited"), "headers": {"Retry-After": "0"}},
    )
    assert app(mock).app.get()["status"] == "active"
    first, second = mock.requests
    assert first["body"] == second["body"]


def test_retry_after_seconds_from_the_body(mock: Mock) -> None:
    mock.fault("app", "profession.list", {"status": 429, "body": failure("rate_limited", retryAfterSeconds=1)})
    started = time.monotonic()
    app(mock).profession.list()
    assert time.monotonic() - started >= 0.95


def test_a_long_wait_goes_back_to_the_caller(mock: Mock) -> None:
    mock.fault("app", "app.get", {"status": 429, "body": failure("rate_limited", retryAfterSeconds=600)})
    with pytest.raises(RateLimitedError) as info:
        app(mock).app.get()
    assert info.value.retry_after_seconds == 600
    assert len(mock.requests) == 1


def test_a_lost_answer_of_a_read_is_retried(mock: Mock) -> None:
    mock.fault("app", "app.get", {"drop": True})
    assert app(mock).app.get()["status"] == "active"
    assert len(mock.requests) == 2


def test_a_mutation_without_operation_id_is_never_repeated(mock: Mock) -> None:
    mock.fault("person", "assistant.connection.prepare", {"drop": True})
    with pytest.raises(RhoverConnectionError):
        person(mock).assistant.connection.prepare({"actingAs": "client"})
    assert len(mock.requests) == 1


def test_an_uncertain_confirm_is_repeated_with_the_identical_body(mock: Mock) -> None:
    payload: dict[str, Any] = {
        "operationId": rhover.new_operation_id(),
        "preparation": "prep",
        "digest": "a" * 64,
        "confirmed": True,
    }
    mock.fault("person", "request.own.confirm", {"status": 500, "body": failure("uncertain")})
    out = person(mock).request.own.confirm(payload)  # type: ignore[arg-type]
    assert out["outcome"] == "stopped"
    first, second = mock.requests
    assert first["body"] == second["body"]
    assert json.loads(second["body"]) == payload


def test_unavailable_without_retry_after_and_max_retries(mock: Mock) -> None:
    mock.fault("app", "introduction.fee.list", {"status": 503, "body": failure("unavailable")})
    with pytest.raises(UnavailableError):
        app(mock).introduction.fee.list()
    assert len(mock.requests) == 1
    mock.server.reset()
    busy = {"status": 503, "body": failure("unavailable"), "headers": {"Retry-After": "0"}}
    mock.fault("app", "app.get", busy, busy, busy)
    with pytest.raises(UnavailableError):
        app(mock, max_retries=1).app.get()
    assert len(mock.requests) == 2


def test_a_gateway_page_is_an_unexpected_response(mock: Mock) -> None:
    page = {"status": 502, "body": "<html>Bad gateway</html>"}
    mock.fault("app", "app.get", page, page, page)
    with pytest.raises(UnexpectedResponseError) as info:
        app(mock).app.get()
    assert (info.value.status, info.value.code) == (502, None)
    assert len(mock.requests) == 3


def test_timeouts(mock: Mock) -> None:
    def hang(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("no answer", request=request)

    client = Rhover(
        make_key("test"),
        base_url=mock.url,
        max_retries=0,
        http_client=httpx.Client(transport=httpx.MockTransport(hang)),
    )
    with pytest.raises(RhoverTimeoutError):
        client.app.get()


# -- a partner app acting for a person -----------------------------------------


def test_pagination(mock: Mock) -> None:
    items = list(person(mock).paginate("request.own.list", {"limit": 5}))
    assert len(items) == 12
    assert len({i["requestId"] for i in items}) == 12
    assert [json.loads(r["body"]) for r in mock.requests] == [
        {"limit": 5},
        {"limit": 5, "cursor": "c5"},
        {"limit": 5, "cursor": "c10"},
    ]


def test_token_functions_are_called_for_every_request(mock: Mock) -> None:
    calls = iter(range(1, 10))
    client = RhoverForPerson(lambda: f"token-{next(calls)}", base_url=mock.url)
    client.profession.list({})
    client.profession.list({})
    assert [r["headers"]["authorization"] for r in mock.requests] == ["Bearer token-1", "Bearer token-2"]
    with pytest.raises(ConfigurationError, match="app key"):
        RhoverForPerson(lambda: make_key("test"), base_url=mock.url).profession.list({})
    mock.fault("person", "profession.list", {"status": 401, "body": failure("authentication_required")})
    with pytest.raises(AuthenticationRequiredError):
        person(mock).profession.list({})


def test_prepare_hold_for_approval_and_send_once(mock: Mock) -> None:
    client = person(mock)
    match = client.request.own.match(
        {
            "operationId": rhover.new_operation_id(),
            "matter": {"practiceArea": "trademark_registration", "jurisdiction": "US-CA"},
            "matching": {"kind": "rotation"},
        }
    )
    assert match["outcome"] == "matched"
    preview = client.request.own.preview(
        {
            "operationId": rhover.new_operation_id(),
            "action": "create",
            "selectionToken": match["selectionToken"] or "",
            "recipientProfileIds": [c["profileId"] for c in match["candidates"]],
            "request": {
                "client": {"kind": "requester"},
                "otherParties": {"state": "none"},
                "story": "I need to register a trademark.",
            },
        }
    )
    confirmation = preview["confirmation"]["input"]
    with pytest.raises(HumanActionRequiredError) as held:
        client.request.own.confirm(confirmation)
    assert held.value.reason == "human_confirmation_required"
    assert held.value.next is not None
    assert str(held.value.next["url"]).startswith("https://rhover.test/approve/")
    assert client.follow(held.value.next)["state"] == "approved"
    sent = client.request.own.confirm(confirmation)
    assert (sent["outcome"], sent["repeated"]) == ("created", False)
    again = client.request.own.confirm(confirmation)
    assert (again["requestId"], again["repeated"]) == (sent["requestId"], True)
    with pytest.raises(OperationConflictError):
        client.request.own.confirm({**confirmation, "digest": "b" * 64})


def test_links_for_the_person_cannot_be_followed(mock: Mock) -> None:
    with pytest.raises(ConfigurationError, match="person to open"):
        person(mock).follow({"url": "https://rhover.test/approve/x"})
