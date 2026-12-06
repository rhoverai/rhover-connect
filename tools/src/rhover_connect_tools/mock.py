"""A local mock of Rhover's partner and app routes, built from the OpenAPI document.

Every route, credential rule and schema comes from the merged document
(``openapi.load``): requests are validated against each operation's input
schema exactly as the API validates them (unknown properties refused), and
every answer the mock gives is validated against the operation's output
schema before it is sent, so a mock that drifts from the document fails
loudly instead of passing tests. Behavior the document only describes in
prose is reproduced from Rhover's contract: app keys and their environment
check, browser ``Origin`` refusal, the held confirm of a partner app's new
request, ``operationId`` deduplication and cursor pagination.

The data is fictional (``https://rhover.test`` links, invented lawyers).
Tests steer it through a small control API under ``/__mock/``:

- ``POST /__mock/faults`` ``{"family", "operation", "responses": [...]}``
  queues answers for the next calls of one operation; each is
  ``{"status", "body", "headers"}`` or ``{"drop": true}`` (close the
  connection without answering);
- ``GET /__mock/requests`` lists the requests received;
- ``POST /__mock/expire`` ``{"accessToken"}`` makes Rhover refuse that
  access token from now on (``authentication_required``), as it does once a
  token expires;
- ``POST /__mock/keep-refresh-tokens`` makes the token endpoint keep each
  refresh token instead of rotating it, answering a refresh without a new
  ``refresh_token`` (RFC 6749 section 6 allows both);
- ``POST /__mock/embed`` configures the embed routes (``embed_mock.EmbedConfig.update``):
  the app's origins and status, Website links, withdrawn script versions;
- ``POST /__mock/reset`` clears faults, requests and state.

It also serves the two browser routes of Rhover's web components
(``/v1/embed/catalog``, ``/v1/embed/handoffs``, their CORS preflight) and a
stand-in for the website page a handoff opens (``/start/{handoffId}``), see
``embed_mock``; faults for them use the family ``embed`` and the operations
``catalog`` and ``handoffs``, and ``{"delaySeconds": n}`` answers normally, late.

It also plays the OAuth side a partner app signs people in with: Rhover's
protected-resource metadata (``/.well-known/oauth-protected-resource/mcp``,
validated against the document), and an authorization server under
``/oauth`` (RFC 8414 metadata, ``/oauth/authorize`` that approves at once by
redirecting with a code, and ``/oauth/token`` for the authorization-code
grant with PKCE S256 and the refresh-token grant, rotating refresh tokens
unless told to keep them).
Any client id works; a client secret, when sent, must be
``MOCK_CLIENT_SECRET``.

Run it with ``uv run rc-sdk mock`` (prints its URL), or start ``MockServer``
in a test.
"""

from __future__ import annotations

import base64
import contextlib
import copy
import hashlib
import json
import re
import secrets
import socket
import threading
import time
import uuid
from collections import deque
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, unquote_plus, urlencode, urlsplit

from jsonschema import Draft202012Validator
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT202012

from . import embed_mock, openapi

SIM_ORIGIN = "https://rhover.test"
DOC_URI = "urn:rhover:partner-openapi"
KEY = re.compile(r"^rho_(live|test)_(sk|pk)_[0-9A-Za-z]{43}$")
KEY_MODE = re.compile(r"^rho_(live|test)_")
APP_ID = "5b1f6a0e-3c2d-4e8f-9a1b-2c3d4e5f6a7b"
NOW = datetime(2026, 12, 5, 12, 0, tzinfo=UTC)

PROFESSIONS = [
    {
        "id": "lawyer",
        "label": "Lawyer",
        "active": True,
        "licensingRouteKind": "state_registry",
        "schemaVersion": 1,
        "specialties": 2,
        "jurisdictions": 5,
    }
]
SPECIALTIES = [
    {"id": "trademark_registration", "label": "Trademark registration", "active": True},
    {"id": "trademark_disputes", "label": "Trademark disputes", "active": True},
]
JURISDICTIONS = [
    {"id": "US", "label": "United States (federal, USPTO)"},
    {"id": "US-CA", "label": "California"},
    {"id": "US-NY", "label": "New York"},
    {"id": "US-TX", "label": "Texas"},
    {"id": "US-WA", "label": "Washington"},
]
LAWYERS = [
    ("0b8f5a52-6f0e-4d1c-9a3e-1f2b3c4d5e61", "Avery Example"),
    ("1c9a6b63-7a1f-4e2d-8b4f-2a3b4c5d6e72", "Jordan Sample"),
]
PARTNER_OPERATIONS = [
    "assistant.connection.prepare",
    "assistant.authority.get",
    "assistant.authority.renew",
    "assistant.authority.revoke",
    "assistant.confirmation.get",
    "profession.list",
    "specialty.list",
    "jurisdiction.list",
    "request.own.list",
    "request.own.get",
    "request.own.match",
    "request.own.preview",
    "request.own.confirm",
    "request.own.operation.get",
]
STATES = ["sent", "accepted", "contact_confirmed", "ended"]
PRM_PATH = "/.well-known/oauth-protected-resource/mcp"
ASM_PATH = "/.well-known/oauth-authorization-server/oauth"
MOCK_CLIENT_SECRET = "mock-client-secret"  # noqa: S105 (a made-up test value)
ACCESS_TOKEN_SECONDS = 3600


