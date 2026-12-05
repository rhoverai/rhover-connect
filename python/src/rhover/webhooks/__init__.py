"""Verify Rhover webhook deliveries.

**Provisional.** Rhover's webhook signing scheme is being specified in design
note D-285 and is not approved yet. ``verify`` is the interface the SDK will
keep; the scheme behind it (``rhover.webhooks._scheme``, the Standard
Webhooks scheme) may change before Rhover sends its first webhook. Do not rely
on the exact headers or signature format yet.

Use the raw request body, exactly the bytes received, and reject a delivery
whenever ``verify`` raises. ``verify`` refuses deliveries whose timestamp is
more than ``tolerance`` seconds from now (replay protection); also store each
delivery's ``id`` and ignore one you have already handled, because a delivery
can arrive more than once.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .._errors import RhoverError
from . import _scheme

__all__ = ["DEFAULT_TOLERANCE", "PROVISIONAL", "WebhookDelivery", "WebhookVerificationError", "verify"]

#: Seconds a delivery's timestamp may differ from now.
DEFAULT_TOLERANCE = 300
#: True while the signing scheme awaits D-285.
PROVISIONAL = _scheme.PROVISIONAL


class WebhookVerificationError(RhoverError):
    """The delivery is not a valid, current Rhover delivery: answer 400 and do not process it.

    ``reason`` is one of ``missing_header``, ``invalid_timestamp``,
    ``timestamp_too_old``, ``timestamp_in_future``, ``invalid_signature``,
    ``invalid_secret`` or ``invalid_payload``.
    """

    def __init__(self, reason: str, message: str) -> None:
        self.reason = reason
        super().__init__(message)


@dataclass(frozen=True)
class WebhookDelivery:
    """A verified delivery."""

    id: str
    """The delivery's id: deduplicate on it."""
    timestamp: int
    """When Rhover signed it (Unix seconds)."""
    payload: Any
    """The parsed JSON body."""


def verify(
    payload: bytes | str,
    headers: Mapping[str, str],
    secret: str,
    *,
    tolerance: int = DEFAULT_TOLERANCE,
    now: float | None = None,
) -> WebhookDelivery:
    """Check a delivery's signature and timestamp and return it parsed.

    ``payload`` is the raw body; ``headers`` the request's headers (any
    case); ``secret`` the endpoint's signing secret (``whsec_...``).
    """
    body = payload.encode() if isinstance(payload, str) else bytes(payload)
    lower = {k.lower(): v for k, v in headers.items()}
    msg_id = lower.get(_scheme.ID_HEADER)
    stamp = lower.get(_scheme.TIMESTAMP_HEADER)
    sig = lower.get(_scheme.SIGNATURE_HEADER)
    if not msg_id or not stamp or not sig:
        raise WebhookVerificationError("missing_header", "The delivery lacks its webhook-id, timestamp or signature.")
    try:
        key = _scheme.secret_key(secret)
    except _scheme.SchemeError as exc:
        raise WebhookVerificationError("invalid_secret", f"Check the endpoint's signing secret: {exc}.") from None
    if not stamp.isdigit():
        raise WebhookVerificationError("invalid_timestamp", "The webhook-timestamp is not Unix seconds.")
    timestamp = int(stamp)
    current = time.time() if now is None else now
    if timestamp < current - tolerance:
        raise WebhookVerificationError("timestamp_too_old", "The delivery is too old; it may be a replay.")
    if timestamp > current + tolerance:
        raise WebhookVerificationError("timestamp_in_future", "The delivery's timestamp is in the future.")
    if not _scheme.matches(key, msg_id, timestamp, body, sig):
        raise WebhookVerificationError("invalid_signature", "No signature matches this delivery.")
    try:
        parsed = json.loads(body)
    except ValueError:
        raise WebhookVerificationError("invalid_payload", "The signed body is not JSON.") from None
    return WebhookDelivery(id=msg_id, timestamp=timestamp, payload=parsed)
