import json
from typing import Any

import pytest
from conftest import REPO
from rhover import webhooks
from rhover.webhooks import _scheme

FIXTURE = json.loads((REPO / "testdata/webhooks/standard-webhooks-v1.json").read_text())
VECTORS: list[dict[str, Any]] = FIXTURE["vectors"]


def headers(v: dict[str, Any]) -> dict[str, str]:
    return {"webhook-id": v["id"], "webhook-timestamp": str(v["timestamp"]), "webhook-signature": v["signature"]}


def test_the_fixture_names_the_scheme_the_sdk_implements() -> None:
    assert FIXTURE["scheme"] == _scheme.NAME
    assert webhooks.PROVISIONAL is True


@pytest.mark.parametrize("v", VECTORS, ids=[v["name"] for v in VECTORS])
def test_fixed_vectors(v: dict[str, Any]) -> None:
    if v["valid"]:
        delivery = webhooks.verify(v["payload"], headers(v), v["secret"], now=v["timestamp"])
        assert (delivery.id, delivery.timestamp) == (v["id"], v["timestamp"])
        assert delivery.payload == json.loads(v["payload"])
    else:
        with pytest.raises(webhooks.WebhookVerificationError) as info:
            webhooks.verify(v["payload"], headers(v), v["secret"], now=v["timestamp"])
        assert info.value.reason == "invalid_signature"


def test_signing_reproduces_the_vectors() -> None:
    for v in VECTORS:
        if v["valid"] and " " not in v["signature"]:
            key = _scheme.secret_key(v["secret"])
            assert _scheme.signature(key, v["id"], v["timestamp"], v["payload"].encode()) == v["signature"]


V = VECTORS[1]


def test_headers_in_any_case_and_bytes() -> None:
    upper = {k.upper(): val for k, val in headers(V).items()}
    assert webhooks.verify(V["payload"].encode(), upper, V["secret"], now=V["timestamp"] + 10).id == V["id"]


@pytest.mark.parametrize(
    ("now", "reason"), [(V["timestamp"] + 301, "timestamp_too_old"), (V["timestamp"] - 301, "timestamp_in_future")]
)
def test_replays_and_future_timestamps(now: int, reason: str) -> None:
    with pytest.raises(webhooks.WebhookVerificationError) as info:
        webhooks.verify(V["payload"], headers(V), V["secret"], now=now)
    assert info.value.reason == reason


def test_tolerance() -> None:
    delivery = webhooks.verify(V["payload"], headers(V), V["secret"], now=V["timestamp"] + 900, tolerance=1000)
    assert delivery.id == V["id"]


@pytest.mark.parametrize(
    ("change", "secret", "reason"),
    [
        ({"webhook-signature": None}, V["secret"], "missing_header"),
        ({}, "not-a-secret", "invalid_secret"),
        ({}, "whsec_%%%", "invalid_secret"),
        ({"webhook-timestamp": "soon"}, V["secret"], "invalid_timestamp"),
        ({"webhook-signature": "v1,!!!"}, V["secret"], "invalid_signature"),
    ],
)
def test_refusals(change: dict[str, Any], secret: str, reason: str) -> None:
    h = {k: val for k, val in {**headers(V), **change}.items() if val is not None}
    with pytest.raises(webhooks.WebhookVerificationError) as info:
        webhooks.verify(V["payload"], h, secret, now=V["timestamp"])
    assert info.value.reason == reason


def test_a_signed_body_that_is_not_json() -> None:
    key = _scheme.secret_key(V["secret"])
    sig = _scheme.signature(key, "evt_x", V["timestamp"], b"not json")
    h = {"webhook-id": "evt_x", "webhook-timestamp": str(V["timestamp"]), "webhook-signature": sig}
    with pytest.raises(webhooks.WebhookVerificationError) as info:
        webhooks.verify(b"not json", h, V["secret"], now=V["timestamp"])
    assert info.value.reason == "invalid_payload"
