"""Errors the SDK raises.

``RhoverError`` is the base of everything. Rhover's own failures,
``{"ok": false, "error": {"code", "reason", "message", "field", "next",
"recovery", "retryAfterSeconds"}}``, become an ``APIError`` subclass chosen by
``code``; an unknown code is a plain ``APIError``, so a new code on the server
never breaks a client.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


class RhoverError(Exception):
    """Base class of every error this SDK raises."""


class ConfigurationError(RhoverError):
    """The client was set up in a way that cannot work (raised before any request)."""


class RhoverConnectionError(RhoverError):
    """No answer from Rhover: the connection failed or broke."""


class RhoverTimeoutError(RhoverConnectionError):
    """No answer from Rhover within the timeout."""


class APIError(RhoverError):
    """A failure answered by Rhover.

    ``message`` is written to be shown to the person when present; ``next``
    is the actionable continuation (an operation and its input, or a URL for
    the person to open); ``recovery`` is stable guidance for code.
    """

    code: str | None
    reason: str | None
    message: str | None
    field: str | None
    next: Mapping[str, Any] | None
    recovery: str | None
    retry_after_seconds: int | None
    status: int | None
    operation: str | None
    body: Any

    def __init__(
        self,
        *,
        status: int | None,
        operation: str | None,
        code: str | None = None,
        reason: str | None = None,
        message: str | None = None,
        field: str | None = None,
        next: Mapping[str, Any] | None = None,
        recovery: str | None = None,
        retry_after_seconds: int | None = None,
        body: Any = None,
    ) -> None:
        self.status = status
        self.operation = operation
        self.code = code
        self.reason = reason
        self.message = message
        self.field = field
        self.next = next
        self.recovery = recovery
        self.retry_after_seconds = retry_after_seconds
        self.body = body
        super().__init__(self._describe())

    def _describe(self) -> str:
        head = self.code or f"HTTP {self.status}"
        if self.reason:
            head += f" ({self.reason})"
        if self.operation:
            head = f"{self.operation}: {head}"
        detail = self.message or self.recovery
        return f"{head}: {detail}" if detail else head


class UnsupportedRepresentativeActionError(APIError):
    """``unsupported_representative_action``: no one may do this for the person."""


class InvalidInputError(APIError):
    """``invalid_input``: the input, an id in it or a header was refused; see ``field`` and ``reason``."""


class AuthenticationRequiredError(APIError):
    """``authentication_required``: no valid credential (an unknown, revoked or expired key or token)."""


class DeniedError(APIError):
    """``denied``: the credential is valid but may not do this; ``reason`` says why."""


class GrantRequiredError(APIError):
    """``grant_required``: the person has not allowed this app for the operation."""


class StaleVersionError(APIError):
    """``stale_version``: the record changed since it was read; read it again."""


class OperationConflictError(APIError):
    """``operation_conflict``: the ``operationId`` was already used with a different input."""


class ExpiredError(APIError):
    """``expired``: a preview, link or approval ended; start again from ``next``."""


class HumanActionRequiredError(APIError):
    """``human_action_required``: the person must act on Rhover; ``next["url"]`` is where."""


class UnavailableError(APIError):
    """``unavailable``: the feature is off or Rhover is restarting."""


class RateLimitedError(APIError):
    """``rate_limited``: wait ``retry_after_seconds``, then send the same request again."""


class UncertainError(APIError):
    """``uncertain``: the outcome is unknown; repeat the identical request or read its operation."""


class ApprovalMismatchError(APIError):
    """``approval_mismatch``: the confirmation does not match what the person approved."""


class LawyerUnavailableError(APIError):
    """``lawyer_unavailable``: the chosen lawyer can no longer take the request."""


class UnexpectedResponseError(APIError):
    """Rhover answered something that is not its documented JSON (for example a proxy's page)."""


ERRORS_BY_CODE: dict[str, type[APIError]] = {
    "unsupported_representative_action": UnsupportedRepresentativeActionError,
    "invalid_input": InvalidInputError,
    "authentication_required": AuthenticationRequiredError,
    "denied": DeniedError,
    "grant_required": GrantRequiredError,
    "stale_version": StaleVersionError,
    "operation_conflict": OperationConflictError,
    "expired": ExpiredError,
    "human_action_required": HumanActionRequiredError,
    "unavailable": UnavailableError,
    "rate_limited": RateLimitedError,
    "uncertain": UncertainError,
    "approval_mismatch": ApprovalMismatchError,
    "lawyer_unavailable": LawyerUnavailableError,
}


def failure_from_response(status: int, operation: str, body: Any, retry_after_header: str | None) -> APIError:
    """The typed error for a non-2xx answer."""
    error = body.get("error") if isinstance(body, dict) and body.get("ok") is False else None
    if not isinstance(error, dict) or not isinstance(error.get("code"), str):
        return UnexpectedResponseError(
            status=status,
            operation=operation,
            message=f"Rhover answered HTTP {status} without its failure body.",
            retry_after_seconds=_seconds(retry_after_header),
            body=body,
        )
    code = error["code"]
    retry = error.get("retryAfterSeconds")
    nxt = error.get("next")
    return ERRORS_BY_CODE.get(code, APIError)(
        status=status,
        operation=operation,
        code=code,
        reason=_str(error.get("reason")),
        message=_str(error.get("message")),
        field=_str(error.get("field")),
        next=nxt if isinstance(nxt, dict) else None,
        recovery=_str(error.get("recovery")),
        retry_after_seconds=retry
        if isinstance(retry, int) and not isinstance(retry, bool)
        else _seconds(retry_after_header),
        body=body,
    )


def _str(v: Any) -> str | None:
    return v if isinstance(v, str) else None


def _seconds(header: str | None) -> int | None:
    if header is None:
        return None
    try:
        value = int(header.strip())
    except ValueError:
        return None
    return value if value >= 0 else None
