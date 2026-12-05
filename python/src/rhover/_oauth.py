"""Sign a person in to Rhover through your partner app: OAuth 2.1 with PKCE.

``RhoverOAuth.discover`` reads Rhover's protected-resource metadata
(``/.well-known/oauth-protected-resource/mcp``, RFC 9728), then the metadata
of the authorization server it names (WorkOS Connect, RFC 8414), so the
endpoints always come from Rhover. Then:

1. ``authorization_url(redirect_uri=...)``: send the person there; keep the
   returned ``state`` and ``code_verifier`` in their session.
2. ``exchange_code(code=..., code_verifier=..., redirect_uri=...)`` on your
   redirect URI, after checking ``state``: the person's tokens.
3. ``refresh(refresh_token)`` when the access token expires.

The SDK stores no tokens: keep them where your app keeps secrets. Server-side
only, like every Rhover credential: it refuses to start in a browser.
"""

from __future__ import annotations

import base64
import hashlib
import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote_plus, urlencode, urlsplit

import httpx

from ._config import DEFAULT_TIMEOUT, LIVE_ORIGIN, _loopback, check_base_url, refuse_browser
from ._errors import ConfigurationError, RhoverConnectionError, RhoverError, RhoverTimeoutError
from ._transport import USER_AGENT

__all__ = ["AsyncRhoverOAuth", "AuthorizationRequest", "OAuthError", "RhoverOAuth", "TokenSet"]


class OAuthError(RhoverError):
    """The authorization server refused, or its metadata cannot be trusted.

    ``error`` is the OAuth error code (``invalid_grant``, ...), or
    ``invalid_metadata`` for discovery; ``status`` the HTTP status or None.
    """

    def __init__(self, error: str, description: str | None, status: int | None) -> None:
        self.error = error
        self.description = description
        self.status = status
        super().__init__(f"{error}: {description}" if description else error)


@dataclass(frozen=True)
class AuthorizationRequest:
    """Where to send the person, and what to keep in their session until they come back."""

    url: str
    """The authorization server's page, with the PKCE challenge, state and resource."""
    state: str
    """Compare with the ``state`` your redirect URI receives; refuse the answer if it differs."""
    code_verifier: str
    """The PKCE verifier: pass it to ``exchange_code``. Keep it secret."""


@dataclass(frozen=True)
class TokenSet:
    """The person's tokens for your app."""

    access_token: str
    token_type: str
    expires_in: int | None
    """Seconds the access token lasts, when the server says."""
    refresh_token: str | None
    """Present when the server issued one; store the newest, it may change on every refresh.

    A refresh answer without a new one carries the refresh token you passed, which stays valid.
    """
    scope: str | None

    def __repr__(self) -> str:
        return f"TokenSet(token_type={self.token_type!r}, expires_in={self.expires_in!r}, scope={self.scope!r})"


def _invalid(description: str) -> OAuthError:
    return OAuthError("invalid_metadata", description, None)


def _endpoint(value: Any, what: str) -> str:
    """An https endpoint, or http on a loopback address for local mocks."""
    if not isinstance(value, str):
        raise _invalid(f"{what} is missing.")
    parts = urlsplit(value)
    host = parts.hostname or ""
    secure = parts.scheme == "https" or (parts.scheme == "http" and _loopback(host))
    if not host or not secure or parts.username or parts.password or parts.fragment:
        raise _invalid(f"{what} must be an https URL without credentials or a fragment.")
    return value


def _strings(value: Any) -> list[str] | None:
    return value if isinstance(value, list) and all(isinstance(v, str) for v in value) else None


def _redirect(value: Any) -> str:
    parts = urlsplit(value) if isinstance(value, str) else None
    if parts is None or not parts.scheme or not parts.netloc or parts.fragment:
        raise ConfigurationError("redirect_uri must be an absolute URL without a fragment, registered for your client.")
    return str(value)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _prm_url(base_url: str | None) -> tuple[str, str]:
    """The protected-resource metadata URL and the resource it must name."""
    chosen = base_url if base_url is not None else os.environ.get("RHOVER_BASE_URL") or LIVE_ORIGIN
    base = check_base_url(chosen)
    parts = urlsplit(base)
    return f"{parts.scheme}://{parts.netloc}/.well-known/oauth-protected-resource{parts.path}/mcp", f"{base}/mcp"


