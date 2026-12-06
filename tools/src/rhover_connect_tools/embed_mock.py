"""The embed routes of the local mock: what Rhover's web components call from a browser.

Rhover's partner OpenAPI document does not describe the two browser routes of
Rhover Connect's embeds (design note D-284, CONTRACT 7.g.17c), so this module
reproduces them from the contract the API states in prose:

- ``OPTIONS`` on ``/v1/embed/catalog`` and ``/v1/embed/handoffs`` answers any
  syntactically valid ``https://host[:port]`` ``Origin`` with 204 and the fixed
  CORS headers, never credentials; it grants nothing.
- ``GET /v1/embed/catalog?profession=<id>`` and ``POST /v1/embed/handoffs``
  take a publishable key in ``Rhover-Publishable-Key`` (or, for the handoff, a
  Website link's public reference in the body), the script's version in
  ``Rhover-Embed-Version``, no ``Cookie`` and no ``Authorization``, and
  answer with CORS headers only once the ``Origin`` is one of the app's
  origins (or the Website link's ``websiteOrigin``). Every refusal before that
  check carries no CORS headers, so a browser cannot read it.
- ``GET /start/{handoffId}`` stands in for the page on Rhover's website that a
  handoff address opens: it shows the handoff and changes nothing.

One deliberate difference from Rhover: the mock admits ``http://localhost`` and
``http://127.0.0.1`` origins in both environments (Rhover's sandbox admits
them, production only https), so the examples and browser tests run on this
machine without certificates. The data is fictional.

Tests configure it through ``POST /__mock/embed`` (see ``EmbedConfig.update``).
"""

from __future__ import annotations

import html
import json
import re
import secrets
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qsl, urlsplit

