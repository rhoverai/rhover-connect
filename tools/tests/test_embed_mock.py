"""The mock's embed routes follow Rhover's CORS exception and refusal order (D-284)."""

import json
import secrets
from pathlib import Path

import pytest
from rhover_connect_tools import openapi
from rhover_connect_tools.embed_mock import BASE62, HANDOFF_ID
from rhover_connect_tools.mock import MockServer

REPO = Path(__file__).resolve().parents[2]
API = openapi.load(REPO)
SITE = "https://shop.example.test"
LINK = "4f6c2a1e-8b3d-4c5e-9f7a-1b2c3d4e5f60"


def pk(mode: str = "live", kind: str = "pk") -> str:
    return f"rho_{mode}_{kind}_" + "".join(secrets.choice(BASE62) for _ in range(43))


@pytest.fixture
def server():
    server = MockServer(API, mode="live")
    server.embed.website = "https://rhover.test"
    server.embed.config.update(
        {
            "appOrigins": [SITE],
            "websiteLinks": {LINK: {"origin": "https://law.example.test", "target": "firm", "label": "Example Law"}},
        }
    )
    return server


def get(server, path="/v1/embed/catalog?profession=lawyer", **headers):
    h = {"Origin": SITE, "Rhover-Embed-Version": "0.1.0", "Rhover-Publishable-Key": pk(), **headers}
    return server.embed_answer("GET", path, {k: v for k, v in h.items() if v is not None}, b"")


def post(server, body, path="/v1/embed/handoffs", **headers):
    h = {
        "Origin": SITE,
        "Rhover-Embed-Version": "0.1.0",
        "Rhover-Publishable-Key": pk(),
        "Content-Type": "application/json",
        **headers,
    }
    raw = body if isinstance(body, bytes) else json.dumps(body).encode()
    return server.embed_answer("POST", path, {k: v for k, v in h.items() if v is not None}, raw)


def test_preflight_answers_any_valid_origin_and_grants_nothing(server):
    status, _, headers = server.embed.preflight("/v1/embed/handoffs", {"origin": "https://anyone.example"})
    assert status == 204
    assert headers["Access-Control-Allow-Origin"] == "https://anyone.example"
    assert headers["Access-Control-Max-Age"] == "600"
    assert "Access-Control-Allow-Credentials" not in headers
    assert "Rhover-Publishable-Key" in headers["Access-Control-Allow-Headers"]
    for origin in ("null", None, "http://shop.example", "https://shop.example/path", "ftp://x"):
        assert server.embed.preflight("/v1/embed/handoffs", {"origin": origin} if origin else {}) == (403, None, {})
    assert server.embed.preflight("/v1/embed/other", {"origin": SITE})[0] == 403


def test_catalog_for_an_allowed_origin(server):
    status, body, headers = get(server)
    assert status == 200
    assert headers["Access-Control-Allow-Origin"] == SITE and headers["Vary"] == "Origin"
    assert body["profession"] == "lawyer"
    assert {s["id"] for s in body["specialties"]["items"]} >= {"trademark_registration"}
    assert body["jurisdictions"]["items"][1] == {"id": "US-CA", "label": "California"}


def test_refusals_before_the_origin_check_carry_no_cors_headers(server):
    cases = [
        ({"Cookie": "a=b"}, 400, "embed_credentials_refused"),
        ({"Authorization": "Bearer x"}, 400, "embed_credentials_refused"),
        ({"Rhover-Embed-Version": None}, 400, "embed_version_required"),
        ({"Rhover-Publishable-Key": pk("test")}, 403, "key_environment_mismatch"),
        ({"Rhover-Publishable-Key": pk("live", "sk")}, 401, "authentication_required"),
        ({"Rhover-Publishable-Key": "rho_live_pk_short"}, 401, "authentication_required"),
        ({"Origin": "https://elsewhere.example"}, 403, "embed_origin_not_allowed"),
        ({"Origin": "null"}, 403, "embed_origin_not_allowed"),
        ({"Origin": None}, 403, "embed_origin_not_allowed"),
    ]
    for headers, status, reason in cases:
        got, body, out = get(server, **headers)
        assert (got, body["error"]["reason"]) == (status, reason), headers
        assert "Access-Control-Allow-Origin" not in out, headers
    server.embed.config.update({"withdrawnVersions": ["0.1.0"]})
    got, body, out = get(server)
    assert (got, body["error"]["reason"], out) == (403, "embed_version_withdrawn", {})


