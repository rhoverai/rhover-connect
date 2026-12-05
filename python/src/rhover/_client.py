"""The clients: ``Rhover`` and ``RhoverForPerson``, and their asynchronous twins."""

from __future__ import annotations

import asyncio
import inspect
import os
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from typing import Any

import httpx

from . import _transport as t
from ._config import (
    DEFAULT_MAX_RETRIES,
    DEFAULT_TIMEOUT,
    LIVE_ORIGIN,
    Mode,
    check_base_url,
    parse_key,
    refuse_browser,
    resolve_base_url,
)
from ._errors import (
    APIError,
    AuthenticationRequiredError,
    ConfigurationError,
    RhoverConnectionError,
    RhoverTimeoutError,
)
from ._generated.namespaces import AppOperations, AsyncAppOperations, AsyncPersonOperations, PersonOperations
from ._generated.operations import APP_OPERATIONS, PERSON_OPERATIONS, OperationInfo

TokenSource = str | Callable[[], str]
AsyncTokenSource = str | Callable[[], str] | Callable[[], Awaitable[str]]
#: Called when Rhover refuses the access token: renew it, store the new
#: tokens yourself, and return the new access token.
Refresh = Callable[[], str]
AsyncRefresh = Callable[[], str] | Callable[[], Awaitable[str]]


def _secret_key(secret_key: str | None) -> tuple[str, Mode]:
    refuse_browser("a secret key")
    key = secret_key if secret_key is not None else os.environ.get("RHOVER_SECRET_KEY", "")
    parsed = parse_key(key)
    if parsed.kind != "secret":
        raise ConfigurationError(
            "This is a publishable key (rho_..._pk_): it is for web pages. Server code uses the app's secret key "
            "(rho_..._sk_)."
        )
    return key.strip(), parsed.mode


def _person_base_url(base_url: str | None) -> str:
    refuse_browser("a person's access token")
    chosen = base_url if base_url is not None else os.environ.get("RHOVER_BASE_URL") or None
    return LIVE_ORIGIN if chosen is None else check_base_url(chosen)


def _check_token(token: Any) -> str:
    if not isinstance(token, str) or not token.strip():
        raise ConfigurationError("The access token source returned no token.")
    if token.startswith("rho_"):
        raise ConfigurationError(
            "This is an app key, not a person's access token: app keys never act for a person. "
            "Use Rhover(secret_key=...) for app routes."
        )
    return token.strip()


class _SyncBase:
    _operations: Mapping[str, OperationInfo]
    _client_name: str

    def __init__(
        self,
        *,
        token: TokenSource,
        base_url: str,
        timeout: float,
        max_retries: int,
        http_client: httpx.Client | None,
        refresh: Refresh | None = None,
    ) -> None:
        self.base_url = base_url
        self._token = token
        self._refresh = _check_refresh(refresh)
        self._refresh_lock = threading.Lock()
        self._timeout = timeout
        self._max_retries = t.check_retries(max_retries)
        self._owns_http = http_client is None
        self._http = http_client or httpx.Client(follow_redirects=False)

    def _bearer(self) -> str:
        return self._token if isinstance(self._token, str) else _check_token(self._token())

    def _renewed(self, rejected: str, refresh: Refresh) -> str:
        """A token to repeat the call with, refreshing at most once for concurrent callers."""
        with self._refresh_lock:
            current = self._bearer()
            if current != rejected:
                return current
            fresh = _check_token(refresh())
            if isinstance(self._token, str):
                self._token = fresh
            return fresh

    def _call(
        self, operation: str, input: Mapping[str, Any], /, *, timeout: float | None, max_retries: int | None
    ) -> Any:
        info = t.operation_info(self._operations, operation, self._client_name)
        body = t.encode(operation, info, input)
        retries = self._max_retries if max_retries is None else t.check_retries(max_retries)
        url = self.base_url + info.path
        attempt = 0
        renewed: str | None = None
        while True:
            token = renewed if renewed is not None else self._bearer()
            try:
                response = self._http.post(
                    url,
                    content=body,
                    headers=t.headers(token),
                    timeout=self._timeout if timeout is None else timeout,
                )
                return t.decode(operation, response)
            except (httpx.TransportError, ConnectionError) as exc:
                error: Exception = exc
            except APIError as exc:
                error = exc
            if isinstance(error, AuthenticationRequiredError) and self._refresh is not None and renewed is None:
                # Once per call: the repeat sends the same body (and operationId) with the new token.
                renewed = self._renewed(token, self._refresh)
                continue
            delay = t.retry_delay(info, attempt, retries, error)
            if delay is None:
                raise _surface(operation, error) from (error if not isinstance(error, APIError) else None)
            time.sleep(delay)
            attempt += 1

    def _paginate(
        self, operation: str, input: Mapping[str, Any], /, *, timeout: float | None, max_retries: int | None
    ) -> Iterator[Any]:
        if not t.operation_info(self._operations, operation, self._client_name).paginated:
            raise ConfigurationError(f"{operation} is not cursor-paginated.")
        page: Mapping[str, Any] | None = input
        while page is not None:
            output = self._call(operation, page, timeout=timeout, max_retries=max_retries)
            yield from t.page_items(operation, output)
            page = t.page_input(page, output)

    def close(self) -> None:
        """Close the HTTP connections this client opened (not a client you passed in)."""
        if self._owns_http:
            self._http.close()

    def __enter__(self) -> Any:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