CATALOG_PATH = "/v1/embed/catalog"
HANDOFFS_PATH = "/v1/embed/handoffs"
PATHS = (CATALOG_PATH, HANDOFFS_PATH)
MAX_BODY = 2048
BASE62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"
HANDOFF_ID = re.compile(r"^hof_[0-9A-Za-z]{43}$")
VERSION = re.compile(r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$")
CATALOG_ID = re.compile(r"^[a-z][a-z0-9_]{1,63}$")
UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
HTTPS_ORIGIN = re.compile(r"^https://[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)*(:[1-9]\d{0,4})?$")
LOOPBACK_ORIGIN = re.compile(r"^http://(localhost|127\.0\.0\.1)(:[1-9]\d{0,4})?$")
PK = re.compile(r"^rho_(live|test)_(sk|pk)_[0-9A-Za-z]{43}$")
KEY_MODE = re.compile(r"^rho_(live|test)_")
ALLOW_HEADERS = "Content-Type, Rhover-Publishable-Key, Rhover-Embed-Version, Rhover-Contract-Version"
USED = "This link was already used. Go back to the site you came from and start again."


def valid_origin(origin: str | None) -> bool:
    """A syntactically valid origin the preflight answers (https, or loopback http here)."""
    return bool(origin) and bool(HTTPS_ORIGIN.match(origin or "") or LOOPBACK_ORIGIN.match(origin or ""))


def cors(origin: str) -> dict[str, str]:
    return {"Access-Control-Allow-Origin": origin, "Vary": "Origin", "Access-Control-Expose-Headers": "Retry-After"}


def refusal(status: int, code: str, reason: str, message: str, headers: dict | None = None, **extra: Any):
    error: dict[str, Any] = {"code": code, "reason": reason, "message": message, "recovery": message}
    error.update({k: v for k, v in extra.items() if v is not None})
    out = dict(headers or {})
    if code == "rate_limited":
        out["Retry-After"] = str(error.setdefault("retryAfterSeconds", 30))
    return status, {"ok": False, "error": error}, out


@dataclass
class WebsiteLink:
    origin: str
    target: str  # professional | firm
    label: str
    enabled: bool = True


@dataclass
class EmbedConfig:
    """What the embed routes know: the app's origins and status, Website links, withdrawn versions."""

    app_origins: list[str] = field(default_factory=list)
    app_status: str = "active"  # active | suspended | revoked | partner_inactive | partner_terms_required
    links: dict[str, WebsiteLink] = field(default_factory=dict)
    withdrawn: set[str] = field(default_factory=set)
    website: str | None = None

    def update(self, spec: dict) -> None:
        """Apply ``{"appOrigins", "appStatus", "websiteLinks", "withdrawnVersions", "website"}`` (each optional).

        ``websiteLinks`` maps a public reference (a UUID) to
        ``{"origin", "target": "professional"|"firm", "label", "enabled"}``.
        """
        if "appOrigins" in spec:
            self.app_origins = list(spec["appOrigins"])
        if "appStatus" in spec:
            self.app_status = spec["appStatus"]
        if "websiteLinks" in spec:
            self.links = {ref.lower(): WebsiteLink(**link) for ref, link in spec["websiteLinks"].items()}
        if "withdrawnVersions" in spec:
            self.withdrawn = set(spec["withdrawnVersions"])
        if "website" in spec:
            self.website = spec["website"]


APP_STATUS = {
    "suspended": "app_suspended",
    "revoked": "app_revoked",
    "partner_inactive": "partner_inactive",
    "partner_terms_required": "partner_terms_required",
}


def new_handoff_id() -> str:
    return "hof_" + "".join(secrets.choice(BASE62) for _ in range(43))


class Embed:
    """The embed routes, answering (status, body, headers) like ``MockServer.answer``."""

    def __init__(self, mode: str, catalog: dict, now: Any, iso: Any) -> None:
        self.mode = mode
        self.catalog = catalog
        self.now = now
        self.iso = iso
        self.config = EmbedConfig()
        self.handoffs: dict[str, dict] = {}
        # The website origin handoff addresses point at: the mock's own URL (its /start stand-in) unless configured.
        self.website = ""

    # -- handoffs (shared with the app route handoff.create) ----------------
    def create(self, source: dict, inp: dict) -> dict:
        handoff_id = new_handoff_id()
        self.handoffs[handoff_id] = {"source": source, "input": inp}
        return {
            "handoffId": handoff_id,
            "url": f"{self.config.website or self.website}/start/{handoff_id}",
            "expiresAt": self.iso(self.now + timedelta(minutes=30)),
        }

    def check_catalog_ids(self, inp: dict, profession: str | None) -> tuple[int, dict, dict] | None:
        """None, or the refusal for ids outside the catalog (without CORS headers; the caller adds them)."""
        if profession is not None and profession != "lawyer":
            return refusal(400, "invalid_input", "profession_unavailable", "This app cannot reach this profession.")
        area = inp.get("practiceArea")
        if area is not None and area not in {s["id"] for s in self.catalog["specialties"] if s["active"]}:
            return refusal(400, "invalid_input", "practice_area_unavailable", "Choose an active practice area.")
        where = inp.get("jurisdiction")
        if where is not None and where not in {j["id"] for j in self.catalog["jurisdictions"]}:
            return refusal(400, "invalid_input", "jurisdiction_unavailable", "Choose a jurisdiction of the profession.")
        return None

    # -- the browser routes -------------------------------------------------
    def preflight(self, path: str, headers: dict[str, str]) -> tuple[int, Any, dict]:
        parts = urlsplit(path)
        origin = headers.get("origin")
        if parts.path not in PATHS or not valid_origin(origin):
            return 403, None, {}
        assert origin is not None
        return (
            204,
            None,
            {
                "Access-Control-Allow-Origin": origin,
                "Vary": "Origin",
                "Access-Control-Allow-Methods": "GET, POST",
                "Access-Control-Allow-Headers": ALLOW_HEADERS,
                "Access-Control-Max-Age": "600",
            },
        )

    def answer(
        self, method: str, path: str, headers: dict[str, str], raw: bytes, fault: dict | None
    ) -> tuple[int, Any, dict]:
        parts = urlsplit(path)
        route = (method, parts.path)
        if route not in (("GET", CATALOG_PATH), ("POST", HANDOFFS_PATH)) or (method == "POST" and parts.query):
            return refusal(404, "invalid_input", "unknown_route", "No such embed route.")
        if "cookie" in headers or "authorization" in headers:
            return refusal(400, "invalid_input", "embed_credentials_refused", "Embed requests carry no credentials.")
        version = headers.get("rhover-embed-version", "")
        if not VERSION.match(version):
            return refusal(400, "invalid_input", "embed_version_required", "Send Rhover-Embed-Version.")
        inp: dict = {}
        if method == "POST":
            if headers.get("content-type", "").split(";")[0].strip() != "application/json":
                return refusal(400, "invalid_input", "content_type", "Send Content-Type: application/json.")
            if len(raw) > MAX_BODY:
                return refusal(400, "invalid_input", "body_too_large", "Send at most 2048 bytes.")
            try:
                inp = json.loads(raw)
            except ValueError:
                return refusal(400, "invalid_input", "invalid_json", "Send a JSON object.")
            if not isinstance(inp, dict):
                return refusal(400, "invalid_input", "invalid_json", "Send a JSON object.")
        key = headers.get("rhover-publishable-key")
        given_link = inp.get("websiteLink")
        link_ref = given_link.get("publicReference") if isinstance(given_link, dict) else None
        if method == "POST" and (key is None) == ("websiteLink" not in inp):
            return refusal(400, "invalid_input", "handoff_source", "Send a publishable key or a Website link.")
        if version in self.config.withdrawn:
            return refusal(403, "denied", "embed_version_withdrawn", "Update the Rhover script on this page.")
        origin = headers.get("origin")
        link: WebsiteLink | None = None
        if key is not None:
            mode = KEY_MODE.match(key)
            if mode and mode.group(1) != self.mode:
                return refusal(403, "denied", "key_environment_mismatch", "This key belongs to the other environment.")
            parsed = PK.match(key)
            if not parsed or parsed.group(2) != "pk":
                return refusal(401, "authentication_required", "authentication_required", "Use a publishable key.")
            allowed = origin is not None and origin in self.config.app_origins
        else:
            if self.mode != "live" or not isinstance(link_ref, str) or not UUID.match(link_ref.lower()):
                return refusal(403, "denied", "website_link_unavailable", "This Website link is not available.")
            link = self.config.links.get(link_ref.lower())
            if link is None or not link.enabled:
                return refusal(403, "denied", "website_link_unavailable", "This Website link is not available.")
            allowed = origin is not None and origin == link.origin
        if not allowed:
            return refusal(403, "denied", "embed_origin_not_allowed", "Add this site's origin to the app.")
        if key is not None and self.config.app_status in APP_STATUS:
            reason = APP_STATUS[self.config.app_status]
            return refusal(403, "denied", reason, "This app cannot be used right now.")
        assert origin is not None
        headers_out = cors(origin)
        if fault is not None:
            status, body, extra = fault["status"], fault["body"], fault.get("headers", {})
            return status, body, {**headers_out, **extra}
        if method == "GET":
            query = dict(parse_qsl(parts.query))
            profession = query.get("profession")
            if set(query) != {"profession"} or not CATALOG_ID.match(profession or ""):
                status, body, extra = refusal(400, "invalid_input", "invalid_input", "Send ?profession=<id>.")
                return status, body, {**headers_out, **extra}
            refused = self.check_catalog_ids({}, profession)
            if refused:
                return refused[0], refused[1], {**headers_out, **refused[2]}
            body = {
                "profession": profession,
                "specialties": {"items": self.catalog["specialties"]},
                "jurisdictions": {"profession": profession, "items": self.catalog["jurisdictions"]},
            }
            return 200, body, headers_out
        allowed_fields = {"practiceArea", "jurisdiction", "profession" if key else "websiteLink"}
        extra_fields = set(inp) - allowed_fields
        link_fields = set(inp.get("websiteLink", {})) - {"publicReference"} if link else set()
        if extra_fields or link_fields:
            field_name = sorted(extra_fields or link_fields)[0]
            status, body, extra = refusal(400, "invalid_input", "invalid_input", "Unknown field.", field=field_name)
            return status, body, {**headers_out, **extra}
        for name in ("profession", "practiceArea", "jurisdiction"):
            if name in inp and not isinstance(inp[name], str):
                status, body, extra = refusal(400, "invalid_input", "invalid_input", "Send ids as strings.", field=name)
                return status, body, {**headers_out, **extra}
        refused = self.check_catalog_ids(inp, inp.get("profession"))
        if refused:
            return refused[0], refused[1], {**headers_out, **refused[2]}
        if link is not None:
            source = {"kind": "website_link", "target": link.target, "label": link.label, "origin": origin}
        else:
            source = {"kind": "partner", "channel": "embed", "origin": origin}
        created = self.create(source, {k: v for k, v in inp.items() if k != "websiteLink"})
        return 200, created, headers_out

    # -- the website's start page (a stand-in) ------------------------------
    def start_page(self, path: str) -> tuple[int, bytes, dict] | None:
        parts = urlsplit(path)
        match = re.fullmatch(r"/start/(hof_[0-9A-Za-z]{43})", parts.path)
        if not match:
            return None
        handoff = self.handoffs.get(match.group(1))
        if handoff is None:
            text = f"<h1>Rhover</h1><p>{html.escape(USED)}</p>"
            status = 403
        else:
            source = handoff["source"]
            if source["kind"] == "website_link":
                who = f"Request an introduction to {html.escape(source['label'])}"
            else:
                who = "Request an introduction"
            preselected = ", ".join(html.escape(f"{k}={v}") for k, v in sorted(handoff["input"].items()))
            text = (
                f"<h1>{who}</h1>"
                f'<p data-testid="handoff">{html.escape(match.group(1))}</p>'
                f'<p data-testid="preselected">{preselected or "nothing preselected"}</p>'
                "<p>(The local mock's stand-in for Rhover's start page. Nothing was opened or sent.)</p>"
            )
            status = 200
        page = (
            '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Rhover start (mock)</title>'
            f"</head><body>{text}</body></html>"
        ).encode()
        return (
            status,
            page,
            {
                "Content-Type": "text/html; charset=utf-8",
                "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
                "X-Frame-Options": "DENY",
                "Referrer-Policy": "no-referrer",
            },
        )
