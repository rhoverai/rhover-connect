"""What the synchronous and asynchronous clients share: requests, answers and retries."""

from __future__ import annotations

import json
import platform
import random
from collections.abc import Mapping
from typing import Any

import httpx

from ._config import new_operation_id
from ._errors import (
    APIError,
    ConfigurationError,
    InvalidInputError,
    UnexpectedResponseError,
    failure_from_response,
)
from ._generated.operations import CONTRACT_VERSION, OperationInfo
from ._version import VERSION

#: The longest wait the SDK sleeps through on its own; a longer
#: ``retryAfterSeconds`` is raised for the caller to schedule.
MAX_RETRY_WAIT = 60.0
_BACKOFF_BASE = 0.5
_BACKOFF_CAP = 8.0
_RETRY_STATUSES = {500, 502, 503, 504}

USER_AGENT = f"rhover-python/{VERSION} (Python {platform.python_version()}; httpx {httpx.__version__})"


def operation_info(operations: Mapping[str, OperationInfo], name: str, client: str) -> OperationInfo:
    info = operations.get(name)
    if info is None:
        raise ConfigurationError(f"{name!r} is not an operation of the {client} (known: {', '.join(operations)}).")
    return info


def encode(name: str, info: OperationInfo, input: Mapping[str, Any]) -> bytes:
    if not isinstance(input, Mapping):
        raise ConfigurationError(f"{name}: the input must be a dict, got {type(input).__name__}.")
    data = dict(input)
    if info.auto_operation_id and "operationId" not in data:
        data["operationId"] = new_operation_id()
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
    if len(body) > info.max_body_bytes:
        raise InvalidInputError(
            status=None,
            operation=name,
            code="invalid_input",
            reason="request_too_large",
            message=f"The request body is {len(body)} bytes; {name} accepts at most {info.max_body_bytes}.",
        )
    return body


def headers(token: str) -> dict[str, str]:
    return {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "Rhover-Contract-Version": CONTRACT_VERSION,
        "User-Agent": USER_AGENT,
    }


def decode(name: str, response: httpx.Response) -> Any:
    """The operation's output, or the typed failure raised."""
    try:
        body = response.json()
    except ValueError:
        body = None
    if 200 <= response.status_code < 300:
        if body is None:
            raise UnexpectedResponseError(
                status=response.status_code, operation=name, message="Rhover answered without a JSON body."
            )
        return body
    raise failure_from_response(response.status_code, name, body, response.headers.get("Retry-After"))


def retry_delay(info: OperationInfo, attempt: int, max_retries: int, error: Exception) -> float | None:
    """Seconds to wait before repeating the request, or None to give up.

    - ``rate_limited`` (429) is refused before anything runs, so every
      operation may repeat it, after ``retryAfterSeconds``.
    - Lost answers (connection errors, timeouts), ``uncertain``, a gateway's
      5xx and ``unavailable`` with ``Retry-After`` are repeated only for
      idempotent operations: reads, and mutations that carry a required
      ``operationId`` (Rhover answers a repeat with the first result). The
      repeat sends the identical body.
    """
    if attempt >= max_retries:
        return None
    if isinstance(error, APIError):
        if error.code == "rate_limited" or error.status == 429:
            wait = float(error.retry_after_seconds) if error.retry_after_seconds is not None else backoff(attempt)
            return wait if wait <= MAX_RETRY_WAIT else None
        if not info.idempotent:
            return None
        if error.code == "unavailable":
            # Restarting or busy says when to come back; a feature that is off does not.
            if error.retry_after_seconds is None:
                return None
            wait = float(error.retry_after_seconds)
            return wait if wait <= MAX_RETRY_WAIT else None
        if error.code == "uncertain" or (error.code is None and error.status in _RETRY_STATUSES):
            return backoff(attempt)
        return None
    if isinstance(error, httpx.TransportError):
        return backoff(attempt) if info.idempotent else None
    return None


def backoff(attempt: int) -> float:
    """Exponential backoff with jitter: about 0.5 s, 1 s, 2 s ... capped at 8 s."""
    return float(min(_BACKOFF_BASE * 2.0**attempt, _BACKOFF_CAP)) * (0.5 + random.random() / 2)  # noqa: S311 (jitter)


def check_retries(max_retries: int) -> int:
    if not isinstance(max_retries, int) or isinstance(max_retries, bool) or max_retries < 0:
        raise ConfigurationError("max_retries must be a whole number of 0 or more.")
    return max_retries


def page_input(input: Mapping[str, Any], output: Any) -> dict[str, Any] | None:
    """The next page's input, or None after the last page."""
    if not isinstance(output, Mapping) or not output.get("hasMore") or not output.get("cursor"):
        return None
    return {**input, "cursor": output["cursor"]}


def page_items(name: str, output: Any) -> list[Any]:
    items = output.get("items") if isinstance(output, Mapping) else None
    if not isinstance(items, list):
        raise UnexpectedResponseError(status=200, operation=name, message="A page without an items list.")
    return items


def next_step(next: Mapping[str, Any]) -> tuple[str, Mapping[str, Any]]:
    """Split a ``next`` continuation into its operation and input."""
    if not isinstance(next, Mapping):
        raise ConfigurationError("follow() takes a next object: {'operation': ..., 'input': {...}}.")
    operation, input = next.get("operation"), next.get("input")
    if not isinstance(operation, str):
        if isinstance(next.get("url"), str):
            raise ConfigurationError(
                "This next step is a link for the person to open on Rhover (next['url']); code cannot follow it."
            )
        raise ConfigurationError("follow() takes a next object with an operation and an input.")
    return operation, input if isinstance(input, Mapping) else {}