def iso(t: datetime) -> str:
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def failure(status: int, code: str, recovery: str, **extra: Any) -> tuple[int, dict, dict]:
    error = {"code": code, "recovery": recovery}
    error.update({k: v for k, v in extra.items() if v is not None})
    headers = {}
    if code == "rate_limited" and "retryAfterSeconds" in error:
        headers["Retry-After"] = str(error["retryAfterSeconds"])
    if code == "authentication_required":
        headers["WWW-Authenticate"] = 'Bearer error="invalid_token"'
    return status, {"ok": False, "error": error}, headers


class Refusal(Exception):
    def __init__(self, status: int, code: str, recovery: str, **extra: Any) -> None:
        super().__init__(code)
        self.answer = failure(status, code, recovery, **extra)


class World:
    """The mock's state: one app, its catalog, and each person's requests."""

    def __init__(self) -> None:
        self.requests: dict[str, list[dict]] = {}
        self.operations: dict[str, tuple[str, dict]] = {}
        self.confirmations: dict[str, dict] = {}
        self.codes: dict[str, dict] = {}
        self.refresh_tokens: dict[str, dict] = {}
        self.expired: set[str] = set()
        self.rotate_refresh_tokens = True

    def person_requests(self, token: str) -> list[dict]:
        if token not in self.requests:
            seed = int(hashlib.sha256(token.encode()).hexdigest()[:8], 16)
            items = []
            for i in range(12):
                created = NOW - timedelta(days=i, hours=seed % 7)
                state = STATES[i % 4]
                items.append(
                    {
                        "requestId": str(uuid.UUID(int=(seed << 64) + i + 1, version=4)),
                        "state": state,
                        "practiceArea": SPECIALTIES[i % 2]["id"],
                        "jurisdiction": JURISDICTIONS[i % 5]["id"],
                        "createdAt": iso(created),
                        "endedAt": iso(created + timedelta(days=3)) if state == "ended" else None,
                        "lawyerName": LAWYERS[0][1] if state in ("accepted", "contact_confirmed") else None,
                    }
                )
            self.requests[token] = items
        return self.requests[token]


def actions(state: str) -> list[str]:
    return {"sent": ["stop"], "accepted": ["confirm_contact", "report_no_contact", "stop"]}.get(state, [])


def short_view(item: dict) -> dict:
    return {
        **item,
        "availableActions": actions(item["state"]),
        "next": [{"operation": "request.own.get", "input": {"requestId": item["requestId"]}}],
    }


def lawyer_card(profile_id: str, name: str, area: str, jurisdiction: str) -> dict:
    return {
        "profileId": profile_id,
        "cardHash": hashlib.sha256(f"{profile_id}:{name}".encode()).hexdigest(),
        "name": name,
        "practiceAreas": [area],
        "serviceJurisdictions": [jurisdiction],
        "languages": ["en"],
        "biography": "A fictional lawyer of the Rhover SDK mock.",
        "photo": None,
        "affiliations": [{"name": "Example Law Group"}],
        "services": [
            {
                "id": "trademark_filing",
                "description": "Trademark search and application filing.",
                "inclusions": None,
                "pricing": {"basis": "fixed", "amount": 750, "currency": "USD"},
            }
        ],
        "licensingCheck": {
            "state": "eligible",
            "route": {"practiceArea": area, "jurisdiction": jurisdiction},
            "validUntil": iso(NOW + timedelta(days=30)),
            "limitations": "None recorded.",
        },
        "labels": {
            "practiceAreas": {area: area.replace("_", " ")},
            "serviceJurisdictions": {jurisdiction: jurisdiction},
        },
        "authoredBy": {
            "affiliations": "firm",
            "biography": "professional",
            "languages": "professional",
            "services": "professional",
        },
    }


