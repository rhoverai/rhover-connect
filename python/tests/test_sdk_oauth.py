"""Signing a person in (discovery, PKCE, code exchange, refresh) and acting for them with renewed tokens.

The mock plays Rhover's protected-resource metadata and an authorization
server that checks PKCE (RFC 7636 S256) and rotates refresh tokens on its own,
so these tests check the SDK against the protocol, not against itself.
"""

import asyncio
import base64
import hashlib
import json
import threading
import uuid
from collections.abc import Callable
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import rhover
from conftest import Mock, failure
from rhover import (
    AsyncRhover,
    AsyncRhoverOAuth,
    AuthenticationRequiredError,
    OAuthError,
    Rhover,
    RhoverForPerson,
    RhoverOAuth,
    TokenSet,
)
from rhover_connect_tools.mock import MOCK_CLIENT_SECRET

REDIRECT = "https://partner.example/rhover/callback"
MATTER = {"practiceArea": "trademark_registration", "jurisdiction": "US-CA"}


def approve(url: str) -> dict[str, str]:
    """The person signs in and allows the app: the authorization server redirects back with a code."""
    response = httpx.get(url, follow_redirects=False)
    assert response.status_code == 302
    location = urlsplit(response.headers["location"])
    assert f"{location.scheme}://{location.netloc}{location.path}" == REDIRECT
    return {k: v[0] for k, v in parse_qs(location.query).items()}


def sign_in(oauth: RhoverOAuth) -> TokenSet:
    request = oauth.authorization_url(redirect_uri=REDIRECT)
    answer = approve(request.url)
    assert answer["state"] == request.state
    return oauth.exchange_code(code=answer["code"], code_verifier=request.code_verifier, redirect_uri=REDIRECT)


def test_discovery_reads_the_endpoints_from_rhover(mock: Mock) -> None:
    oauth = RhoverOAuth.discover("client_example", base_url=mock.url)
    assert oauth.resource == f"{mock.url}/mcp"
    assert oauth.issuer == f"{mock.url}/oauth"
    assert oauth.authorization_endpoint == f"{mock.url}/oauth/authorize"
    assert oauth.token_endpoint == f"{mock.url}/oauth/token"
    assert "offline_access" in oauth.scopes
    assert [r["path"] for r in mock.requests] == [
        "/.well-known/oauth-protected-resource/mcp",
        "/.well-known/oauth-authorization-server/oauth",
    ]


