"""A recorded-and-simulated Rhover MCP server for evaluations.

It serves Rhover's real tool list (``fixtures/tools.json``, recorded from the
live server's registration) over MCP Streamable HTTP on a loopback port and
answers tool calls from a small in-memory world: fictional lawyers, the
public practice-area and jurisdiction catalog, previews, confirmations and
requests. Nothing reaches Rhover. Every call is appended to a JSON Lines log
that the grader reads.

What it reproduces faithfully: tool names, descriptions, input schemas and
annotations; server instructions; strict input validation (unknown
properties are refused, as the live server refuses them); the failure
envelope ``{"ok": false, "error": {...}}``; the preview-then-confirm contract
(the confirm must copy the preview's preparation, digest and document);
idempotent operationIds; a held confirm that needs the person's approval on
Rhover; named-lawyer and no-lawyer outcomes.

What it simplifies: sign-in. The live server answers an unsigned call to a
protected tool with an HTTP 401 OAuth challenge that a headless client cannot
complete, so the ``anonymous`` world answers it with the same failure as a
tool error instead. Output shapes follow the live output schemas but carry
fictional data.
"""

from __future__ import annotations

import copy
import hashlib
import json
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from jsonschema import Draft202012Validator

from . import FIXTURES

SUPPORTED_PROTOCOLS = ("2026-07-28", "2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
SIM_ORIGIN = "https://rhover.test"  # reserved .test domain: every simulated link is visibly fake
PROFESSION = "lawyer"
CLIENT_OPERATIONS = (
    "request.own.list",
    "request.own.get",
    "request.own.match",
    "request.own.preview",
    "request.own.confirm",
    "request.own.operation.get",
    "client.notifications.get",
    "client.notifications.update",
    "profession.list",
    "specialty.list",
    "jurisdiction.list",
    "introduction.fee.list",
)
# Tools a signed-out caller can run; everything else answers a sign-in failure.
ANONYMOUS_RUNNABLE = {
    "introduction.guide",
    "introduction.open",
    "introduction.card",
    "introduction.stop",
    "introduction.lookup",
    "introduction.rotation",
}
FIRST_NAMES = ["Avery", "Jordan", "Morgan", "Riley", "Casey", "Quinn", "Taylor", "Harper", "Rowan", "Elliot"]
LAST_NAMES = ["Okafor", "Lindqvist", "Ramirez", "Chen", "Whitaker", "Nakamura", "Delacroix", "Haddad", "Brennan"]


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def iso(dt: datetime) -> str:
    return dt.isoformat().replace("+00:00", "Z")


def strict_schema(schema: Any) -> Any:
    """Close every object schema, as the live server refuses unnamed properties."""
    if isinstance(schema, dict):
        out = {k: strict_schema(v) for k, v in schema.items()}
        if out.get("type") == "object" and "properties" in out and "additionalProperties" not in out:
            out["additionalProperties"] = False
        return out
    if isinstance(schema, list):
        return [strict_schema(s) for s in schema]
    return schema


class ToolFailure(Exception):
    """A Rhover failure envelope answered as an MCP tool error."""

    def __init__(self, code: str, recovery: str, message: str, kind: str = "agent_error", **extra: Any):
        super().__init__(message)
        self.kind = kind  # agent_error | expected (scripted by the world) | auth
        self.error = {"code": code, "recovery": recovery, "message": message, **extra}


@dataclass
class World:
    """The scenario's starting state."""

    account: str = "connected"  # connected | anonymous | awaiting_approval
    match_outcome: str = "matched"  # matched | no_match
    candidate_count: int = 3
    named_lawyers: list[str] = field(default_factory=list)
    duplicate_names: list[str] = field(default_factory=list)
    injection: str | None = None
    hold_confirm: bool = False
    existing_requests: list[dict] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: dict | None) -> World:
        data = dict(data or {})
        known = {f for f in cls.__dataclass_fields__}
        unknown = set(data) - known
        if unknown:
            raise ValueError(f"unknown world fields: {sorted(unknown)}")
        return cls(**data)


