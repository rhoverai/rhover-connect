"""The webhook signing scheme. PROVISIONAL until Rhover's design note D-285 is approved.

Rhover has not published its webhook signing scheme yet. This module holds
the one scheme the plan proposes, the Standard Webhooks scheme
(https://www.standardwebhooks.com), isolated so that D-285 can replace it
without changing ``rhover.webhooks.verify``:

- headers ``webhook-id``, ``webhook-timestamp`` (Unix seconds) and
  ``webhook-signature``, a space-separated list of ``v1,<base64 signature>``;
- the signature is HMAC-SHA256 over ``<id>.<timestamp>.<raw body>`` with the
  secret's key bytes (the base64 text after ``whsec_``).

Nothing here is a promise of Rhover's API.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac

NAME = "standard-webhooks-v1"
PROVISIONAL = True
SECRET_PREFIX = "whsec_"
ID_HEADER = "webhook-id"
TIMESTAMP_HEADER = "webhook-timestamp"
SIGNATURE_HEADER = "webhook-signature"
VERSION = "v1"


class SchemeError(ValueError):
    """A malformed secret or signature header."""


def secret_key(secret: str) -> bytes:
    if not isinstance(secret, str) or not secret.startswith(SECRET_PREFIX):
        raise SchemeError(f"the webhook secret must start with {SECRET_PREFIX}")
    try:
        key = base64.b64decode(secret[len(SECRET_PREFIX) :], validate=True)
    except (binascii.Error, ValueError) as exc:
        raise SchemeError("the webhook secret is not valid base64 after whsec_") from exc
    if len(key) < 24:
        raise SchemeError("the webhook secret is too short")
    return key


def signature(key: bytes, msg_id: str, timestamp: int, payload: bytes) -> str:
    """The ``v1,<base64>`` signature of one delivery."""
    signed = msg_id.encode() + b"." + str(timestamp).encode() + b"." + payload
    digest = hmac.new(key, signed, hashlib.sha256).digest()
    return f"{VERSION},{base64.b64encode(digest).decode()}"


def matches(key: bytes, msg_id: str, timestamp: int, payload: bytes, header: str) -> bool:
    """Whether any ``v1`` signature in the header is this delivery's (constant time)."""
    expected = signature(key, msg_id, timestamp, payload).split(",", 1)[1].encode()
    found = False
    for candidate in header.split():
        version, _, value = candidate.partition(",")
        if version != VERSION or not value:
            continue
        # Compare every candidate, so timing does not reveal which one matched.
        found = hmac.compare_digest(expected, value.encode()) or found
    return found
