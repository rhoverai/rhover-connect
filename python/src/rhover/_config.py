"""Credentials, environments and the API origin."""

from __future__ import annotations

import ipaddress
import os
import re
import sys
import uuid
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

from ._errors import ConfigurationError

#: Rhover's production API origin (the MCP server and the HTTP API share it).
LIVE_ORIGIN = "https://mcp.rhover.ai"
DEFAULT_TIMEOUT = 30.0
DEFAULT_MAX_RETRIES = 2

# rho_<live|test>_<sk|pk>_ and 43 base62 characters (32 random bytes).
_KEY = re.compile(r"^rho_(live|test)_(sk|pk)_[0-9A-Za-z]{43}$")
_KEY_START = re.compile(r"^rho_(live|test)_")

Mode = Literal["live", "test"]


@dataclass(frozen=True)
class AppKey:
    """What a key's text says: its mode (environment) and kind."""

    mode: Mode
    kind: Literal["secret", "publishable"]


def parse_key(key: str) -> AppKey:
    """Read a key's mode and kind; never echoes the key in an error."""
    if not isinstance(key, str) or not key:
        raise ConfigurationError("No secret key: pass secret_key=... or set RHOVER_SECRET_KEY.")
    key = key.strip()
    match = _KEY.match(key)
    if not match:
        start = _KEY_START.match(key)
        shown = start.group(0) + "..." if start else "a value that is not a Rhover key"
        raise ConfigurationError(
            f"The secret key is malformed ({shown}). A Rhover app key is rho_live_sk_ or rho_test_sk_ followed "
            "by 43 letters and digits; copy it again from the developer console."
        )
    mode, kind = match.group(1), match.group(2)
    return AppKey(mode="live" if mode == "live" else "test", kind="secret" if kind == "sk" else "publishable")


def in_browser() -> bool:
    """Whether this Python runs inside a web page (Pyodide, PyScript)."""
    return sys.platform == "emscripten"


def refuse_browser(what: str) -> None:
    if in_browser():
        raise ConfigurationError(
            f"Refusing to use {what} in a browser: anyone who opens the page could read it. "
            "Call Rhover from your server; web pages use Rhover's embeddable components instead."
        )


def resolve_base_url(base_url: str | None, mode: Mode, *, credential: str) -> str:
    """The API origin to call: given, from RHOVER_BASE_URL, or production for live credentials."""
    chosen = base_url if base_url is not None else os.environ.get("RHOVER_BASE_URL") or None
    if chosen is None:
        if mode == "live":
            return LIVE_ORIGIN
        raise ConfigurationError(
            f"A test {credential} works only on Rhover's sandbox. Pass base_url=... (or set RHOVER_BASE_URL) "
            "to the sandbox API origin shown in the developer console."
        )
    url = check_base_url(chosen)
    if mode == "test" and url == LIVE_ORIGIN:
        raise ConfigurationError(
            f"A test {credential} (rho_test_) cannot call production ({LIVE_ORIGIN}); use the sandbox API "
            "origin, or a live key."
        )
    return url


def check_base_url(url: str) -> str:
    """An https origin (optionally with a path prefix), or http on a loopback address for local mocks."""
    parts = urlsplit(url.strip())
    host = parts.hostname or ""
    if parts.scheme not in ("http", "https") or not host:
        raise ConfigurationError(f"base_url must be an http(s) URL, got {url!r}.")
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ConfigurationError("base_url may not carry user information, a query or a fragment.")
    if parts.scheme == "http" and not _loopback(host):
        raise ConfigurationError(
            "base_url must use https: credentials are never sent over plain http except to this machine (loopback)."
        )
    try:
        port = parts.port
    except ValueError:
        raise ConfigurationError(f"base_url must be an http(s) URL, got {url!r}.") from None
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and port != {"http": 80, "https": 443}[parts.scheme]:
        netloc = f"{netloc}:{port}"
    return f"{parts.scheme}://{netloc}{parts.path.rstrip('/')}"


def _loopback(host: str) -> bool:
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def new_operation_id() -> str:
    """A fresh operationId (a random UUID, version 4) for a new action.

    Reuse it only to repeat the identical request: Rhover answers a repeat
    with the first result instead of acting twice.
    """
    return str(uuid.uuid4())
