import sys
import uuid

import pytest
import rhover
from conftest import make_key
from rhover import LIVE_ORIGIN, ConfigurationError, Rhover, RhoverForPerson


def test_a_live_key_calls_production() -> None:
    client = Rhover(make_key("live"))
    assert client.mode == "live"
    assert client.base_url == LIVE_ORIGIN


def test_a_test_key_needs_the_sandbox_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("RHOVER_BASE_URL", raising=False)
    with pytest.raises(ConfigurationError, match="sandbox"):
        Rhover(make_key("test"))
    client = Rhover(make_key("test"), base_url="https://sandbox.example.test/")
    assert (client.mode, client.base_url) == ("test", "https://sandbox.example.test")
    with pytest.raises(ConfigurationError, match="cannot call production"):
        Rhover(make_key("test"), base_url=LIVE_ORIGIN)


@pytest.mark.parametrize(
    "production", ["https://MCP.Rhover.AI", "https://mcp.rhover.ai:443/", " https://mcp.rhover.ai"]
)
def test_a_test_key_cannot_reach_production_by_another_spelling(production: str) -> None:
    with pytest.raises(ConfigurationError, match="cannot call production"):
        Rhover(make_key("test"), base_url=production)
    assert Rhover(make_key("live"), base_url=production).base_url == "https://mcp.rhover.ai"


def test_the_origin_is_canonical() -> None:
    assert Rhover(make_key("live"), base_url="http://LOCALHOST:80/v1/").base_url == "http://localhost/v1"
    assert (
        Rhover(make_key("live"), base_url="https://api.example.test:8443").base_url == "https://api.example.test:8443"
    )
    with pytest.raises(ConfigurationError, match="http"):
        Rhover(make_key("live"), base_url="https://api.example.test:port")


def test_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RHOVER_SECRET_KEY", make_key("test"))
    monkeypatch.setenv("RHOVER_BASE_URL", "http://127.0.0.1:9")
    client = Rhover()
    assert (client.mode, client.base_url) == ("test", "http://127.0.0.1:9")


def test_publishable_and_malformed_keys_are_refused_without_echo() -> None:
    with pytest.raises(ConfigurationError, match="publishable"):
        Rhover(make_key("live", "pk"))
    with pytest.raises(ConfigurationError) as info:
        Rhover("rho_live_sk_tooShortButSecret")
    assert "rho_live_..." in str(info.value)
    assert "tooShortButSecret" not in str(info.value)
    with pytest.raises(ConfigurationError, match="not a Rhover key"):
        Rhover("sk_live_somethingElse")
    with pytest.raises(ConfigurationError, match="No secret key"):
        Rhover("")


def test_credentials_never_travel_over_plain_http_except_loopback() -> None:
    with pytest.raises(ConfigurationError, match="https"):
        Rhover(make_key("live"), base_url="http://api.example.test")
    assert Rhover(make_key("live"), base_url="http://localhost:8080").base_url == "http://localhost:8080"
    assert Rhover(make_key("live"), base_url="http://[::1]:8080").base_url == "http://[::1]:8080"
    with pytest.raises(ConfigurationError, match="user information"):
        Rhover(make_key("live"), base_url="https://u:p@api.example.test")
    with pytest.raises(ConfigurationError, match="max_retries"):
        Rhover(make_key("live"), max_retries=-1)


def test_browsers_are_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "emscripten")
    with pytest.raises(ConfigurationError, match="browser"):
        Rhover(make_key("live"))
    with pytest.raises(ConfigurationError, match="browser"):
        RhoverForPerson("token")


def test_person_tokens() -> None:
    assert RhoverForPerson("token").base_url == LIVE_ORIGIN
    with pytest.raises(ConfigurationError, match="app key"):
        RhoverForPerson(make_key("live"))
    with pytest.raises(ConfigurationError, match="no token"):
        RhoverForPerson("  ")


def test_operation_ids_are_fresh_uuid4() -> None:
    a = rhover.new_operation_id()
    assert uuid.UUID(a).version == 4
    assert rhover.new_operation_id() != a


def test_every_documented_failure_code_has_its_error_class() -> None:
    from rhover._errors import ERRORS_BY_CODE
    from rhover._generated.operations import FAILURE_CODES

    assert set(ERRORS_BY_CODE) == set(FAILURE_CODES)
    for cls in ERRORS_BY_CODE.values():
        assert issubclass(cls, rhover.APIError)
        assert cls.__name__ in rhover.__all__


def test_versions_agree() -> None:
    import json
    import tomllib

    from conftest import REPO

    pyproject = tomllib.loads((REPO / "python/pyproject.toml").read_text())
    package = json.loads((REPO / "packages/sdk-js/package.json").read_text())
    assert rhover.__version__ == pyproject["project"]["version"] == package["version"]