class _AsyncBase:
    _operations: Mapping[str, OperationInfo]
    _client_name: str

    def __init__(
        self,
        *,
        token: AsyncTokenSource,
        base_url: str,
        timeout: float,
        max_retries: int,
        http_client: httpx.AsyncClient | None,
        refresh: AsyncRefresh | None = None,
    ) -> None:
        self.base_url = base_url
        self._token = token
        self._refresh = _check_refresh(refresh)
        self._refresh_lock = asyncio.Lock()
        self._timeout = timeout
        self._max_retries = t.check_retries(max_retries)
        self._owns_http = http_client is None
        self._http = http_client or httpx.AsyncClient(follow_redirects=False)

    async def _bearer(self) -> str:
        if isinstance(self._token, str):
            return self._token
        return _check_token(await _resolve(self._token()))

    async def _renewed(self, rejected: str, refresh: AsyncRefresh) -> str:
        """A token to repeat the call with, refreshing at most once for concurrent callers."""
        async with self._refresh_lock:
            current = await self._bearer()
            if current != rejected:
                return current
            fresh = _check_token(await _resolve(refresh()))
            if isinstance(self._token, str):
                self._token = fresh
            return fresh

    async def _call(
        self, operation: str, input: Mapping[str, Any], /, *, timeout: float | None, max_retries: int | None
    ) -> Any:
        info = t.operation_info(self._operations, operation, self._client_name)
        body = t.encode(operation, info, input)
        retries = self._max_retries if max_retries is None else t.check_retries(max_retries)
        url = self.base_url + info.path
        attempt = 0
        renewed: str | None = None
        while True:
            token = renewed if renewed is not None else await self._bearer()
            try:
                response = await self._http.post(
                    url,
                    content=body,
                    headers=t.headers(token),
                    timeout=self._timeout if timeout is None else timeout,
                )
                return t.decode(operation, response)
            except (httpx.TransportError, ConnectionError) as exc:
                error: Exception = exc
            except APIError as exc:
                error = exc
            if isinstance(error, AuthenticationRequiredError) and self._refresh is not None and renewed is None:
                # Once per call: the repeat sends the same body (and operationId) with the new token.
                renewed = await self._renewed(token, self._refresh)
                continue
            delay = t.retry_delay(info, attempt, retries, error)
            if delay is None:
                raise _surface(operation, error) from (error if not isinstance(error, APIError) else None)
            await asyncio.sleep(delay)
            attempt += 1

    async def _paginate(
        self, operation: str, input: Mapping[str, Any], /, *, timeout: float | None, max_retries: int | None
    ) -> AsyncIterator[Any]:
        if not t.operation_info(self._operations, operation, self._client_name).paginated:
            raise ConfigurationError(f"{operation} is not cursor-paginated.")
        page: Mapping[str, Any] | None = input
        while page is not None:
            output = await self._call(operation, page, timeout=timeout, max_retries=max_retries)
            for item in t.page_items(operation, output):
                yield item
            page = t.page_input(page, output)

    async def aclose(self) -> None:
        """Close the HTTP connections this client opened (not a client you passed in)."""
        if self._owns_http:
            await self._http.aclose()

    async def __aenter__(self) -> Any:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()