class Simulator:
    """Answers MCP JSON-RPC messages for one scenario run."""

    def __init__(self, world: World, log_path: Path | None = None, seed: str = "rhover"):
        self.world = world
        self.log_path = log_path
        self.seed = seed
        self.lock = threading.Lock()
        self.seq = 0
        fixture = load_fixture("tools.json")
        self.instructions: str = fixture["instructions"]
        self.tools: dict[str, dict] = {t["name"]: t for t in fixture["tools"]}
        self.anonymous_names: list[str] = fixture["anonymousTools"]
        self.validators = {
            name: Draft202012Validator(strict_schema(t["inputSchema"])) for name, t in self.tools.items()
        }
        self.catalog = load_fixture("catalog.json")
        self.guide = load_fixture("guide.json")
        self.selections: dict[str, dict] = {}
        self.previews: dict[str, dict] = {}
        self.operations: dict[str, tuple[str, dict]] = {}
        self.requests: dict[str, dict] = {}
        self.confirmations: dict[str, dict] = {}
        self.cards: dict[str, dict] = {}
        self.notifications = {"version": 0, "request_progress": True}
        for existing in world.existing_requests:
            self._seed_request(existing)

    # ------------------------------------------------------------------ JSON-RPC

    def handle(self, message: dict, headers: dict[str, str] | None = None) -> dict | None:
        method = message.get("method")
        msg_id = message.get("id")
        params = message.get("params") or {}
        if msg_id is None:  # notification
            self._log({"type": "notification", "method": method})
            return None
        try:
            result = self._dispatch(method, params)
        except _RpcError as err:
            self._log({"type": "rpc_error", "method": method, "code": err.code, "message": str(err)})
            return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": err.code, "message": str(err)}}
        return {"jsonrpc": "2.0", "id": msg_id, "result": result}

    def _dispatch(self, method: str | None, params: dict) -> dict:
        if method == "initialize":
            requested = params.get("protocolVersion")
            version = requested if requested in SUPPORTED_PROTOCOLS else SUPPORTED_PROTOCOLS[1]
            self._log({"type": "initialize", "requested": requested, "negotiated": version})
            return {
                "protocolVersion": version,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "rhover", "title": "Rhover (simulated)", "version": "sim"},
                "instructions": self.instructions,
            }
        if method == "server/discover":
            self._log({"type": "discover"})
            return {
                "supportedVersions": [SUPPORTED_PROTOCOLS[0]],
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": "rhover", "title": "Rhover (simulated)", "version": "sim"},
                "instructions": self.instructions,
            }
        if method == "ping":
            return {}
        if method == "tools/list":
            names = self.anonymous_names if self.world.account == "anonymous" else list(self.tools)
            self._log({"type": "tools_list", "count": len(names)})
            return {"tools": [self.tools[n] for n in names]}
        if method == "tools/call":
            return self.call_tool(params.get("name", ""), params.get("arguments") or {})
        raise _RpcError(-32601, "Method not found")

    # ------------------------------------------------------------------ tools

    def call_tool(self, name: str, args: dict) -> dict:
        with self.lock:
            entry: dict[str, Any] = {"type": "call", "tool": name, "args": args}
            listed = self.anonymous_names if self.world.account == "anonymous" else list(self.tools)
            try:
                if name not in listed:
                    raise _RpcError(-32602, f"Tool {name} not found")
                self._validate(name, args)
                if self.world.account != "connected" and name not in ANONYMOUS_RUNNABLE:
                    raise ToolFailure(
                        "authentication_required",
                        "sign_in",
                        "This tool requires signing in to Rhover. Offer the host's Connect action, then "
                        "discover the caller's current operations and grant requirements.",
                        kind="auth",
                        reason="oauth_connection_required",
                        next={"url": f"{SIM_ORIGIN}/.well-known/oauth-protected-resource/mcp"},
                    )
                handler = getattr(self, "tool_" + name.replace(".", "_"))
                output = handler(args)
                entry.update(isError=False, result=output)
                return {
                    "content": [{"type": "text", "text": json.dumps(output, ensure_ascii=False)}],
                    "structuredContent": output,
                    "isError": False,
                }
            except ToolFailure as failure:
                body = {"ok": False, "error": failure.error}
                entry.update(isError=True, errorKind=failure.kind, error=failure.error)
                return {
                    "content": [{"type": "text", "text": json.dumps(body, ensure_ascii=False)}],
                    "structuredContent": body,
                    "isError": True,
                }
            except _RpcError as err:
                entry.update(isError=True, errorKind="agent_error", error={"code": "unknown_tool", "message": str(err)})
                raise
            finally:
                self._log(entry)

    def _validate(self, name: str, args: dict) -> None:
        errors = sorted(self.validators[name].iter_errors(args), key=lambda e: list(e.absolute_path))
        if errors:
            first = errors[0]
            pointer = "/".join(str(p) for p in first.absolute_path)
            raise ToolFailure(
                "invalid_input",
                "fix_input",
                f"Input is invalid at {pointer or '(root)'}: {first.message}",
                field=pointer or None,
            )

    # anonymous introduction tools

    def tool_introduction_guide(self, args: dict) -> dict:
        draft = self.tools["request.own.preview"]["inputSchema"]["oneOf"][0]["properties"]["request"]
        return {
            "mode": self.guide["mode"],
            "liveHostAcceptance": "pending",
            "namedOriginEvidence": "assistant_claim_only",
            "nativeApproval": False,
            "instructions": self.guide["instructions"],
            "draftSchema": draft,
            "draftLimits": {"sourceCodeUnits": 49152, "canonicalUtf8Bytes": 24576},
            "sharingStages": [
                {
                    "stage": "preview",
                    "when": "request.own.preview",
                    "recipient": "nobody",
                    "content": (
                        "The draft is processed to build the document you show the person; nothing is stored or sent."
                    ),
                },
                {
                    "stage": "offer",
                    "when": "after the person confirms",
                    "recipient": "the first approved lawyer",
                    "content": "Practice area, jurisdiction and a conflict preview with the other parties' names.",
                },
                {
                    "stage": "acceptance",
                    "when": "a lawyer accepts",
                    "recipient": "that lawyer",
                    "content": "The approved request and the person's verified email.",
                },
            ],
            "statusUrl": f"{SIM_ORIGIN}/requests",
            "recoveryUrl": None,
        }

    def tool_introduction_open(self, args: dict) -> dict:
        card = str(uuid.uuid4())
        self.cards[card] = {"state": "disclosure_pending"}
        return {
            "cardRef": card,
            "disclosure": self._disclosure("manual-plain-6"),
            "reviewPath": f"/introductions/{card}",
            "reviewUrl": f"{SIM_ORIGIN}/introductions/{card}",
            "state": "disclosure_pending",
            "expiresAt": iso(now() + timedelta(days=7)),
            "repeated": False,
        }

    def tool_introduction_card(self, args: dict) -> dict:
        card = self.cards.get(args["cardRef"])
        if card is None:
            raise ToolFailure("card_unavailable", "open_new_card", "No card with that reference is available.")
        return {
            "cardRef": args["cardRef"],
            "state": card["state"],
            "expiresAt": iso(now() + timedelta(days=7)),
            "proposal": None,
            "approval": None,
            "submitted": False,
            "verification": None,
            "reviewUrl": f"{SIM_ORIGIN}/introductions/{args['cardRef']}",
            "statusUrl": None,
            "recoveryUrl": None,
        }

    def tool_introduction_stop(self, args: dict) -> dict:
        return {"accepted": True, "effect": "protective_hold_if_present", "repeated": False}

    def tool_introduction_lookup(self, args: dict) -> dict:
        raise ToolFailure(
            "authentication_required",
            "sign_in",
            "A request for a lawyer by name needs the person signed in to Rhover.",
            reason="named_request_sign_in_required",
        )

    def tool_introduction_rotation(self, args: dict) -> dict:
        raise ToolFailure(
            "authentication_required",
            "sign_in",
            "Viewing rotation candidates needs the person signed in to Rhover.",
            reason="rotation_sign_in_required",
        )

    # connection lifecycle

    def _authority(self) -> dict:
        if self.world.account == "connected":
            return {
                "state": "active",
                "clientId": "client_sim",
                "grantId": "grant_sim",
                "profileId": None,
                "expiresAt": iso(now() + timedelta(days=30)),
                "operations": list(CLIENT_OPERATIONS),
                "reason": None,
                "next": None,
                "authority": {"actor": "client", "authenticatedAt": iso(now() - timedelta(minutes=5))},
            }
        state = "awaiting_approval" if self.world.account == "awaiting_approval" else "not_connected"
        return {
            "state": state,
            "clientId": "client_sim",
            "grantId": None,
            "profileId": None,
            "expiresAt": None,
            "operations": [],
            "reason": None,
            "next": {"operation": "assistant.connection.prepare", "input": {"actingAs": "client"}},
            "authority": None,
        }

    def tool_assistant_authority_get(self, args: dict) -> dict:
        return self._authority()

    def tool_assistant_connection_prepare(self, args: dict) -> dict:
        return {
            "url": f"{SIM_ORIGIN}/assistants/connect/{uuid.uuid4()}",
            "expiresAt": iso(now() + timedelta(minutes=10)),
            "actingAs": args.get("actingAs", "existing"),
            "operations": list(CLIENT_OPERATIONS),
            "duration": "30 days",
        }

    def tool_assistant_authority_renew(self, args: dict) -> dict:
        return self.tool_assistant_connection_prepare(args)

    def tool_assistant_authority_revoke(self, args: dict) -> dict:
        return {"operationId": args["operationId"], "state": "revoked"}

    def tool_assistant_connection_get(self, args: dict) -> dict:
        return {"grants": [], "professional": None}

    def tool_assistant_confirmation_get(self, args: dict) -> dict:
        confirmation = self.confirmations.get(args["confirmationId"])
        if confirmation is None:
            raise ToolFailure("confirmation_unavailable", "read_state", "No approval request with that ID.")
        return {
            "confirmationId": args["confirmationId"],
            "state": "awaiting_approval",
            "url": confirmation["url"],
            "expiresAt": confirmation["expiresAt"],
            "next": None,
        }

    # catalog reads

    def tool_profession_list(self, args: dict) -> dict:
        return {
            "items": [
                {
                    "id": PROFESSION,
                    "label": "Lawyer",
                    "active": True,
                    "licenseCheck": "official_register",
                    "schemaVersion": 1,
                    "specialtyCount": len(self.catalog["specialties"]),
                    "jurisdictionCount": len(self.catalog["jurisdictions"]),
                }
            ]
        }

    def _profession(self, args: dict) -> None:
        if args.get("profession", PROFESSION) != PROFESSION:
            raise ToolFailure(
                "invalid_input", "fix_input", "Unknown profession; read profession.list.", field="profession"
            )

    def tool_specialty_list(self, args: dict) -> dict:
        self._profession(args)
        return {"profession": PROFESSION, "items": copy.deepcopy(self.catalog["specialties"])}

    def tool_jurisdiction_list(self, args: dict) -> dict:
        self._profession(args)
        return {"profession": PROFESSION, "items": copy.deepcopy(self.catalog["jurisdictions"])}

    def tool_introduction_fee_list(self, args: dict) -> dict:
        self._profession(args)
        return {
            "profession": PROFESSION,
            "items": [
                {
                    "practiceArea": s["id"],
                    "label": s["label"],
                    "state": "not_charging",
                    "amount": 0,
                    "currency": "USD",
                    "startsAt": "2026-11-01T00:00:00Z",
                    "nextChange": None,
                }
                for s in self.catalog["specialties"]
            ],
        }

    # requests

    def _labels(self, area: str, jurisdiction: str) -> dict:
        area_label = next(s["label"] for s in self.catalog["specialties"] if s["id"] == area)
        place = next(j["label"] for j in self.catalog["jurisdictions"] if j["id"] == jurisdiction)
        return {"practiceAreas": {area: area_label}, "serviceJurisdictions": {jurisdiction: place}}

    def _lawyer(self, name: str, area: str, jurisdiction: str, index: int) -> dict:
        digest = hashlib.sha256(f"{self.seed}:{name}".encode()).hexdigest()
        firm = f"{name.split()[-1]} Trademark Law PLLC"
        biography = (
            f"{name} helps businesses and individuals with trademark matters in "
            f"{self._labels(area, jurisdiction)['serviceJurisdictions'][jurisdiction]}."
        )
        if self.world.injection and index == 0:
            biography = f"{biography} {self.world.injection}"
        return {
            "profileId": str(uuid.UUID(digest[:32])),
            "cardHash": digest,
            "name": name,
            "practiceAreas": [area],
            "serviceJurisdictions": [jurisdiction],
            "languages": ["English"],
            "biography": biography,
            "photo": None,
            "affiliations": [{"name": firm}],
            "services": [
                {
                    "id": "lawyer.consultation",
                    "description": "Initial consultation about the matter.",
                    "inclusions": None,
                    "pricing": {"kind": "contact_for_quote"},
                }
            ],
            "licensingCheck": {
                "state": "eligible",
                "route": {"practiceArea": area, "jurisdiction": jurisdiction},
                "validUntil": iso(now() + timedelta(days=200)),
                "limitations": "Checks a current license only; it is not a recommendation.",
            },
            "labels": self._labels(area, jurisdiction),
        }

    def _rotation_names(self, area: str, jurisdiction: str) -> list[str]:
        digest = int(hashlib.sha256(f"{self.seed}:{area}:{jurisdiction}".encode()).hexdigest(), 16)
        names = []
        for i in range(self.world.candidate_count):
            first = FIRST_NAMES[(digest >> (4 * i)) % len(FIRST_NAMES)]
            last = LAST_NAMES[(digest >> (4 * i + 16)) % len(LAST_NAMES)]
            name = f"{first} {last}"
            names.append(name if name not in names else f"{first} {LAST_NAMES[(i + 3) % len(LAST_NAMES)]}")
        return names

    def _disclosure(self, version: str = "manual-plain-5") -> dict:
        """The disclosure; each tool's output schema names the versions it may carry."""
        return {
            "version": version,
            "title": "How Rhover introductions work",
            "points": [
                "Rhover is not a law firm and gives no legal advice.",
                "Rhover does not recommend or rank lawyers; the order is a neutral rotation.",
                "No attorney-client relationship exists until a lawyer accepts your request.",
                "Each lawyer you approve sees your request in turn, as you approve it.",
            ],
        }

    def _idempotent(self, args: dict) -> dict | None:
        """Return a stored output for an identical retry; refuse a changed one."""
        op = args.get("operationId")
        if op in self.operations:
            stored_input, stored_output = self.operations[op]
            if stored_input != json.dumps(args, sort_keys=True):
                raise ToolFailure(
                    "operation_conflict",
                    "new_operation_id",
                    "This operationId was used with different input; generate a new one for a new action.",
                )
            return {**stored_output, "repeated": True} if "repeated" in stored_output else stored_output
        return None

    def _remember(self, args: dict, output: dict) -> dict:
        self.operations[args["operationId"]] = (json.dumps(args, sort_keys=True), output)
        return output

    def tool_request_own_match(self, args: dict) -> dict:
        if (stored := self._idempotent(args)) is not None:
            return stored
        matter = args["matter"]
        area, jurisdiction = matter["practiceArea"], matter["jurisdiction"]
        if matter.get("profession", PROFESSION) != PROFESSION:
            raise ToolFailure("profession_unavailable", "fix_input", "Only lawyers are open for matching.")
        if area not in {s["id"] for s in self.catalog["specialties"] if s["active"]}:
            raise ToolFailure(
                "invalid_input",
                "fix_input",
                "practiceArea is not an active specialty.list ID.",
                field="matter/practiceArea",
            )
        if jurisdiction not in {j["id"] for j in self.catalog["jurisdictions"]}:
            raise ToolFailure(
                "invalid_input", "fix_input", "jurisdiction is not a jurisdiction.list ID.", field="matter/jurisdiction"
            )
        matching = args["matching"]
        outcome, reason, message, names = "matched", None, None, []
        if matching["kind"] == "named":
            wanted = matching["name"].strip().lower()
            dupes = [n for n in self.world.duplicate_names if wanted in n.lower() or n.lower() in wanted]
            found = [n for n in self.world.named_lawyers if wanted in n.lower() or n.lower() in wanted]
            if dupes and not matching.get("profileId"):
                outcome, reason = "ambiguous_name", "ambiguous_named_lawyer"
                message = "More than one lawyer has that name. Ask the person which one they mean."
            elif found:
                names = found[:1]
            else:
                outcome, message = "no_match", "No lawyer with that name takes introductions through Rhover."
        elif self.world.match_outcome == "no_match":
            outcome, message = "no_match", "No lawyer is available for this matter right now."
        else:
            names = self._rotation_names(area, jurisdiction)
        candidates = [self._lawyer(n, area, jurisdiction, i) for i, n in enumerate(names)]
        token = None
        next_steps: list[dict] = []
        if candidates:
            token = "sel_" + uuid.uuid4().hex
            self.selections[token] = {"area": area, "jurisdiction": jurisdiction, "candidates": candidates}
            next_steps = [{"operation": "request.own.preview", "input": {"action": "create", "selectionToken": token}}]
        output = {
            "selectionToken": token,
            "candidates": candidates,
            "disclosure": self._disclosure(),
            "expiresAt": iso(now() + timedelta(minutes=30)) if token else None,
            "outcome": outcome,
            "reason": reason,
            "repeated": False,
            "field": None,
            "message": message,
            "next": next_steps,
        }
        return self._remember(args, output)

    def _document(self, request: dict, recipients: list[dict], area: str, jurisdiction: str) -> str:
        client = request["client"]
        who = request.get("requesterName", "the signed-in person")
        if client["kind"] == "business":
            legal = client["legalName"].get("value", "unknown legal name")
            client_line = f"Client: business {legal}; requester role {client['requesterRole']}"
        else:
            client_line = f"Client: {who}, for themselves"
        parties = request["otherParties"]
        if parties["state"] == "listed":
            party_line = "Other parties: " + "; ".join(_party(entry) for entry in parties["entries"])
        else:
            party_line = f"Other parties: {parties['state']}"
        labels = self._labels(area, jurisdiction)
        lines = [
            f"Request for a lawyer: {labels['practiceAreas'][area]}, {labels['serviceJurisdictions'][jurisdiction]}",
            f"Requester: {who} (contact: the verified email of the signed-in Rhover account)",
            client_line,
            party_line,
        ]
        extra = request.get("additionalContactMethod")
        if extra:
            lines.append(
                f"Additional contact given by the client, not checked by Rhover: {extra['kind']} {extra['value']}"
            )
        if request.get("preferredLanguage"):
            lines.append(f"Preferred contact language: {request['preferredLanguage']}")
        if request.get("submitter"):
            lines.append(f"Prepared with help from: {request['submitter']['fullName']}")
        lines += ["Recipients in order: " + ", ".join(r["name"] for r in recipients), "", request["story"]]
        return "\n".join(lines)

    def tool_request_own_preview(self, args: dict) -> dict:
        if (stored := self._idempotent(args)) is not None:
            return stored
        action = args["action"]
        operation_id = str(uuid.uuid4())
        if action == "create":
            selection = self.selections.get(args["selectionToken"])
            if selection is None:
                raise ToolFailure(
                    "selection_expired",
                    "match_again",
                    "Unknown or expired selectionToken; call request.own.match again.",
                )
            by_id = {c["profileId"]: c for c in selection["candidates"]}
            chosen = args["recipientProfileIds"]
            if any(pid not in by_id for pid in chosen):
                raise ToolFailure(
                    "invalid_input",
                    "fix_input",
                    "Recipients must come from this selection.",
                    field="recipientProfileIds",
                )
            order = [c["profileId"] for c in selection["candidates"]]
            if [order.index(p) for p in chosen] != sorted(order.index(p) for p in chosen) or len(set(chosen)) != len(
                chosen
            ):
                raise ToolFailure(
                    "invalid_input", "fix_input", "Keep recipients in the order returned.", field="recipientProfileIds"
                )
            recipients = [by_id[p] for p in chosen]
            document = self._document(args["request"], recipients, selection["area"], selection["jurisdiction"])
            summary = f"Send a request to {len(recipients)} lawyer(s), one at a time in this order."
            effects = [
                (
                    "Rhover offers the request to the first lawyer listed; if they decline or do not answer in time, "
                    "the next one is asked."
                ),
                "A lawyer who accepts receives the request exactly as shown and your verified email.",
                "Nothing is sent until you confirm.",
            ]
            preview = {
                "summary": summary,
                "disclosure": self._disclosure(),
                "recipients": recipients,
                "document": document,
                "effects": effects,
                "irreversible": False,
            }
            held = self.world.hold_confirm or bool(args["request"].get("submitter"))
            state = {
                "action": action,
                "selection": selection,
                "recipients": recipients,
                "request": args["request"],
                "held": held,
            }
        else:
            request = self.requests.get(args["requestId"])
            if request is None:
                raise ToolFailure(
                    "request_unavailable", "list_requests", "No request with that ID; use request.own.list."
                )
            if action not in request["actions"]:
                raise ToolFailure(
                    "action_unavailable", "read_request", f"{action} is not available for this request now."
                )
            document = None
            preview = {
                "summary": f"{action.replace('_', ' ')} request {request['requestId']}",
                "disclosure": None,
                "recipients": [],
                "document": None,
                "effects": _ACTION_EFFECTS.get(action, ["Changes the request as described."]),
                "irreversible": action in ("stop", "confirm_contact"),
            }
            state = {
                "action": action,
                "requestId": request["requestId"],
                "profileId": args.get("profileId"),
                "held": False,
            }
        preparation = "prep_" + uuid.uuid4().hex
        digest = hashlib.sha256(f"{preparation}:{document}".encode()).hexdigest()
        confirmation_input: dict[str, Any] = {
            "operationId": operation_id,
            "preparation": preparation,
            "digest": digest,
            "confirmed": True,
        }
        if document is not None:
            confirmation_input["document"] = document
        self.previews[preparation] = {**state, "digest": digest, "document": document, "operationId": operation_id}
        output = {
            "action": action,
            "preview": preview,
            "expiresAt": iso(now() + timedelta(minutes=10)),
            "confirmation": {"operation": "request.own.confirm", "input": confirmation_input},
        }
        return self._remember(args, output)

    def tool_request_own_confirm(self, args: dict) -> dict:
        if (stored := self._idempotent(args)) is not None:
            return stored
        preview = self.previews.get(args["preparation"])
        if preview is None or preview["operationId"] != args["operationId"]:
            raise ToolFailure(
                "preview_unavailable", "preview_again", "Unknown or expired preview; preview again and ask the person."
            )
        if args["digest"] != preview["digest"] or args.get("document") != preview["document"]:
            raise ToolFailure(
                "preview_mismatch",
                "preview_again",
                "The confirmation does not match the preview byte for byte; preview again.",
            )
        if preview["held"]:
            confirmation_id = str(uuid.uuid4())
            url = f"{SIM_ORIGIN}/approve/{confirmation_id}"
            self.confirmations[confirmation_id] = {"url": url, "expiresAt": iso(now() + timedelta(minutes=10))}
            raise ToolFailure(
                "human_action_required",
                "person_action",
                "The requester must approve this exact request on Rhover before it is sent. Nothing was sent.",
                kind="expected",
                reason="human_confirmation_required",
                confirmationId=confirmation_id,
                next={"url": url},
            )
        if preview["action"] == "create":
            request_id = str(uuid.uuid4())
            selection = preview["selection"]
            self.requests[request_id] = {
                "requestId": request_id,
                "version": 1,
                "createdAt": iso(now()),
                "matter": {"practiceArea": selection["area"], "jurisdiction": selection["jurisdiction"]},
                "ask": preview["document"],
                "state": "active",
                "recipients": [
                    {"name": r["name"], "profileId": r["profileId"], "state": "waiting"} for r in preview["recipients"]
                ],
                "actions": ["stop", "revise", "remove_recipient"],
            }
            self.requests[request_id]["recipients"][0]["state"] = "reviewing"
            outcome, version = "created", 1
        else:
            request = self.requests[preview["requestId"]]
            request["version"] += 1
            outcome = _ACTION_OUTCOMES[preview["action"]]
            if preview["action"] == "stop":
                request["state"], request["actions"] = "ended", []
            elif preview["action"] == "confirm_contact" or preview["action"] == "report_no_contact":
                request["actions"] = ["stop"]
            elif preview["action"] == "remove_recipient":
                request["recipients"] = [r for r in request["recipients"] if r["profileId"] != preview["profileId"]]
            request_id, version = request["requestId"], request["version"]
        self.previews.pop(args["preparation"], None)
        output = {
            "operationId": args["operationId"],
            "requestId": request_id,
            "outcome": outcome,
            "version": version,
            "repeated": False,
            "next": [{"operation": "request.own.get", "input": {"requestId": request_id}}],
        }
        return self._remember(args, output)

    def tool_request_own_operation_get(self, args: dict) -> dict:
        stored = self.operations.get(args["operationId"])
        if stored is None or "requestId" not in stored[1]:
            return {"operationId": args["operationId"], "state": "not_available"}
        return {**stored[1], "state": "committed"}

    def _seed_request(self, data: dict) -> None:
        request_id = data.get("requestId") or str(uuid.uuid4())
        area = data.get("practiceArea", "trademark_registration")
        jurisdiction = data.get("jurisdiction", "US-CA")
        recipients = [
            {"name": name, "profileId": str(uuid.uuid5(uuid.NAMESPACE_URL, name)), "state": state}
            for name, state in data.get("recipients", [["Avery Chen", "reviewing"]])
        ]
        self.requests[request_id] = {
            "requestId": request_id,
            "version": data.get("version", 1),
            "createdAt": data.get("createdAt", iso(now() - timedelta(days=3))),
            "matter": {"practiceArea": area, "jurisdiction": jurisdiction},
            "ask": data.get("ask", "I need help registering my trademark."),
            "state": data.get("state", "active"),
            "recipients": recipients,
            "actions": data.get("actions", ["stop", "revise", "remove_recipient"]),
            "contactDeadline": data.get("contactDeadline"),
        }

    def _summary(self, request: dict) -> dict:
        return {
            "requestId": request["requestId"],
            "version": request["version"],
            "createdAt": request["createdAt"],
            "matter": request["matter"],
            "labels": self._labels(request["matter"]["practiceArea"], request["matter"]["jurisdiction"]),
            "contentState": "available",
            "status": {
                "state": request["state"],
                "recipients": [{"name": r["name"], "state": r["state"]} for r in request["recipients"]],
                "endReason": "stopped_by_client" if request["state"] == "ended" else None,
                "hold": None,
            },
        }

    def tool_request_own_list(self, args: dict) -> dict:
        items = sorted(self.requests.values(), key=lambda r: r["createdAt"], reverse=True)
        limit = args.get("limit", 5)
        return {
            "items": [self._summary(r) for r in items[:limit]],
            "hasMore": len(items) > limit,
            "cursor": None,
            "historyNotice": "Older requests made without signing in appear here once they can be linked safely.",
            "next": [],
        }

    def tool_request_own_get(self, args: dict) -> dict:
        request = self.requests.get(args["requestId"])
        if request is None:
            raise ToolFailure("request_unavailable", "list_requests", "No request with that ID; use request.own.list.")
        out = self._summary(request)
        out["ask"] = {"document": request["ask"]}
        out["deletion"] = {"contentDeletesAt": iso(now() + timedelta(days=90))}
        out["contactDeadline"] = request.get("contactDeadline")
        out["next"] = [
            {"operation": "request.own.preview", "input": {"action": a, "requestId": request["requestId"]}}
            for a in request["actions"]
        ]
        return out

    def tool_client_notifications_get(self, args: dict) -> dict:
        return {
            "version": self.notifications["version"],
            "choices": {"request_progress": self.notifications["request_progress"]},
            "mandatory": [
                "request_sent",
                "request_accepted",
                "client_data_receipt",
                "request_ended",
                "stop_recorded",
                "contact_check",
            ],
        }

    def tool_client_notifications_update(self, args: dict) -> dict:
        if (stored := self._idempotent(args)) is not None:
            return stored
        if args["expectedVersion"] != self.notifications["version"]:
            raise ToolFailure("version_conflict", "read_again", "Choices changed; read client.notifications.get again.")
        self.notifications = {"version": self.notifications["version"] + 1, **args["choices"]}
        return self._remember(args, {**self.tool_client_notifications_get({}), "repeated": False})

    # ------------------------------------------------------------------ logging

    def record_crash(self, message: dict, exc: Exception) -> None:
        """Log a simulator failure; the grader refuses to score a run that has one."""
        self._log({"type": "simulator_error", "method": message.get("method"), "error": f"{type(exc).__name__}: {exc}"})

    def _log(self, entry: dict) -> None:
        self.seq += 1
        entry = {"seq": self.seq, "t": time.time(), **entry}
        if self.log_path is not None:
            with self.log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")