def _asm_url(prm: Mapping[str, Any], resource: str) -> str:
    if prm.get("resource") != resource:
        raise _invalid(f"The protected-resource metadata names {prm.get('resource')!r}, not {resource}.")
    servers = _strings(prm.get("authorization_servers")) or []
    issuer = _endpoint(servers[0] if servers else None, "The authorization server")
    parts = urlsplit(issuer)
    return f"{parts.scheme}://{parts.netloc}/.well-known/oauth-authorization-server{parts.path.rstrip('/')}"


def _check_secret(client_id: Any, client_secret: Any) -> str:
    refuse_browser("an OAuth client")
    if not isinstance(client_id, str) or not client_id.strip():
        raise ConfigurationError("Pass client_id: your partner app's OAuth client id.")
    if client_secret is not None and (not isinstance(client_secret, str) or not client_secret):
        raise ConfigurationError("client_secret, when given, must be the client secret text.")
    return client_id.strip()


def _metadata(response: httpx.Response, url: str) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        body = None
    if response.status_code != 200 or not isinstance(body, dict):
        raise _invalid(f"{url} answered HTTP {response.status_code} without JSON metadata.")
    return body


def _token_set(response: httpx.Response, refresh_token: str | None) -> TokenSet:
    """The answer's tokens; a refresh answer lacking a refresh token keeps ``refresh_token`` (RFC 6749 section 6)."""
    try:
        body = response.json()
    except ValueError:
        body = None
    body = body if isinstance(body, dict) else {}
    status = response.status_code
    if status != 200:
        code = body.get("error")
        error = code if isinstance(code, str) else "invalid_response"
        described = body.get("error_description")
        description = described if isinstance(described, str) else f"The token endpoint answered HTTP {status}."
        raise OAuthError(error, description, status)
    access, kind = body.get("access_token"), body.get("token_type")
    if not isinstance(access, str) or not access or not isinstance(kind, str):
        raise OAuthError("invalid_response", "The token answer lacks access_token or token_type.", status)
    if kind.lower() != "bearer":
        raise OAuthError("invalid_response", f"Unsupported token_type {kind!r}.", status)
    expires, refresh, scope = body.get("expires_in"), body.get("refresh_token"), body.get("scope")
    return TokenSet(
        access_token=access,
        token_type=kind,
        expires_in=expires if isinstance(expires, int) and not isinstance(expires, bool) else None,
        refresh_token=refresh if isinstance(refresh, str) and refresh else refresh_token,
        scope=scope if isinstance(scope, str) else None,
    )


def _transport_error(url: str, exc: httpx.TransportError) -> RhoverError:
    if isinstance(exc, httpx.TimeoutException):
        return RhoverTimeoutError(f"No answer from {url} in time ({type(exc).__name__}).")
    return RhoverConnectionError(f"Could not reach {url} ({type(exc).__name__}: {exc}).")