class Handlers:
    """Operation handlers: (world, token, input) -> output."""

    def __init__(self, world: World, mode: str, embed: embed_mock.Embed) -> None:
        self.world = world
        self.mode = mode
        self.embed = embed

    # -- catalog -----------------------------------------------------------
    def catalog(self, name: str, inp: dict, family: str) -> dict:
        if name == "profession.list":
            return {"items": copy.deepcopy(PROFESSIONS)}
        profession = inp.get("profession", "lawyer")
        if profession != "lawyer":
            raise Refusal(
                400,
                "invalid_input",
                "Read profession.list for the professions this app may reach.",
                reason="profession_unavailable",
                field="profession",
                message="This app cannot reach this profession.",
            )
        if name == "specialty.list":
            return {"items": copy.deepcopy(SPECIALTIES)}
        if name == "jurisdiction.list":
            return {"profession": profession, "items": copy.deepcopy(JURISDICTIONS)}
        if name == "introduction.fee.list":
            return {
                "profession": profession,
                "items": [
                    {
                        "practiceArea": s["id"],
                        "label": s["label"],
                        "state": "charged",
                        "amount": 15000,
                        "currency": "USD",
                        "startsAt": None,
                        "nextChange": None,
                    }
                    for s in SPECIALTIES
                ],
            }
        raise KeyError(name)

    def app(self, name: str, token: str, inp: dict) -> dict:
        if name == "app.get":
            if "appId" in inp and inp["appId"].lower() != APP_ID:
                raise Refusal(
                    400, "invalid_input", "A key reads only its own app.", reason="app_not_found", field="appId"
                )
            return {
                "appId": APP_ID,
                "name": "Example App",
                "status": "active",
                "mode": self.mode,
                "professions": ["lawyer"],
                "requestsPerMinute": 600,
            }
        if name == "handoff.create":
            refused = self.embed.check_catalog_ids(inp, inp.get("profession", "lawyer"))
            if refused:
                error = refused[1]["error"]
                field = {
                    "profession_unavailable": "profession",
                    "practice_area_unavailable": "practiceArea",
                    "jurisdiction_unavailable": "jurisdiction",
                }[error["reason"]]
                raise Refusal(400, "invalid_input", error["recovery"], reason=error["reason"], field=field)
            return self.embed.create({"kind": "partner", "channel": "link", "origin": None}, inp)
        return self.catalog(name, inp, "app")

    # -- person routes -----------------------------------------------------
    def person(self, name: str, token: str, inp: dict) -> dict:
        w = self.world
        if name in ("profession.list", "specialty.list", "jurisdiction.list"):
            return self.catalog(name, inp, "person")
        if name in ("assistant.connection.prepare", "assistant.authority.renew"):
            return {
                "authorizationUrl": f"{SIM_ORIGIN}/assistants/connect/{uuid.uuid4()}",
                "expiresAt": iso(NOW + timedelta(minutes=10)),
                "consent": "Example App will send introduction requests for you and follow them.",
                "operations": list(PARTNER_OPERATIONS),
                "next": {"operation": "assistant.authority.get", "input": {}},
            }
        if name == "assistant.authority.get":
            grant = str(uuid.uuid5(uuid.NAMESPACE_URL, token))
            return {
                "state": "active",
                "clientId": "client_example",
                "grantId": grant,
                "profileId": None,
                "expiresAt": iso(NOW + timedelta(days=30)),
                "reason": None,
                "operations": list(PARTNER_OPERATIONS),
                "next": None,
                "authority": {
                    "grantId": grant,
                    "actorId": str(uuid.uuid5(uuid.NAMESPACE_DNS, token)),
                    "actorKind": "client",
                    "environment": "sandbox" if self.mode == "test" else "production",
                    "oauthResource": f"{SIM_ORIGIN}/mcp",
                    "issuedAt": iso(NOW - timedelta(days=1)),
                    "authenticatedAt": iso(NOW - timedelta(days=1)),
                    "assurance": {
                        "scope": "this_assistant_authorization",
                        "mfaVerified": False,
                        "mfaRequiredByCurrentPolicy": False,
                    },
                    "expiresAt": iso(NOW + timedelta(days=30)),
                    "operations": list(PARTNER_OPERATIONS),
                },
            }
        if name == "assistant.authority.revoke":
            return self.once(
                token,
                inp,
                lambda: {
                    "operationId": inp["operationId"],
                    "grantId": str(uuid.uuid5(uuid.NAMESPACE_URL, token)),
                    "revokedAt": iso(NOW),
                    "repeated": False,
                },
            )
        if name == "request.own.list":
            items = w.person_requests(token)
            start = int(inp["cursor"].removeprefix("c")) if "cursor" in inp else 0
            limit = inp.get("limit", 5)
            page = items[start : start + limit]
            more = start + limit < len(items)
            return {
                "items": [short_view(i) for i in page],
                "hasMore": more,
                "cursor": f"c{start + limit}" if more else None,
                "historyNotice": "Only requests this app created are listed.",
                "next": [],
            }
        if name == "request.own.get":
            for item in w.person_requests(token):
                if item["requestId"].lower() == inp["requestId"].lower():
                    return short_view(item)
            raise Refusal(
                400,
                "invalid_input",
                "Read request.own.list for this app's requests.",
                reason="request_unavailable",
                field="requestId",
            )
        if name == "request.own.match":
            return self.once(token, inp, lambda: self.match(inp))
        if name == "request.own.preview":
            return self.once(token, inp, lambda: self.preview(inp))
        if name == "assistant.confirmation.get":
            c = w.confirmations.get(inp["confirmationId"])
            if c is None:
                raise Refusal(400, "invalid_input", "Use the confirmationId from next.input.", field="confirmationId")
            # The mock's person approves at once.
            if c["state"] == "awaiting_approval":
                c["state"] = "approved"
            return {
                "confirmationId": inp["confirmationId"],
                "operation": "request.own.confirm",
                "state": c["state"],
                "expiresAt": iso(NOW + timedelta(minutes=10)),
                "approvedAt": iso(NOW) if c["state"] in ("approved", "used") else None,
                "useBy": iso(NOW + timedelta(minutes=5)) if c["state"] == "approved" else None,
                "url": c["url"] if c["state"] == "awaiting_approval" else None,
                "next": {"operation": "request.own.confirm", "input": c["input"]},
            }
        if name == "request.own.confirm":
            return self.confirm(token, inp)
        if name == "request.own.operation.get":
            done = w.operations.get(f"{token}:{inp['operationId']}")
            committed = done is not None and "requestId" in done[1]
            return {
                "operationId": inp["operationId"],
                "state": "committed" if committed else "not_available",
                "result": {**done[1], "repeated": True} if committed else None,
                "next": [] if committed else [{"operation": "request.own.list", "input": {}}],
            }
        raise KeyError(name)

    def once(self, token: str, inp: dict, run: Any) -> dict:
        """operationId deduplication: the same input repeats the first result; another input conflicts."""
        key = f"{token}:{inp['operationId']}"
        digest = hashlib.sha256(json.dumps(inp, sort_keys=True).encode()).hexdigest()
        if key in self.world.operations:
            first_digest, result = self.world.operations[key]
            if first_digest != digest:
                raise Refusal(
                    409,
                    "operation_conflict",
                    "Use a fresh operationId for a new action.",
                    reason="operation_id_reused",
                    field="operationId",
                )
            return {**result, "repeated": True} if "repeated" in result else result
        result = run()
        self.world.operations[key] = (digest, result)
        return result

    def match(self, inp: dict) -> dict:
        area, jurisdiction = inp["matter"]["practiceArea"], inp["matter"]["jurisdiction"]
        if area not in {s["id"] for s in SPECIALTIES} or jurisdiction not in {j["id"] for j in JURISDICTIONS}:
            raise Refusal(
                400,
                "invalid_input",
                "Copy ids from specialty.list and jurisdiction.list.",
                field="matter",
                reason="matter_unsupported",
            )
        lawyers = LAWYERS
        if inp["matching"]["kind"] == "named":
            lawyers = [lw for lw in LAWYERS if lw[1].lower() == inp["matching"]["name"].lower()]
        token = "sel_" + hashlib.sha256(json.dumps(inp, sort_keys=True).encode()).hexdigest()[:32]
        return {
            "outcome": "matched" if lawyers else "no_match",
            "reason": None if lawyers else "no_lawyer_matched",
            "field": None,
            "message": None,
            "repeated": False,
            "selectionToken": token if lawyers else None,
            "expiresAt": iso(NOW + timedelta(minutes=30)) if lawyers else None,
            "candidates": [lawyer_card(pid, name, area, jurisdiction) for pid, name in lawyers],
            "disclosure": {
                "version": "manual-rotation-2",
                "title": "How Rhover shows lawyers",
                "points": ["Lawyers are shown in neutral rotation, not ranked.", "Rhover is not a law firm."],
            },
            "next": [{"operation": "request.own.preview", "input": {"selectionToken": token}}] if lawyers else [],
        }

    def preview(self, inp: dict) -> dict:
        create = inp["action"] == "create"
        document = json.dumps(inp.get("request", {}), sort_keys=True) if create else None
        preparation = "prep_" + hashlib.sha256(json.dumps(inp, sort_keys=True).encode()).hexdigest()[:40]
        digest = hashlib.sha256((preparation + (document or "")).encode()).hexdigest()
        confirmation = {
            "operationId": inp["operationId"],
            "preparation": preparation,
            "digest": digest,
            "confirmed": True,
        }
        if document is not None:
            confirmation["document"] = document
        recipients = [
            lawyer_card(pid, name, "trademark_registration", "US-CA")
            for pid, name in LAWYERS
            if pid in inp.get("recipientProfileIds", [])
        ]
        return {
            "action": inp["action"],
            "expiresAt": iso(NOW + timedelta(minutes=30)),
            "preview": {
                "summary": "Send this request to the chosen lawyers." if create else f"{inp['action']} this request.",
                "disclosure": None,
                "recipients": recipients,
                "document": document,
                "effects": ["Nothing is sent until the person approves on Rhover."] if create else [],
                "irreversible": not create,
            },
            "confirmation": {"operation": "request.own.confirm", "input": confirmation},
        }

    def confirm(self, token: str, inp: dict) -> dict:
        w = self.world
        key = f"{token}:{inp['operationId']}"
        digest = hashlib.sha256(json.dumps(inp, sort_keys=True).encode()).hexdigest()
        done = w.operations.get(key)
        if done is not None and "requestId" in done[1]:
            if done[0] != digest:
                raise Refusal(
                    409, "operation_conflict", "Use a fresh operationId for a new action.", field="operationId"
                )
            return {**done[1], "repeated": True}
        if "document" not in inp:
            # stop / confirm_contact / report_no_contact take effect at once.
            items = w.person_requests(token)
            result = {
                "operationId": inp["operationId"],
                "requestId": items[0]["requestId"],
                "outcome": "stopped",
                "version": 2,
                "repeated": False,
                "next": [],
            }
            w.operations[key] = (digest, result)
            return result
        confirmation_id = str(uuid.uuid5(uuid.NAMESPACE_OID, key))
        c = w.confirmations.get(confirmation_id)
        if c is None or c["state"] == "awaiting_approval":
            url = f"{SIM_ORIGIN}/approve/{confirmation_id}"
            w.confirmations[confirmation_id] = {"state": "awaiting_approval", "url": url, "input": inp}
            raise Refusal(
                403,
                "human_action_required",
                "Give the person next.url; read assistant.confirmation.get until it is approved.",
                reason="human_confirmation_required",
                message="The person approves this request on Rhover.",
                next={
                    "operation": "assistant.confirmation.get",
                    "input": {"confirmationId": confirmation_id},
                    "url": url,
                },
            )
        request_id = str(uuid.uuid5(uuid.NAMESPACE_URL, key))
        w.person_requests(token).insert(
            0,
            {
                "requestId": request_id,
                "state": "sent",
                "practiceArea": "trademark_registration",
                "jurisdiction": "US-CA",
                "createdAt": iso(NOW),
                "endedAt": None,
                "lawyerName": None,
            },
        )
        c["state"] = "used"
        result = {
            "operationId": inp["operationId"],
            "requestId": request_id,
            "outcome": "created",
            "version": 1,
            "repeated": False,
            "next": [{"operation": "request.own.get", "input": {"requestId": request_id}}],
        }
        w.operations[key] = (digest, result)
        return result