def test_suspended_apps_are_refused_after_the_origin_check(server):
    server.embed.config.update({"appStatus": "suspended"})
    status, body, out = post(server, {})
    assert (status, body["error"]["reason"], out) == (403, "app_suspended", {})


def test_partner_handoff(server):
    status, body, headers = post(server, {"practiceArea": "trademark_registration", "jurisdiction": "US-CA"})
    assert status == 200 and headers["Access-Control-Allow-Origin"] == SITE
    assert HANDOFF_ID.match(body["handoffId"])
    assert body["url"] == f"https://rhover.test/start/{body['handoffId']}"
    assert server.embed.handoffs[body["handoffId"]]["source"] == {"kind": "partner", "channel": "embed", "origin": SITE}


def test_handoff_input_is_checked_with_cors_headers(server):
    for body, reason in [
        ({"practiceArea": "astrology"}, "practice_area_unavailable"),
        ({"jurisdiction": "US-ZZ"}, "jurisdiction_unavailable"),
        ({"profession": "dentist"}, "profession_unavailable"),
        ({"lawyerName": "Avery Example"}, "invalid_input"),
    ]:
        status, answer, headers = post(server, body)
        assert (status, answer["error"]["reason"]) == (400, reason)
        assert headers["Access-Control-Allow-Origin"] == SITE


def test_handoff_body_and_source_rules(server):
    assert post(server, {}, **{"Content-Type": "text/plain"})[1]["error"]["reason"] == "content_type"
    assert post(server, b"{" + b" " * 2048 + b"}")[1]["error"]["reason"] == "body_too_large"
    both = {"websiteLink": {"publicReference": LINK}}
    assert post(server, both)[1]["error"]["reason"] == "handoff_source"
    assert post(server, {}, **{"Rhover-Publishable-Key": None})[1]["error"]["reason"] == "handoff_source"
    assert post(server, {}, path="/v1/embed/handoffs?x=1")[0] == 404
    assert server.embed_answer("GET", "/v1/embed/handoffs", {"origin": SITE}, b"")[0] == 404


def test_website_link_handoff_only_from_its_own_origin(server):
    body = {"websiteLink": {"publicReference": LINK}, "practiceArea": "trademark_disputes"}
    status, answer, headers = post(
        server, body, **{"Rhover-Publishable-Key": None, "Origin": "https://law.example.test"}
    )
    assert status == 200 and headers["Access-Control-Allow-Origin"] == "https://law.example.test"
    assert server.embed.handoffs[answer["handoffId"]]["source"]["target"] == "firm"
    status, answer, headers = post(server, body, **{"Rhover-Publishable-Key": None})
    assert (status, answer["error"]["reason"], headers) == (403, "embed_origin_not_allowed", {})
    other = {"websiteLink": {"publicReference": "00000000-0000-4000-8000-000000000000"}}
    status, answer, _ = post(server, other, **{"Rhover-Publishable-Key": None, "Origin": "https://law.example.test"})
    assert (status, answer["error"]["reason"]) == (403, "website_link_unavailable")
    with_profession = {**body, "profession": "lawyer"}
    status, answer, _ = post(
        server, with_profession, **{"Rhover-Publishable-Key": None, "Origin": "https://law.example.test"}
    )
    assert (status, answer["error"]["field"]) == (400, "profession")


def test_website_links_are_production_only():
    sandbox = MockServer(API, mode="test")
    sandbox.embed.config.update({"websiteLinks": {LINK: {"origin": SITE, "target": "professional", "label": "A"}}})
    status, body, _ = post(sandbox, {"websiteLink": {"publicReference": LINK}}, **{"Rhover-Publishable-Key": None})
    assert (status, body["error"]["reason"]) == (403, "website_link_unavailable")


def test_rate_limit_fault_keeps_cors_headers_and_retry_after(server):
    server.faults["embed:handoffs"] = __import__("collections").deque(
        [{"status": 429, "body": {"ok": False}, "headers": {"Retry-After": "30"}}]
    )
    status, _, headers = post(server, {})
    assert (status, headers["Retry-After"], headers["Access-Control-Allow-Origin"]) == (429, "30", SITE)


def test_start_page_stand_in(server):
    _, body, _ = post(server, {"jurisdiction": "US-NY"})
    status, page, headers = server.embed.start_page(f"/start/{body['handoffId']}")
    assert status == 200 and b"jurisdiction=US-NY" in page
    assert headers["Referrer-Policy"] == "no-referrer" and headers["X-Frame-Options"] == "DENY"
    assert server.embed.start_page("/start/hof_" + "0" * 43)[0] == 403
    assert server.embed.start_page("/elsewhere") is None
