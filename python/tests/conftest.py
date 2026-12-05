"""The Python SDK's tests run against the repository's mock of Rhover's API.

The mock is built from the vendored OpenAPI document (the same mock the
TypeScript SDK's tests use), so both SDKs are checked against one contract.
"""

from __future__ import annotations

import secrets
from collections import deque
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from rhover_connect_tools import openapi
from rhover_connect_tools.mock import MockServer

REPO = Path(__file__).resolve().parents[2]
BASE62 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz"


def make_key(mode: str = "test", kind: str = "sk") -> str:
    """A well-formed app key made up at run time (never a real key)."""
    return f"rho_{mode}_{kind}_" + "".join(secrets.choice(BASE62) for _ in range(43))


class Mock:
    def __init__(self, server: MockServer) -> None:
        self.server = server
        self.url = server.url

    def fault(self, family: str, operation: str, *responses: dict[str, Any]) -> None:
        with self.server.lock:
            self.server.faults.setdefault(f"{family}:{operation}", deque()).extend(responses)

    @property
    def requests(self) -> list[dict[str, Any]]:
        with self.server.lock:
            return list(self.server.log)

    def expire(self, access_token: str) -> None:
        """From now on Rhover refuses this access token, as once it expired."""
        with self.server.lock:
            self.server.world.expired.add(access_token)

    def keep_refresh_tokens(self) -> None:
        """From now on the token endpoint keeps each refresh token and answers a refresh without a new one."""
        with self.server.lock:
            self.server.world.rotate_refresh_tokens = False


@pytest.fixture(scope="session")
def mock_server() -> Iterator[MockServer]:
    with MockServer(openapi.load(REPO), mode="test") as server:
        yield server


@pytest.fixture
def mock(mock_server: MockServer) -> Mock:
    mock_server.reset()
    return Mock(mock_server)


def failure(code: str, **extra: Any) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code, "recovery": "Test failure.", **extra}}