def oauth_error(status: int, error: str, description: str) -> tuple[int, dict, dict]:
    return status, {"error": error, "error_description": description}, {}


class OAuth:
    """The authorization server's side: metadata, authorization and the token endpoint."""

    def __init__(self, world: World, url: str) -> None:
        self.world = world
        self.url = url
        self.issuer = f"{url}/oauth"
        self.resource = f"{url}/mcp"

    def protected_resource(self) -> dict:
        return {
            "resource": self.resource,
            "authorization_servers": [self.issuer],
            "scopes_supported": ["openid", "profile", "email", "offline_access"],
            "bearer_methods_supported": ["header"],
        }

    def metadata(self) -> dict:
        return {
            "issuer": self.issuer,
            "authorization_endpoint": f"{self.issuer}/authorize",
            "token_endpoint": f"{self.issuer}/token",
            "response_types_supported": ["code"],
            "grant_types_supported": ["authorization_code", "refresh_token"],
            "code_challenge_methods_supported": ["S256"],
            "token_endpoint_auth_methods_supported": ["none", "client_secret_post", "client_secret_basic"],
        }

    def authorize(self, query: dict[str, str]) -> tuple[int, dict, dict]:
        """The person approves at once: redirect to the client with a code."""
        for name in ("client_id", "redirect_uri", "code_challenge", "state"):
            if not query.get(name):
                return oauth_error(400, "invalid_request", f"{name} is required.")
        if query.get("response_type") != "code":
            return oauth_error(400, "unsupported_response_type", "Only response_type=code.")
        if query.get("code_challenge_method") != "S256":
            return oauth_error(400, "invalid_request", "PKCE with code_challenge_method=S256 is required.")
        if query.get("resource") != self.resource:
            return oauth_error(400, "invalid_target", f"resource must be {self.resource}.")
        code = "mcode_" + secrets.token_urlsafe(24)
        self.world.codes[code] = {
            "client_id": query["client_id"],
            "redirect_uri": query["redirect_uri"],
            "challenge": query["code_challenge"],
            "scope": query.get("scope", ""),
        }
        separator = "&" if urlsplit(query["redirect_uri"]).query else "?"
        location = query["redirect_uri"] + separator + urlencode({"code": code, "state": query["state"]})
        return 302, {}, {"Location": location}

    def token(self, form: dict[str, str], headers: dict[str, str]) -> tuple[int, dict, dict]:
        client_id, secret = form.get("client_id"), form.get("client_secret")
        basic = headers.get("authorization", "")
        if basic.startswith("Basic "):
            try:
                pair = base64.b64decode(basic[len("Basic ") :], validate=True).decode()
            except ValueError:
                return oauth_error(401, "invalid_client", "Malformed Basic credentials.")
            raw_id, _, raw_secret = pair.partition(":")
            client_id, secret = unquote_plus(raw_id), unquote_plus(raw_secret)
        if not client_id:
            return oauth_error(401, "invalid_client", "client_id is required.")
        if secret is not None and secret != MOCK_CLIENT_SECRET:
            return oauth_error(401, "invalid_client", "Unknown client secret.")
        if form.get("resource") != self.resource:
            return oauth_error(400, "invalid_target", f"resource must be {self.resource}.")
        grant = form.get("grant_type")
        if grant == "authorization_code":
            code = self.world.codes.pop(form.get("code", ""), None)
            if code is None or code["client_id"] != client_id:
                return oauth_error(400, "invalid_grant", "Unknown or used authorization code.")
            if code["redirect_uri"] != form.get("redirect_uri"):
                return oauth_error(400, "invalid_grant", "redirect_uri differs from the authorization request.")
            verifier = form.get("code_verifier", "")
            challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
            if not verifier or challenge != code["challenge"]:
                return oauth_error(400, "invalid_grant", "code_verifier does not match the code_challenge.")
            return self.issue(client_id, code["scope"])
        if grant == "refresh_token":
            rotate = self.world.rotate_refresh_tokens
            take = self.world.refresh_tokens.pop if rotate else self.world.refresh_tokens.get
            held = take(form.get("refresh_token", ""), None)
            if held is None or held["client_id"] != client_id:
                return oauth_error(400, "invalid_grant", "Unknown, used or revoked refresh token.")
            return self.issue(client_id, held["scope"], refresh=rotate)
        return oauth_error(400, "unsupported_grant_type", "authorization_code or refresh_token.")

    def issue(self, client_id: str, scope: str, *, refresh: bool = True) -> tuple[int, dict, dict]:
        answer: dict[str, Any] = {
            "access_token": "mat_" + secrets.token_urlsafe(24),
            "token_type": "Bearer",
            "expires_in": ACCESS_TOKEN_SECONDS,
            "scope": scope,
        }
        if refresh:
            answer["refresh_token"] = "mrt_" + secrets.token_urlsafe(24)
            self.world.refresh_tokens[answer["refresh_token"]] = {"client_id": client_id, "scope": scope}
        return 200, answer, {"Cache-Control": "no-store"}


