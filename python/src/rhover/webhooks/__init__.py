"""Verify Rhover webhook deliveries.

**Provisional.** Rhover's webhook signing scheme is being specified in design
note D-285 and is not approved yet. ``verify`` is the interface the SDK will
keep; the scheme behind it (``rhover.webhooks._scheme``, the Standard
Webhooks scheme) may change before Rhover sends its first webhook. Do not rely
on the exact headers or signature format yet.

Use the raw request body, exactly the bytes received, and reject a delivery
whenever ``verify`` raises. Replay protection is built in: ``verify`` refuses
a delivery whose timestamp is more than ``tolerance`` seconds from now
(``timestamp_too_old``, ``timestamp_in_future``), and one whose
``webhook-id`` it has already accepted (``replayed``), using a
``ReplayStore``.

The default store, ``default_replay_store``, keeps ids in this process's
memory only: it forgets them on restart and other processes do not see them.
With more than one process, or to survive restarts, pass a ``replay_store``
backed by your database or Redis (see ``ReplayStore``).

Rhover repeats a delivery with the same id until your endpoint answers 2xx.
So answer 2xx to ``replayed`` (you already accepted it), and if handling an
accepted delivery fails, ``release`` its id before answering 5xx so the repeat
is accepted.
"""

from __future__ import annotations

import json
import re
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from .._errors import RhoverError
from . import _scheme

__all__ = [
    "DEFAULT_TOLERANCE",
    "PROVISIONAL",
    "MemoryReplayStore",
    "ReplayStore",
    "WebhookDelivery",
    "WebhookVerificationError",
    "default_replay_store",
    "verify",
]

#: Seconds a delivery's timestamp may differ from now.
DEFAULT_TOLERANCE = 300
#: True while the signing scheme awaits D-285.
PROVISIONAL = _scheme.PROVISIONAL
# Unix seconds: ASCII digits only, short enough for any real clock.
_STAMP = re.compile(r"[0-9]{1,15}")


class WebhookVerificationError(RhoverError):
    """The delivery is not a valid, current Rhover delivery: answer 400 and do not process it.

    ``reason`` is one of ``missing_header``, ``invalid_timestamp``,
    ``timestamp_too_old``, ``timestamp_in_future``, ``invalid_signature``,
    ``invalid_secret``, ``invalid_payload`` or ``replayed`` (already accepted:
    answer 2xx and skip it).
    """

    def __init__(self, reason: str, message: str) -> None:
        self.reason = reason
        super().__init__(message)


class ReplayStore(Protocol):
    """Where ``verify`` remembers the ids of accepted deliveries.

    Implement it over shared storage to cover every process of your receiver:
    in Redis, ``claim`` is ``SET <prefix><id> 1 NX EX <ttl>`` (true when it
    answered OK) and ``release`` is ``DEL <prefix><id>``; in SQL, an insert
    into a table keyed by id with an expiry column, ignoring conflicts with
    unexpired rows.
    """

    def claim(self, id: str, ttl: int) -> bool:
        """Record ``id`` for ``ttl`` seconds and return True, or False when it is recorded and unexpired.

        ``ttl`` is always at least twice the timestamp tolerance. Must be
        atomic: of two concurrent claims of one id, only one returns True.
        """
        ...

    def release(self, id: str) -> None:
        """Forget ``id``, so a repeat of the delivery is accepted again (after handling it failed)."""
        ...


class MemoryReplayStore:
    """A ``ReplayStore`` in this process's memory: per process only, and forgotten on restart."""

    def __init__(self) -> None:
        self._expiry: dict[str, float] = {}
        self._lock = threading.Lock()

    def claim(self, id: str, ttl: int) -> bool:
        now = time.monotonic()
        with self._lock:
            for key in list(self._expiry):
                if self._expiry[key] > now:
                    break
                del self._expiry[key]
            if self._expiry.get(id, now) > now:
                return False
            self._expiry.pop(id, None)
            self._expiry[id] = now + ttl
            return True

    def release(self, id: str) -> None:
        with self._lock:
            self._expiry.pop(id, None)


#: The store ``verify`` uses unless you pass ``replay_store``: this process's memory only.
default_replay_store: ReplayStore = MemoryReplayStore()


@dataclass(frozen=True)
class WebhookDelivery:
    """A verified delivery."""

    id: str
    """The delivery's id, now recorded in the replay store."""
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
    replay_store: ReplayStore | None = None,
    now: float | None = None,
) -> WebhookDelivery:
    """Check a delivery's signature, timestamp and id, record the id, and return the delivery parsed.

    ``payload`` is the raw body; ``headers`` the request's headers (any
    case); ``secret`` the endpoint's signing secret (``whsec_...``);
    ``replay_store`` where accepted ids are remembered (default
    ``default_replay_store``, this process only).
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
    if not _STAMP.fullmatch(stamp):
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
    store = default_replay_store if replay_store is None else replay_store
    if not store.claim(msg_id, 2 * tolerance):
        raise WebhookVerificationError("replayed", "This delivery was already accepted; answer 2xx and skip it.")
    return WebhookDelivery(id=msg_id, timestamp=timestamp, payload=parsed)