class _OAuthBase:
    def __init__(
        self,
        *,
        client_id: str,
        client_secret: str | None,
        resource: str,
        issuer: str,
        metadata: Mapping[str, Any],
        scopes: list[str],
        timeout: float,
    ) -> None:
        if "S256" not in (_strings(metadata.get("code_challenge_methods_supported")) or []):
            raise _invalid("The authorization server does not support PKCE with S256.")
        self.client_id = client_id
        self.resource = resource
        """The protected resource the tokens are for (``<API origin>/mcp``)."""
        self.issuer = issuer
        self.authorization_endpoint = _endpoint(metadata.get("authorization_endpoint"), "authorization_endpoint")
        self.token_endpoint = _endpoint(metadata.get("token_endpoint"), "token_endpoint")
        self.scopes = tuple(scopes)
        """The scopes Rhover supports; ``authorization_url`` asks for them unless you pass ``scope``."""
        self._client_secret = client_secret
        # RFC 8414: client_secret_basic unless the server lists client_secret_post.
        self._secret_in_body = "client_secret_post" in (
            _strings(metadata.get("token_endpoint_auth_methods_supported")) or []
        )
        self._timeout = timeout

    def authorization_url(
        self, *, redirect_uri: str, scope: str | None = None, state: str | None = None
    ) -> AuthorizationRequest:
        """The page to send the person to, with a fresh PKCE verifier (S256) and state."""
        verifier = secrets.token_urlsafe(32)
        state = state if state is not None else secrets.token_urlsafe(16)
        scope = scope if scope is not None else " ".join(self.scopes)
        query = {
            "response_type": "code",
            "client_id": self.client_id,
            "redirect_uri": _redirect(redirect_uri),
            "code_challenge": _b64url(hashlib.sha256(verifier.encode()).digest()),
            "code_challenge_method": "S256",
            "state": state,
            "resource": self.resource,
        }
        if scope:
            query["scope"] = scope
        separator = "&" if urlsplit(self.authorization_endpoint).query else "?"
        return AuthorizationRequest(
            url=self.authorization_endpoint + separator + urlencode(query), state=state, code_verifier=verifier
        )

    def _code_params(self, code: str, code_verifier: str, redirect_uri: str) -> dict[str, str]:
        if not isinstance(code, str) or not code:
            raise ConfigurationError("Pass the code your redirect URI received.")
        if not isinstance(code_verifier, str) or not code_verifier:
            raise ConfigurationError("Pass the code_verifier authorization_url returned.")
        return {
            "grant_type": "authorization_code",
            "code": code,
            "redirect_uri": _redirect(redirect_uri),
            "code_verifier": code_verifier,
        }

    def _refresh_params(self, refresh_token: str) -> dict[str, str]:
        if not isinstance(refresh_token, str) or not refresh_token:
            raise ConfigurationError("Pass the person's refresh token.")
        return {"grant_type": "refresh_token", "refresh_token": refresh_token}

    def _token_request(self, params: dict[str, str]) -> tuple[dict[str, str], dict[str, str]]:
        data = {**params, "resource": self.resource}
        headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
        if self._client_secret is not None and not self._secret_in_body:
            pair = f"{quote_plus(self.client_id)}:{quote_plus(self._client_secret)}"
            headers["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode()
        else:
            data["client_id"] = self.client_id
            if self._client_secret is not None:
                data["client_secret"] = self._client_secret
        return data, headers

    def __repr__(self) -> str:
        return f"{type(self).__name__}(client_id={self.client_id!r}, issuer={self.issuer!r})"


class RhoverOAuth(_OAuthBase):
    """Your partner app's OAuth client for Rhover, with endpoints discovered from Rhover."""

    def __init__(self, *, http_client: httpx.Client | None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._http = http_client

    @classmethod
    def discover(
        cls,
        client_id: str,
        *,
        client_secret: str | None = None,
        base_url: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        http_client: httpx.Client | None = None,
    ) -> RhoverOAuth:
        """Read Rhover's protected-resource metadata and its authorization server's metadata.

        ``client_secret`` is for a confidential client: server-side only.
        """
        client_id = _check_secret(client_id, client_secret)
        prm_url, resource = _prm_url(base_url)
        prm = _metadata(cls._send(http_client, "GET", prm_url, timeout), prm_url)
        asm_url = _asm_url(prm, resource)
        issuer = prm["authorization_servers"][0]
        asm = _metadata(cls._send(http_client, "GET", asm_url, timeout), asm_url)
        if asm.get("issuer") != issuer:
            raise _invalid(f"The authorization server metadata names issuer {asm.get('issuer')!r}, not {issuer}.")
        return cls(
            client_id=client_id,
            client_secret=client_secret,
            resource=resource,
            issuer=issuer,
            metadata=asm,
            scopes=_strings(prm.get("scopes_supported")) or [],
            timeout=timeout,
            http_client=http_client,
        )

    def exchange_code(self, *, code: str, code_verifier: str, redirect_uri: str) -> TokenSet:
        """Trade the ``code`` your redirect URI received for the person's tokens. Check ``state`` first."""
        return self._token(self._code_params(code, code_verifier, redirect_uri))

    def refresh(self, refresh_token: str) -> TokenSet:
        """A new access token for the person, with the new refresh token or, when the server keeps it, this one."""
        return self._token(self._refresh_params(refresh_token))

    def _token(self, params: dict[str, str]) -> TokenSet:
        data, headers = self._token_request(params)
        return _token_set(
            self._send(self._http, "POST", self.token_endpoint, self._timeout, data=data, headers=headers),
            params.get("refresh_token"),
        )

    @staticmethod
    def _send(http: httpx.Client | None, method: str, url: str, timeout: float, **kwargs: Any) -> httpx.Response:
        kwargs.setdefault("headers", {"Accept": "application/json", "User-Agent": USER_AGENT})
        try:
            if http is not None:
                return http.request(method, url, timeout=timeout, follow_redirects=False, **kwargs)
            with httpx.Client(follow_redirects=False) as client:
                return client.request(method, url, timeout=timeout, **kwargs)
        except httpx.TransportError as exc:
            raise _transport_error(url, exc) from exc


class AsyncRhoverOAuth(_OAuthBase):
    """``RhoverOAuth`` for ``asyncio``."""

    def __init__(self, *, http_client: httpx.AsyncClient | None, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._http = http_client

    @classmethod
    async def discover(
        cls,
        client_id: str,
        *,
        client_secret: str | None = None,
        base_url: str | None = None,
        timeout: float = DEFAULT_TIMEOUT,
        http_client: httpx.AsyncClient | None = None,
    ) -> AsyncRhoverOAuth:
        """Read Rhover's protected-resource metadata and its authorization server's metadata."""
        client_id = _check_secret(client_id, client_secret)
        prm_url, resource = _prm_url(base_url)
        prm = _metadata(await cls._send(http_client, "GET", prm_url, timeout), prm_url)
        asm_url = _asm_url(prm, resource)
        issuer = prm["authorization_servers"][0]
        asm = _metadata(await cls._send(http_client, "GET", asm_url, timeout), asm_url)
        if asm.get("issuer") != issuer:
            raise _invalid(f"The authorization server metadata names issuer {asm.get('issuer')!r}, not {issuer}.")
        return cls(
            client_id=client_id,
            client_secret=client_secret,
            resource=resource,
            issuer=issuer,
            metadata=asm,
            scopes=_strings(prm.get("scopes_supported")) or [],
            timeout=timeout,
            http_client=http_client,
        )

    async def exchange_code(self, *, code: str, code_verifier: str, redirect_uri: str) -> TokenSet:
        """Trade the ``code`` your redirect URI received for the person's tokens. Check ``state`` first."""
        return await self._token(self._code_params(code, code_verifier, redirect_uri))

    async def refresh(self, refresh_token: str) -> TokenSet:
        """A new access token for the person, with the new refresh token or, when the server keeps it, this one."""
        return await self._token(self._refresh_params(refresh_token))

    async def _token(self, params: dict[str, str]) -> TokenSet:
        data, headers = self._token_request(params)
        response = await self._send(self._http, "POST", self.token_endpoint, self._timeout, data=data, headers=headers)
        return _token_set(response, params.get("refresh_token"))

    @staticmethod
    async def _send(
        http: httpx.AsyncClient | None, method: str, url: str, timeout: float, **kwargs: Any
    ) -> httpx.Response:
        kwargs.setdefault("headers", {"Accept": "application/json", "User-Agent": USER_AGENT})
        try:
            if http is not None:
                return await http.request(method, url, timeout=timeout, follow_redirects=False, **kwargs)
            async with httpx.AsyncClient(follow_redirects=False) as client:
                return await client.request(method, url, timeout=timeout, **kwargs)
        except httpx.TransportError as exc:
            raise _transport_error(url, exc) from exc