def _check_refresh(refresh: Any) -> Any:
    if refresh is not None and not callable(refresh):
        raise ConfigurationError("refresh must be a function that returns a new access token.")
    return refresh


async def _resolve(value: Any) -> Any:
    return await value if inspect.isawaitable(value) else value


def _surface(operation: str, error: Exception) -> Exception:
    """The SDK error to raise for a final failure."""
    if isinstance(error, APIError):
        return error
    if isinstance(error, httpx.TimeoutException):
        return RhoverTimeoutError(f"{operation}: no answer from Rhover in time ({type(error).__name__}).")
    return RhoverConnectionError(f"{operation}: could not reach Rhover ({type(error).__name__}: {error}).")


class Rhover(_SyncBase, AppOperations):
    """An app's client for Rhover's app routes, with the app's secret key.

    The key decides the environment: ``rho_live_sk_`` calls production,
    ``rho_test_sk_`` the sandbox (pass ``base_url``, the sandbox API origin
    from the developer console). A key identifies the app and never acts for a
    person; it works only from servers.

    >>> rhover = Rhover()  # RHOVER_SECRET_KEY, and RHOVER_BASE_URL for the sandbox
    >>> rhover.app.get()["status"]
    'active'
    """

    _operations = APP_OPERATIONS
    _client_name = "app client (Rhover)"
    mode: Mode
    """``"live"`` (production) or ``"test"`` (the sandbox), from the key."""

    def __init__(
        self,
        secret_key: str | None = None,
        *,
        base_url: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        http_client: httpx.Client | None = None,
    ) -> None:
        key, self.mode = _secret_key(secret_key)
        super().__init__(
            token=key,
            base_url=resolve_base_url(base_url, self.mode, credential="key"),
            timeout=timeout,
            max_retries=max_retries,
            http_client=http_client,
        )
        self._bind_operations(self)

    @staticmethod
    def for_person(
        access_token: TokenSource,
        *,
        refresh: Refresh | None = None,
        base_url: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        http_client: httpx.Client | None = None,
    ) -> RhoverForPerson:
        """A partner app's client acting for one person (``RhoverForPerson``).

        ``access_token`` is the token the person granted your app (see
        ``RhoverOAuth``); ``refresh`` renews it when Rhover refuses it.

        >>> person = Rhover.for_person(tokens.access_token, refresh=renew)
        >>> person.request.own.match({"matter": matter, "matching": {"kind": "rotation"}})  # operationId filled in
        """
        return RhoverForPerson(
            access_token,
            refresh=refresh,
            base_url=base_url,
            timeout=timeout,
            max_retries=max_retries,
            http_client=http_client,
        )

    def __repr__(self) -> str:
        return f"Rhover(mode={self.mode!r}, base_url={self.base_url!r})"