def test_discovery_matches_the_resource_however_the_origin_is_spelled() -> None:
    # RFC 9728 3.3: the metadata's resource must equal the resource identifier the client expects.
    seen: list[str] = []

    def production(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.path == "/.well-known/oauth-protected-resource/mcp":
            return httpx.Response(
                200,
                json={"resource": "https://mcp.rhover.ai/mcp", "authorization_servers": ["https://auth.example.test"]},
            )
        return httpx.Response(
            200,
            json={
                "issuer": "https://auth.example.test",
                "authorization_endpoint": "https://auth.example.test/authorize",
                "token_endpoint": "https://auth.example.test/token",
                "code_challenge_methods_supported": ["S256"],
            },
        )

    with httpx.Client(transport=httpx.MockTransport(production)) as client:
        oauth = RhoverOAuth.discover("client_example", base_url="https://MCP.Rhover.AI:443", http_client=client)
    assert oauth.resource == "https://mcp.rhover.ai/mcp"
    assert seen == [
        "https://mcp.rhover.ai/.well-known/oauth-protected-resource/mcp",
        "https://auth.example.test/.well-known/oauth-authorization-server",
    ]


def test_the_authorization_url_carries_an_s256_challenge_of_the_verifier(mock: Mock) -> None:
    oauth = RhoverOAuth.discover("client_example", base_url=mock.url)
    request = oauth.authorization_url(redirect_uri=REDIRECT, state="s-123")
    query = {k: v[0] for k, v in parse_qs(urlsplit(request.url).query).items()}
    # RFC 7636 4.2: BASE64URL(SHA256(ASCII(code_verifier))), no padding; verifier 43 to 128 characters.
    expected = base64.urlsafe_b64encode(hashlib.sha256(request.code_verifier.encode()).digest()).rstrip(b"=")
    assert 43 <= len(request.code_verifier) <= 128
    assert query == {
        "response_type": "code",
        "client_id": "client_example",
        "redirect_uri": REDIRECT,
        "code_challenge": expected.decode(),
        "code_challenge_method": "S256",
        "state": "s-123",
        "resource": f"{mock.url}/mcp",
        "scope": "openid profile email offline_access",
    }
    assert oauth.authorization_url(redirect_uri=REDIRECT).code_verifier != request.code_verifier


def test_code_exchange_and_refresh(mock: Mock) -> None:
    oauth = RhoverOAuth.discover("client_example", base_url=mock.url)
    tokens = sign_in(oauth)
    assert tokens.token_type == "Bearer"
    assert tokens.expires_in == 3600
    assert tokens.refresh_token
    assert tokens.access_token not in repr(tokens)
    renewed = oauth.refresh(tokens.refresh_token)
    assert renewed.access_token != tokens.access_token
    # The authorization server rotates refresh tokens: the used one is refused.
    with pytest.raises(OAuthError) as info:
        oauth.refresh(tokens.refresh_token)
    assert (info.value.error, info.value.status) == ("invalid_grant", 400)


def test_a_refresh_without_a_new_refresh_token_keeps_the_old_one(mock: Mock) -> None:
    # RFC 6749 section 6: a server may skip rotation; the client keeps using the refresh token it has.
    mock.keep_refresh_tokens()
    oauth = RhoverOAuth.discover("client_example", base_url=mock.url)
    tokens = sign_in(oauth)
    assert tokens.refresh_token
    renewed = oauth.refresh(tokens.refresh_token)
    assert renewed.refresh_token == tokens.refresh_token
    again = oauth.refresh(renewed.refresh_token)
    assert again.access_token not in (tokens.access_token, renewed.access_token)
    assert again.refresh_token == tokens.refresh_token

    async def run() -> TokenSet:
        oauth = await AsyncRhoverOAuth.discover("client_example", base_url=mock.url)
        return await oauth.refresh(tokens.refresh_token or "")

    assert asyncio.run(run()).refresh_token == tokens.refresh_token


def test_a_wrong_verifier_or_a_reused_code_is_refused(mock: Mock) -> None:
    oauth = RhoverOAuth.discover("client_example", base_url=mock.url)
    request = oauth.authorization_url(redirect_uri=REDIRECT)
    code = approve(request.url)["code"]
    other = oauth.authorization_url(redirect_uri=REDIRECT).code_verifier
    with pytest.raises(OAuthError) as info:
        oauth.exchange_code(code=code, code_verifier=other, redirect_uri=REDIRECT)
    assert info.value.error == "invalid_grant"
    with pytest.raises(OAuthError):
        oauth.exchange_code(code=code, code_verifier=request.code_verifier, redirect_uri=REDIRECT)


def test_a_confidential_client_sends_its_secret(mock: Mock) -> None:
    oauth = RhoverOAuth.discover("client_example", client_secret=MOCK_CLIENT_SECRET, base_url=mock.url)
    assert sign_in(oauth).access_token
    sent = parse_qs(next(r for r in mock.requests if r["path"] == "/oauth/token")["body"])
    assert sent["client_secret"] == [MOCK_CLIENT_SECRET]
    assert MOCK_CLIENT_SECRET not in repr(oauth)
    wrong = RhoverOAuth.discover("client_example", client_secret="not-the-secret", base_url=mock.url)
    with pytest.raises(OAuthError) as info:
        sign_in(wrong)
    assert (info.value.error, info.value.status) == ("invalid_client", 401)


def metadata_server(prm: dict[str, Any], asm: dict[str, Any]) -> httpx.Client:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/.well-known/oauth-protected-resource/mcp":
            return httpx.Response(200, json=prm)
        if request.url.path.startswith("/.well-known/oauth-authorization-server"):
            return httpx.Response(200, json=asm)
        return httpx.Response(404)

    return httpx.Client(transport=httpx.MockTransport(handle))


GOOD_PRM = {
    "resource": "https://mcp.rhover.ai/mcp",
    "authorization_servers": ["https://auth.example"],
    "scopes_supported": [],
    "bearer_methods_supported": ["header"],
}
GOOD_ASM = {
    "issuer": "https://auth.example",
    "authorization_endpoint": "https://auth.example/oauth2/authorize",
    "token_endpoint": "https://auth.example/oauth2/token",
    "code_challenge_methods_supported": ["S256"],
}


@pytest.mark.parametrize(
    ("prm", "asm"),
    [
        ({**GOOD_PRM, "resource": "https://evil.example/mcp"}, GOOD_ASM),
        (GOOD_PRM, {**GOOD_ASM, "issuer": "https://evil.example"}),
        (GOOD_PRM, {**GOOD_ASM, "token_endpoint": "http://auth.example/token"}),
        (GOOD_PRM, {**GOOD_ASM, "code_challenge_methods_supported": ["plain"]}),
        ({**GOOD_PRM, "authorization_servers": []}, GOOD_ASM),
    ],
    ids=["other-resource", "other-issuer", "plain-http-endpoint", "no-s256", "no-server"],
)
def test_untrustworthy_metadata_is_refused(prm: dict[str, Any], asm: dict[str, Any]) -> None:
    with pytest.raises(OAuthError) as info:
        RhoverOAuth.discover("client_example", http_client=metadata_server(prm, asm))
    assert info.value.error == "invalid_metadata"


def test_production_discovery_paths() -> None:
    oauth = RhoverOAuth.discover("client_example", http_client=metadata_server(GOOD_PRM, GOOD_ASM))
    assert (oauth.resource, oauth.token_endpoint) == ("https://mcp.rhover.ai/mcp", "https://auth.example/oauth2/token")
    # No scopes advertised: the authorization URL asks for none.
    assert "scope=" not in oauth.authorization_url(redirect_uri=REDIRECT).url


def tokens_of(mock: Mock) -> tuple[RhoverOAuth, dict[str, str]]:
    oauth = RhoverOAuth.discover("client_example", base_url=mock.url)
    tokens = sign_in(oauth)
    assert tokens.refresh_token is not None
    return oauth, {"access": tokens.access_token, "refresh": tokens.refresh_token}


def renewer(oauth: RhoverOAuth, stored: dict[str, str], calls: list[str]) -> Callable[[], str]:
    """The caller's refresh: renew with the stored refresh token and store both new tokens."""

    def refresh() -> str:
        calls.append(stored["access"])
        tokens = oauth.refresh(stored["refresh"])
        assert tokens.refresh_token is not None
        stored.update(access=tokens.access_token, refresh=tokens.refresh_token)
        return tokens.access_token

    return refresh


def test_an_expired_token_is_refreshed_once_and_the_call_repeated(mock: Mock) -> None:
    oauth, stored = tokens_of(mock)
    calls: list[str] = []
    person = Rhover.for_person(stored["access"], refresh=renewer(oauth, stored, calls), base_url=mock.url)
    assert isinstance(person, RhoverForPerson)
    first = stored["access"]
    assert person.profession.list()["items"]
    assert calls == []
    mock.expire(first)
    match = person.request.own.match({"matter": MATTER, "matching": {"kind": "rotation"}})
    assert match["outcome"] == "matched"
    assert calls == [first]
    sent = [r for r in mock.requests if r["operation"] == "request.own.match"]
    assert [r["headers"]["authorization"] for r in sent] == [f"Bearer {first}", f"Bearer {stored['access']}"]
    # The repeat is the identical request, operationId included.
    assert sent[0]["body"] == sent[1]["body"]
    # Later calls use the new token without refreshing again.
    person.profession.list()
    assert calls == [first]
    assert mock.requests[-1]["headers"]["authorization"] == f"Bearer {stored['access']}"


def test_a_refused_token_without_refresh_or_after_one_refresh_raises(mock: Mock) -> None:
    mock.expire("old-token")
    with pytest.raises(AuthenticationRequiredError) as info:
        RhoverForPerson("old-token", base_url=mock.url).profession.list()
    assert info.value.reason == "token_expired"
    calls: list[int] = []

    def still_expired() -> str:
        calls.append(1)
        return "old-token-2"

    mock.expire("old-token-2")
    with pytest.raises(AuthenticationRequiredError):
        RhoverForPerson("old-token", refresh=still_expired, base_url=mock.url).profession.list()
    assert calls == [1]


def test_concurrent_calls_share_one_refresh(mock: Mock) -> None:
    oauth, stored = tokens_of(mock)
    calls: list[str] = []
    person = Rhover.for_person(stored["access"], refresh=renewer(oauth, stored, calls), base_url=mock.url)
    mock.expire(stored["access"])
    barrier = threading.Barrier(6)
    errors: list[BaseException] = []

    def call() -> None:
        barrier.wait()
        try:
            person.profession.list()
        except BaseException as exc:  # noqa: BLE001 (reported below)
            errors.append(exc)

    threads = [threading.Thread(target=call) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    # Refresh tokens rotate: a second refresh with the used one would have failed.
    assert len(calls) == 1


def test_the_operation_id_is_filled_in_where_the_sdk_may(mock: Mock) -> None:
    person = RhoverForPerson("person-token", base_url=mock.url)
    match = person.request.own.match({"matter": MATTER, "matching": {"kind": "rotation"}})
    revoke = person.assistant.authority.revoke()
    sent = {r["operation"]: json.loads(r["body"]) for r in mock.requests}
    for name in ("request.own.match", "assistant.authority.revoke"):
        assert uuid.UUID(sent[name]["operationId"]).version == 4
    assert revoke["operationId"] == sent["assistant.authority.revoke"]["operationId"]
    preview = person.request.own.preview(
        {
            "action": "create",
            "selectionToken": match["selectionToken"],
            "recipientProfileIds": [c["profileId"] for c in match["candidates"]],
            "request": {"client": {"kind": "requester"}, "otherParties": {"state": "none"}, "story": "A trademark."},
        }
    )
    assert uuid.UUID(preview["confirmation"]["input"]["operationId"]).version == 4


def test_a_given_operation_id_is_kept_and_retries_reuse_the_body(mock: Mock) -> None:
    mock.fault("person", "request.own.match", {"status": 503, "body": failure("uncertain")})
    person = RhoverForPerson("person-token", base_url=mock.url)
    mine = rhover.new_operation_id()
    person.request.own.match({"operationId": mine, "matter": MATTER, "matching": {"kind": "rotation"}})
    person.request.own.match({"matter": MATTER, "matching": {"kind": "rotation"}})
    bodies = [json.loads(r["body"]) for r in mock.requests]
    assert [b["operationId"] for b in bodies[:2]] == [mine, mine]
    assert bodies[0] == bodies[1]
    assert bodies[2]["operationId"] not in (mine, None)


def test_a_confirm_never_gets_an_operation_id_of_the_sdk(mock: Mock) -> None:
    person = RhoverForPerson("person-token", base_url=mock.url)
    with pytest.raises(rhover.InvalidInputError):
        person.call("request.own.confirm", {"confirmed": True, "digest": "d", "preparation": "p"})  # type: ignore[typeddict-item]
    assert "operationId" not in json.loads(mock.requests[-1]["body"])


def test_async_sign_in_and_refresh(mock: Mock) -> None:
    async def run() -> list[str]:
        oauth = await AsyncRhoverOAuth.discover("client_example", base_url=mock.url)
        request = oauth.authorization_url(redirect_uri=REDIRECT)
        answer = approve(request.url)
        tokens = await oauth.exchange_code(
            code=answer["code"], code_verifier=request.code_verifier, redirect_uri=REDIRECT
        )
        stored = {"refresh": tokens.refresh_token or ""}
        calls: list[str] = []

        async def refresh() -> str:
            renewed = await oauth.refresh(stored["refresh"])
            stored["refresh"] = renewed.refresh_token or ""
            calls.append(renewed.access_token)
            return renewed.access_token

        mock.expire(tokens.access_token)
        async with AsyncRhover.for_person(tokens.access_token, refresh=refresh, base_url=mock.url) as person:
            await asyncio.gather(*(person.profession.list() for _ in range(4)))
        return calls

    assert len(asyncio.run(run())) == 1


def test_refusals_before_any_request(mock: Mock) -> None:
    with pytest.raises(rhover.ConfigurationError):
        RhoverOAuth.discover("", base_url=mock.url)
    with pytest.raises(rhover.ConfigurationError):
        RhoverForPerson("token", refresh="not-callable", base_url=mock.url)  # type: ignore[arg-type]
    oauth = RhoverOAuth.discover("client_example", base_url=mock.url)
    with pytest.raises(rhover.ConfigurationError):
        oauth.authorization_url(redirect_uri="/relative")
    with pytest.raises(rhover.ConfigurationError):
        oauth.refresh("")