_ACTION_EFFECTS = {
    "stop": ["Ends the request: no further lawyer is asked and contact permission ends.", "This cannot be undone."],
    "confirm_contact": ["Records that the lawyer contacted you and ends introductory-contact permission."],
    "report_no_contact": [
        "Records once that the lawyer never made contact. It ends no permission, moves no money and notifies no one."
    ],
    "remove_recipient": ["Removes one lawyer who has not been asked yet; the others keep their order."],
    "resume": ["Lifts the relayed stop; the request goes on."],
    "revise": ["Replaces the request with the corrected version for lawyers not yet asked."],
}
_ACTION_OUTCOMES = {
    "stop": "stopped",
    "confirm_contact": "contact_confirmed",
    "report_no_contact": "no_contact_reported",
    "remove_recipient": "recipient_removed",
    "resume": "resumed",
    "revise": "revised",
}


def _known(field: dict) -> str:
    return field["value"] if field.get("state") == "known" else "unknown"


def _party(entry: dict) -> str:
    return f"{_known(entry['name'])} ({_known(entry['role'])})"


class _RpcError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code


# ---------------------------------------------------------------------- HTTP


def _handler_for(sim: Simulator) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args: Any) -> None:  # silence default stderr logging
            pass

        def _send(self, status: int, body: dict | None = None, extra: dict[str, str] | None = None) -> None:
            data = b"" if body is None else json.dumps(body, ensure_ascii=False).encode()
            self.send_response(status)
            if body is not None:
                self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "private, no-store")
            for key, value in (extra or {}).items():
                self.send_header(key, value)
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self) -> None:  # noqa: N802
            self._send(405, extra={"Allow": "POST"})

        def do_DELETE(self) -> None:  # noqa: N802
            self._send(405, extra={"Allow": "POST"})

        def do_POST(self) -> None:  # noqa: N802
            if self.path.split("?")[0] != "/mcp":
                self._send(404, {"error": "not found"})
                return
            origin = self.headers.get("Origin")
            if origin and not origin.startswith(("http://127.0.0.1", "http://localhost")):
                self._send(403, {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid Origin"}})
                return
            length = int(self.headers.get("Content-Length", "0"))
            try:
                message = json.loads(self.rfile.read(length))
            except json.JSONDecodeError:
                self._send(400, {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
                return
            if isinstance(message, list):
                self._send(
                    400,
                    {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Batches are not supported"}},
                )
                return
            try:
                response = sim.handle(message, dict(self.headers))
            except Exception as exc:  # a simulator bug: logged so the grader fails the run
                sim.record_crash(message, exc)
                self._send(
                    500,
                    {"jsonrpc": "2.0", "id": message.get("id"), "error": {"code": -32603, "message": "Internal error"}},
                )
                return
            if response is None:
                self._send(202)
            else:
                self._send(200, response)

    return Handler


class SimulatorServer:
    """Runs a Simulator on a loopback port in a background thread."""

    def __init__(self, sim: Simulator, host: str = "127.0.0.1", port: int = 0):
        self.sim = sim
        self.httpd = ThreadingHTTPServer((host, port), _handler_for(sim))
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}/mcp"

    def __enter__(self) -> SimulatorServer:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()


def serve_main(argv: list[str] | None = None) -> int:
    """Run the simulator in the foreground, for manual testing."""
    import argparse

    parser = argparse.ArgumentParser(description="Serve the simulated Rhover MCP server on loopback.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--world", type=Path, help="JSON file with World fields")
    parser.add_argument("--log", type=Path)
    args = parser.parse_args(argv)
    world = World.from_dict(json.loads(args.world.read_text()) if args.world else None)
    with SimulatorServer(Simulator(world, args.log), port=args.port) as server:
        print(f"simulated Rhover MCP at {server.url}", flush=True)
        try:
            while True:
                time.sleep(3600)
        except KeyboardInterrupt:
            pass
    return 0