class AsyncRhover(_AsyncBase, AsyncAppOperations):
    """``Rhover`` for ``asyncio``: the same operations, awaited."""

    _operations = APP_OPERATIONS
    _client_name = "app client (AsyncRhover)"
    mode: Mode

    def __init__(
        self,
        secret_key: str | None = None,
        *,
        base_url: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        key, self.mode = _secret_key(secret_key)
        super().__init__(
            token=key,
            base_url=resolve_base_url(base_url, self.mode, credential="key"),
            timeout=timeout,
            max_retries=max_retries,
            http_client=http_client,
        )
        self._bind_operations(self)

    @staticmethod
    def for_person(
        access_token: AsyncTokenSource,
        *,
        refresh: AsyncRefresh | None = None,
        base_url: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        http_client: httpx.AsyncClient | None = None,
    ) -> AsyncRhoverForPerson:
        """``Rhover.for_person`` for ``asyncio`` (``AsyncRhoverForPerson``); ``refresh`` may be async."""
        return AsyncRhoverForPerson(
            access_token,
            refresh=refresh,
            base_url=base_url,
            timeout=timeout,
            max_retries=max_retries,
            http_client=http_client,
        )

    def __repr__(self) -> str:
        return f"AsyncRhover(mode={self.mode!r}, base_url={self.base_url!r})"


class RhoverForPerson(_SyncBase, PersonOperations):
    """A partner app acting for one person, with that person's OAuth access token.

    The person signed in to Rhover through your app's OAuth client and
    allowed it on Rhover; the token carries only what they allowed. Pass the
    token, or a function that returns the current one (called for every
    request).

    ``refresh`` is called when Rhover refuses the token
    (``authentication_required``, for example because it expired): renew it,
    usually with ``RhoverOAuth.refresh(refresh_token)``, store the new tokens
    yourself, and return the new access token; the call is then repeated once
    with it. The SDK stores no tokens; concurrent calls share one refresh.

    Change operations that need a fresh ``operationId`` get one when the input
    has none; pass your own to repeat an identical request later.
    """

    _operations = PERSON_OPERATIONS
    _client_name = "person client (RhoverForPerson)"

    def __init__(
        self,
        access_token: TokenSource,
        *,
        refresh: Refresh | None = None,
        base_url: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        http_client: httpx.Client | None = None,
    ) -> None:
        super().__init__(
            token=_check_token(access_token) if isinstance(access_token, str) else access_token,
            base_url=_person_base_url(base_url),
            timeout=timeout,
            max_retries=max_retries,
            http_client=http_client,
            refresh=refresh,
        )
        self._bind_operations(self)

    def follow(self, next: Mapping[str, Any], *, timeout: float | None = None, max_retries: int | None = None) -> Any:
        """Run a ``next`` continuation that Rhover returned: ``{"operation", "input"}``."""
        operation, input = t.next_step(next)
        return self._call(operation, input, timeout=timeout, max_retries=max_retries)

    def __repr__(self) -> str:
        return f"RhoverForPerson(base_url={self.base_url!r})"


class AsyncRhoverForPerson(_AsyncBase, AsyncPersonOperations):
    """``RhoverForPerson`` for ``asyncio``; the token and ``refresh`` functions may be async."""

    _operations = PERSON_OPERATIONS
    _client_name = "person client (AsyncRhoverForPerson)"

    def __init__(
        self,
        access_token: AsyncTokenSource,
        *,
        refresh: AsyncRefresh | None = None,
        base_url: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        max_retries: int = DEFAULT_MAX_RETRIES,
        http_client: httpx.AsyncClient | None = None,
    ) -> None:
        super().__init__(
            token=_check_token(access_token) if isinstance(access_token, str) else access_token,
            base_url=_person_base_url(base_url),
            timeout=timeout,
            max_retries=max_retries,
            http_client=http_client,
            refresh=refresh,
        )
        self._bind_operations(self)

    async def follow(
        self, next: Mapping[str, Any], *, timeout: float | None = None, max_retries: int | None = None
    ) -> Any:
        """Run a ``next`` continuation that Rhover returned: ``{"operation", "input"}``."""
        operation, input = t.next_step(next)
        return await self._call(operation, input, timeout=timeout, max_retries=max_retries)

    def __repr__(self) -> str:
        return f"AsyncRhoverForPerson(base_url={self.base_url!r})"