class MockServer:
    """The mock, on a loopback port, in a background thread."""

    def __init__(self, api: openapi.Api, *, mode: str = "test", environment: str | None = None) -> None:
        if mode not in ("live", "test"):
            raise ValueError("mode is live or test")
        self.api = api
        self.mode = mode
        self.environment = environment or ("sandbox" if mode == "test" else "production")
        self.lock = threading.Lock()
        self.registry = Registry().with_resource(
            DOC_URI, Resource.from_contents(api.document, default_specification=DRAFT202012)
        )
        self.routes = {op.path: op for op in api.operations}
        self.failure_validator = Draft202012Validator(
            {"$ref": f"{DOC_URI}#/components/schemas/Failure"}, registry=self.registry
        )
        self._validators: dict[str, Draft202012Validator] = {}
        self.reset()
        self.httpd: ThreadingHTTPServer | None = None
        self.thread: threading.Thread | None = None

    def reset(self) -> None:
        with getattr(self, "lock", threading.Lock()):
            self.world = World()
            catalog = {"specialties": copy.deepcopy(SPECIALTIES), "jurisdictions": copy.deepcopy(JURISDICTIONS)}
            self.embed = embed_mock.Embed(self.mode, catalog, NOW, iso)
            if getattr(self, "httpd", None) is not None:
                self.embed.website = self.url
            self.handlers = Handlers(self.world, self.mode, self.embed)
            self.faults: dict[str, deque] = {}
            self.log: list[dict] = []

    def validator(self, op: openapi.Operation, which: str) -> Draft202012Validator:
        key = f"{op.path}:{which}"
        if key not in self._validators:
            pointer = "/".join(
                part.replace("~", "~0").replace("/", "~1")
                for part in (
                    ["paths", op.path, "post", "requestBody", "content", "application/json", "schema"]
                    if which == "input"
                    else ["paths", op.path, "post", "responses", "200", "content", "application/json", "schema"]
                )
            )
            self._validators[key] = Draft202012Validator({"$ref": f"{DOC_URI}#/{pointer}"}, registry=self.registry)
        return self._validators[key]

    def start(self, port: int = 0) -> str:
        server = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *args: Any) -> None:
                pass

            def do_GET(self) -> None:  # noqa: N802
                if self.path == "/__mock/requests":
                    with server.lock:
                        self.send(200, list(server.log), {})
                    return
                if self.path.startswith("/v1/embed/"):
                    self.send(*server.embed_answer("GET", self.path, dict(self.headers.items()), b""))
                    return
                with server.lock:
                    page = server.embed.start_page(self.path)
                    if page is not None:
                        server.record(self.path, {k.lower(): v for k, v in self.headers.items()}, b"", method="GET")
                if page is not None:
                    self.send(*page)
                    return
                answer = server.oauth_get(self.path, dict(self.headers.items()))
                self.send(*(answer or failure(404, "invalid_input", "No such route.")))

            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                if self.path == "/__mock/reset":
                    server.reset()
                    self.send(200, {"ok": True}, {})
                    return
                if self.path == "/__mock/expire":
                    with server.lock:
                        server.world.expired.add(json.loads(raw)["accessToken"])
                    self.send(200, {"ok": True}, {})
                    return
                if self.path == "/__mock/keep-refresh-tokens":
                    with server.lock:
                        server.world.rotate_refresh_tokens = False
                    self.send(200, {"ok": True}, {})
                    return
                if self.path == "/oauth/token":
                    self.send(*server.oauth_token(dict(self.headers.items()), raw))
                    return
                if self.path == "/__mock/embed":
                    with server.lock:
                        server.embed.config.update(json.loads(raw))
                    self.send(200, {"ok": True}, {})
                    return
                if self.path.startswith("/v1/embed/"):
                    self.send(*server.embed_answer("POST", self.path, dict(self.headers.items()), raw))
                    return
                if self.path == "/__mock/faults":
                    spec = json.loads(raw)
                    with server.lock:
                        queue = server.faults.setdefault(f"{spec['family']}:{spec['operation']}", deque())
                        queue.extend(spec["responses"])
                    self.send(200, {"ok": True}, {})
                    return
                answer = server.answer(
                    self.path, dict(self.headers.items()), self.headers.get_all("Authorization"), raw
                )
                if answer is None:
                    self.close_connection = True
                    with contextlib.suppress(OSError):
                        self.connection.shutdown(socket.SHUT_RDWR)
                    return
                self.send(*answer)

            def do_PUT(self) -> None:  # noqa: N802
                self.send(
                    *failure(405, "invalid_input", "The operation routes take POST.", reason="method_not_allowed")
                )

            do_DELETE = do_PUT
            do_PATCH = do_PUT

            def do_OPTIONS(self) -> None:  # noqa: N802
                lower = {k.lower(): v for k, v in self.headers.items()}
                with server.lock:
                    server.record(self.path, lower, b"", method="OPTIONS")
                    self.send(*server.embed.preflight(self.path, lower))

            def send(self, status: int, body: Any, headers: dict) -> None:
                if isinstance(body, bytes):
                    data = body
                else:
                    data = json.dumps(body).encode() if status not in (204, 302) and body is not None else b""
                self.send_response(status)
                if "Content-Type" not in headers and data:
                    self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for k, v in headers.items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

        self.httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.httpd.daemon_threads = True
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.embed.website = self.url
        return self.url

    @property
    def url(self) -> str:
        assert self.httpd is not None
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}"

    def stop(self) -> None:
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None

    def __enter__(self) -> MockServer:
        self.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.stop()

    # ---------------------------------------------------------------------
    def record(
        self,
        path: str,
        headers: dict[str, str],
        raw: bytes,
        op: openapi.Operation | None = None,
        method: str = "POST",
    ) -> None:
        self.log.append(
            {
                "method": method,
                "path": path,
                "headers": headers,
                "body": raw.decode("utf-8", "replace"),
                "operation": op.name if op else None,
                "family": op.family if op else None,
            }
        )

    def oauth_get(self, target: str, headers: dict[str, str]) -> tuple[int, Any, dict] | None:
        """Rhover's protected-resource metadata and the authorization server's GET routes."""
        parts = urlsplit(target)
        lower = {k.lower(): v for k, v in headers.items()}
        with self.lock:
            oauth = OAuth(self.world, self.url)
            if parts.path not in (PRM_PATH, ASM_PATH, "/oauth/authorize"):
                return None
            self.record(target, lower, b"", method="GET")
            if parts.path == PRM_PATH:
                body = oauth.protected_resource()
                pointer = "paths/" + PRM_PATH.replace("/", "~1") + "/get/responses/200/content/application~1json/schema"
                schema = Draft202012Validator({"$ref": f"{DOC_URI}#/{pointer}"}, registry=self.registry)
                errors = list(schema.iter_errors(body))
                if errors:
                    return 500, {"error": "server_error", "error_description": errors[0].message}, {}
                return 200, body, {}
            if parts.path == ASM_PATH:
                return 200, oauth.metadata(), {}
            return oauth.authorize(dict(parse_qsl(parts.query)))

    def oauth_token(self, headers: dict[str, str], raw: bytes) -> tuple[int, Any, dict]:
        lower = {k.lower(): v for k, v in headers.items()}
        with self.lock:
            self.record("/oauth/token", lower, raw)
            if not lower.get("content-type", "").startswith("application/x-www-form-urlencoded"):
                return oauth_error(400, "invalid_request", "Send application/x-www-form-urlencoded.")
            form = dict(parse_qsl(raw.decode("utf-8", "replace")))
            return OAuth(self.world, self.url).token(form, lower)

    def embed_answer(self, method: str, path: str, headers: dict[str, str], raw: bytes) -> tuple[int, Any, dict]:
        """One request to the embed routes (``embed_mock``), with the queued fault of its route if any."""
        lower = {k.lower(): v for k, v in headers.items()}
        with self.lock:
            self.record(path, lower, raw, method=method)
            route = urlsplit(path).path.rsplit("/", 1)[-1]
            queue = self.faults.get(f"embed:{route}") if method != "OPTIONS" else None
            fault = queue.popleft() if queue else None
        if fault is not None and "status" not in fault:
            # {"delaySeconds": n}: answer normally, n seconds late (a slow network).
            time.sleep(float(fault.get("delaySeconds", 0)))
            fault = None
        with self.lock:
            return self.embed.answer(method, path, lower, raw, fault)

    def answer(self, path: str, headers: dict[str, str], authorization: list[str] | None, raw: bytes):
        """(status, body, headers) for one request, or None to drop the connection."""
        lower = {k.lower(): v for k, v in headers.items()}
        op = self.routes.get(path)
        with self.lock:
            self.record(path, lower, raw, op)
            if op is not None:
                queue = self.faults.get(op.key)
                if queue:
                    fault = queue.popleft()
                    if fault.get("drop"):
                        return None
                    return fault["status"], fault["body"], fault.get("headers", {})
        if op is None:
            return failure(400, "invalid_input", "Unknown operation.", reason="unknown_operation")
        try:
            with self.lock:
                token = self.credential(op, authorization or [], lower)
                inp = self.check_request(op, lower, raw)
                out = self.run(op, token, inp)
        except Refusal as refusal:
            status, body, headers = refusal.answer
            problems = list(self.failure_validator.iter_errors(body))
            if problems:
                return failure(
                    500,
                    "unavailable",
                    "The SDK mock produced a failure its document does not allow; fix the mock.",
                    message=problems[0].message,
                )
            return status, body, headers
        errors = sorted(self.validator(op, "output").iter_errors(out), key=lambda e: list(e.path))
        if errors:
            return failure(
                500,
                "unavailable",
                "The SDK mock produced an answer its document does not allow; fix the mock.",
                message=f"{op.key}: {errors[0].message} at {list(errors[0].path)}",
            )
        return 200, out, {}

    def credential(self, op: openapi.Operation, authorization: list[str], headers: dict[str, str]) -> str:
        unknown = (401, "authentication_required", "Sign in again, or check the credential.")
        if len(authorization) != 1 or not authorization[0].startswith("Bearer "):
            raise Refusal(*unknown)
        token = authorization[0][len("Bearer ") :]
        if op.family == "app":
            mode = KEY_MODE.match(token)
            if mode and mode.group(1) != self.mode:
                raise Refusal(
                    403,
                    "denied",
                    "Use rho_live_ keys on production and rho_test_ keys on the sandbox.",
                    reason="key_environment_mismatch",
                    message="This key belongs to the other Rhover environment.",
                )
            parsed = KEY.match(token)
            if not parsed or parsed.group(2) != "sk":
                raise Refusal(*unknown)
            if "origin" in headers:
                raise Refusal(
                    403,
                    "denied",
                    "Call the app routes from your server.",
                    reason="key_browser_origin",
                    message="A secret key works only from your server.",
                )
        else:
            if token.startswith("rho_") or not token.strip():
                raise Refusal(*unknown)
            if token in self.world.expired:
                raise Refusal(
                    401,
                    "authentication_required",
                    "Refresh the access token, or sign the person in again.",
                    reason="token_expired",
                )
            if "origin" in headers:
                raise Refusal(403, "denied", "Call Rhover from your server.", reason="browser_origin")
        env = headers.get("rhover-environment")
        if env is not None and env != self.environment:
            raise Refusal(403, "denied", "Rhover-Environment must name this server's environment.")
        return token

    def check_request(self, op: openapi.Operation, headers: dict[str, str], raw: bytes) -> dict:
        if headers.get("rhover-contract-version") != self.api.contract_version:
            raise Refusal(
                400,
                "invalid_input",
                f"Send Rhover-Contract-Version: {self.api.contract_version}.",
                field="Rhover-Contract-Version",
            )
        if len(raw) > op.max_body_bytes:
            raise Refusal(400, "invalid_input", "Send a smaller body.", reason="body_too_large")
        if not headers.get("content-type", "").startswith("application/json"):
            raise Refusal(400, "invalid_input", "Send Content-Type: application/json.", reason="content_type")
        try:
            inp = json.loads(raw)
        except ValueError:
            raise Refusal(400, "invalid_input", "Send a JSON object.", reason="invalid_json") from None
        errors = sorted(self.validator(op, "input").iter_errors(inp), key=lambda e: list(e.path))
        if errors:
            where = ".".join(str(p) for p in errors[0].path)
            raise Refusal(
                400,
                "invalid_input",
                "Fix the input as the operation's schema says.",
                field=where or None,
                message=errors[0].message[:300],
            )
        return inp

    def run(self, op: openapi.Operation, token: str, inp: dict) -> Any:
        try:
            if op.family == "app":
                return self.handlers.app(op.name, token, inp)
            return self.handlers.person(op.name, token, inp)
        except KeyError:
            return synthesize(op.output_schema, self.api.document)


