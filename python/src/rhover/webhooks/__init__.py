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
``webhook-id`` it has already accepted within twice the tolerance
(``replayed``), using a ``ReplayStore``. A captured delivery therefore cannot
be replayed at any time.

The default store, ``default_replay_store``, keeps ids in this process's
memory only: it forgets them on restart and other processes do not see them.
With more than one process, or to survive restarts, pass a ``replay_store``
backed by your database or Redis (see ``ReplayStore``).

An asyncio receiver uses ``averify`` with an ``AsyncReplayStore`` (default
``default_async_replay_store``, also this process's memory only): the same
checks, with ``await`` on the store.

Rhover repeats a delivery with the same id, with a fresh timestamp, until
your endpoint answers 2xx. Answer 2xx to ``replayed`` (you already accepted
it), and if handling an accepted delivery fails, ``release`` its id before
answering 5xx so the repeat is accepted. Deduplication covers only repeats
within twice the tolerance (10 minutes by default): a later repeat, after an
answer of yours was lost, is accepted again, so keep your handling idempotent.
A store of yours may keep ids longer than the ``ttl`` it receives.
"""

from __future__ import annotations

import json
import math
import re
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from .._errors import ConfigurationError, RhoverError
from . import _scheme

__all__ = [
    "DEFAULT_TOLERANCE",
    "MAX_TOLERANCE",
    "PROVISIONAL",
    "AsyncMemoryReplayStore",
    "AsyncReplayStore",
    "MemoryReplayStore",
    "ReplayStore",
    "WebhookDelivery",
    "WebhookVerificationError",
    "averify",
    "default_async_replay_store",
    "default_replay_store",
    "verify",
]

#: Seconds a delivery's timestamp may differ from now.
DEFAULT_TOLERANCE = 300
#: The largest ``tolerance`` that ``verify`` accepts: one hour.
MAX_TOLERANCE = 3600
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

        ``ttl`` is always at least twice the timestamp tolerance; the store may
        keep the id longer, to refuse Rhover's later repeats too. Must be
        atomic: of two concurrent claims of one id, only one returns True.
        """
        ...

    def release(self, id: str) -> None:
        """Forget ``id``, so a repeat of the delivery is accepted again (after handling it failed)."""
        ...


class AsyncReplayStore(Protocol):
    """A ``ReplayStore`` for ``averify``: the same contract, with ``await``.

    Implement it over an asyncio client of your shared storage (``redis.asyncio``,
    an async database driver), so claiming an id does not block the event loop.
    """

    async def claim(self, id: str, ttl: int) -> bool:
        """As ``ReplayStore.claim``."""
        ...

    async def release(self, id: str) -> None:
        """As ``ReplayStore.release``."""
        ...


class MemoryReplayStore:
    """A ``ReplayStore`` in this process's memory: per process only, and forgotten on restart."""

    def __init__(self) -> None:
        self._expiry: dict[str, float] = {}
        self._lock = threading.Lock()

    def claim(self, id: str, ttl: int) -> bool:
        now = time.monotonic()
        with self._lock:
            while self._expiry:
                oldest = next(iter(self._expiry))
                if self._expiry[oldest] > now:
                    break
                del self._expiry[oldest]
            if self._expiry.get(id, now) > now:
                return False
            self._expiry.pop(id, None)
            self._expiry[id] = now + ttl
            return True

    def release(self, id: str) -> None:
        with self._lock:
            self._expiry.pop(id, None)


class AsyncMemoryReplayStore:
    """An ``AsyncReplayStore`` in this process's memory: per process only, and forgotten on restart."""

    def __init__(self) -> None:
        self._store = MemoryReplayStore()

    async def claim(self, id: str, ttl: int) -> bool:
        return self._store.claim(id, ttl)

    async def release(self, id: str) -> None:
        self._store.release(id)


#: The store ``verify`` uses unless you pass ``replay_store``: this process's memory only.
default_replay_store: ReplayStore = MemoryReplayStore()
#: The store ``averify`` uses unless you pass ``replay_store``: this process's memory only.
default_async_replay_store: AsyncReplayStore = AsyncMemoryReplayStore()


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
    tolerance: float = DEFAULT_TOLERANCE,
    replay_store: ReplayStore | None = None,
    now: float | None = None,
) -> WebhookDelivery:
    """Check a delivery's signature, timestamp and id, record the id, and return the delivery parsed.

    ``payload`` is the raw body; ``headers`` the request's headers (any
    case); ``secret`` the endpoint's signing secret (``whsec_...``);
    ``replay_store`` where accepted ids are remembered (default
    ``default_replay_store``, this process only). ``tolerance`` is a number
    of seconds above 0 and at most ``MAX_TOLERANCE``; anything else, such as
    ``nan``, raises ``ConfigurationError`` rather than skipping a check.
    """
    delivery = _check(payload, headers, secret, tolerance, now)
    store = default_replay_store if replay_store is None else replay_store
    if not store.claim(delivery.id, math.ceil(2 * tolerance)):
        raise _replayed()
    return delivery


async def averify(
    payload: bytes | str,
    headers: Mapping[str, str],
    secret: str,
    *,
    tolerance: float = DEFAULT_TOLERANCE,
    replay_store: AsyncReplayStore | None = None,
    now: float | None = None,
) -> WebhookDelivery:
    """``verify`` for an asyncio receiver: the same checks, with an ``AsyncReplayStore``.

    ``replay_store`` defaults to ``default_async_replay_store``, this process only.
    """
    delivery = _check(payload, headers, secret, tolerance, now)
    store = default_async_replay_store if replay_store is None else replay_store
    if not await store.claim(delivery.id, math.ceil(2 * tolerance)):
        raise _replayed()
    return delivery


def _check(
    payload: bytes | str, headers: Mapping[str, str], secret: str, tolerance: float, now: float | None
) -> WebhookDelivery:
    """Every check but the replay store's: settings, headers, secret, timestamp, signature and JSON."""
    # Settings first: a mistake in them fails every call, not only some deliveries.
    if not _finite(tolerance) or not 0 < tolerance <= MAX_TOLERANCE:
        raise ConfigurationError(
            f"tolerance must be a number of seconds above 0 and at most {MAX_TOLERANCE}, got {tolerance!r}."
        )
    if now is not None and not _finite(now):
        raise ConfigurationError(f"now must be the time in Unix seconds, got {now!r}.")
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
    return WebhookDelivery(id=msg_id, timestamp=timestamp, payload=parsed)


def _finite(value: Any) -> bool:
    """A real number: ``nan`` or ``inf`` would switch the age and replay checks off without a word."""
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def _replayed() -> WebhookVerificationError:
    return WebhookVerificationError("replayed", "This delivery was already accepted; answer 2xx and skip it.")
