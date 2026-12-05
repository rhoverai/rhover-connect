import asyncio
import json

import rhover
from conftest import Mock, failure, make_key
from rhover import AsyncRhover, AsyncRhoverForPerson


def test_async_app_routes_and_retries(mock: Mock) -> None:
    mock.fault("app", "app.get", {"drop": True})

    async def run() -> None:
        async with AsyncRhover(make_key("test"), base_url=mock.url) as client:
            assert (await client.app.get())["status"] == "active"
            assert [p["id"] for p in (await client.profession.list())["items"]] == ["lawyer"]
            assert (await client.call("specialty.list", {}))["items"]

    asyncio.run(run())
    assert [r["operation"] for r in mock.requests] == ["app.get", "app.get", "profession.list", "specialty.list"]


def test_async_person_pagination_and_async_tokens(mock: Mock) -> None:
    async def token() -> str:
        return "async-token"

    async def run() -> list[str]:
        client = AsyncRhoverForPerson(token, base_url=mock.url)
        try:
            return [item["requestId"] async for item in client.paginate("request.own.list", {"limit": 10})]
        finally:
            await client.aclose()

    ids = asyncio.run(run())
    assert len(ids) == 12
    assert {r["headers"]["authorization"] for r in mock.requests} == {"Bearer async-token"}
    assert [json.loads(r["body"]) for r in mock.requests] == [{"limit": 10}, {"limit": 10, "cursor": "c10"}]


def test_async_errors_and_follow(mock: Mock) -> None:
    mock.fault("person", "assistant.connection.prepare", {"status": 429, "body": failure("rate_limited")})

    async def run() -> None:
        client = AsyncRhoverForPerson("person-token", base_url=mock.url, max_retries=0)
        try:
            await client.assistant.connection.prepare({"actingAs": "client"})
        except rhover.RateLimitedError as error:
            assert error.retry_after_seconds is None
        else:
            raise AssertionError("expected RateLimitedError")
        authority = await client.follow({"operation": "assistant.authority.get", "input": {}})
        assert authority["state"] == "active"
        await client.aclose()

    asyncio.run(run())