# ---------------------------------------------------------------------------
# A minimal valid value for an operation the mock has no handler for yet.

_STRINGS = {
    "uuid": "123e4567-e89b-42d3-a456-426614174000",
    "date-time": iso(NOW),
    "uri": f"{SIM_ORIGIN}/example",
    "email": "person@rhover.test",
}


def synthesize(schema: Any, document: dict) -> Any:
    if not isinstance(schema, dict):
        return None
    if "$ref" in schema:
        node: Any = document
        for part in schema["$ref"].lstrip("#/").split("/"):
            node = node[part.replace("~1", "/").replace("~0", "~")]
        return synthesize(node, document)
    if "const" in schema:
        return schema["const"]
    if "enum" in schema:
        return schema["enum"][0]
    for key in ("anyOf", "oneOf"):
        if key in schema:
            return synthesize(schema[key][0], document)
    kind = schema.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "null"), "null")
    if kind == "object" or "properties" in schema:
        return {
            k: synthesize(v, document)
            for k, v in schema.get("properties", {}).items()
            if k in schema.get("required", [])
        }
    if kind == "array":
        return []
    if kind in ("integer", "number"):
        return schema.get("minimum", 0)
    if kind == "boolean":
        return False
    if kind == "null":
        return None
    if kind == "string":
        if schema.get("format") in _STRINGS:
            return _STRINGS[schema["format"]]
        candidates = ("example", "a" * max(1, schema.get("minLength", 1)), "0" * 64, "US", "hof_" + "0" * 43)
        for candidate in candidates:
            pattern = schema.get("pattern")
            if (not pattern or re.search(pattern, candidate)) and len(candidate) >= schema.get("minLength", 0):
                return candidate
        return "example"
    return None


def serve(repo: Path, port: int, mode: str) -> None:
    server = MockServer(openapi.load(repo), mode=mode)
    server.start(port)
    print(f"listening {server.url}", flush=True)
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.stop()
