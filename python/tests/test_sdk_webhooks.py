import asyncio
import json
import threading
from collections.abc import Callable
from typing import Any

import pytest
from conftest import REPO
from rhover import webhooks
from rhover.webhooks import _scheme

FIXTURE = json.loads((REPO / "testdata/webhooks/standard-webhooks-v1.json").read_text())
VECTORS: list[dict[str, Any]] = FIXTURE["vectors"]


@pytest.fixture(autouse=True)
def fresh_default_store(monkeypatch: pytest.MonkeyPatch) -> None:
    """Each test starts with empty default stores, as a freshly started receiver does."""
    monkeypatch.setattr(webhooks, "default_replay_store", webhooks.MemoryReplayStore())
    monkeypatch.setattr(webhooks, "default_async_replay_store", webhooks.AsyncMemoryReplayStore())


def averify(*args: Any, **kwargs: Any) -> webhooks.WebhookDelivery:
    return asyncio.run(webhooks.averify(*args, **kwargs))


Verify = Callable[..., webhooks.WebhookDelivery]


@pytest.fixture(params=["verify", "averify"])
def verify(request: pytest.FixtureRequest) -> Verify:
    """Each check runs through both entry points: the synchronous one and the asyncio one."""
    return webhooks.verify if request.param == "verify" else averify


def headers(v: dict[str, Any]) -> dict[str, str]:
    return {"webhook-id": v["id"], "webhook-timestamp": str(v["timestamp"]), "webhook-signature": v["signature"]}


def test_the_fixture_names_the_scheme_the_sdk_implements() -> None:
    assert FIXTURE["scheme"] == _scheme.NAME
    assert webhooks.PROVISIONAL is True


@pytest.mark.parametrize("v", VECTORS, ids=[v["name"] for v in VECTORS])
def test_fixed_vectors(v: dict[str, Any], verify: Verify) -> None:
    if v["valid"]:
        delivery = verify(v["payload"], headers(v), v["secret"], now=v["timestamp"])
        assert (delivery.id, delivery.timestamp) == (v["id"], v["timestamp"])
        assert delivery.payload == json.loads(v["payload"])
    else:
        with pytest.raises(webhooks.WebhookVerificationError) as info:
            verify(v["payload"], headers(v), v["secret"], now=v["timestamp"])
        assert info.value.reason == "invalid_signature"


def test_signing_reproduces_the_vectors() -> None:
    for v in VECTORS:
        if v["valid"] and " " not in v["signature"]:
            key = _scheme.secret_key(v["secret"])
            assert _scheme.signature(key, v["id"], v["timestamp"], v["payload"].encode()) == v["signature"]


V = VECTORS[1]


def test_headers_in_any_case_and_bytes(verify: Verify) -> None:
    upper = {k.upper(): val for k, val in headers(V).items()}
    assert verify(V["payload"].encode(), upper, V["secret"], now=V["timestamp"] + 10).id == V["id"]


@pytest.mark.parametrize(
    ("now", "reason"), [(V["timestamp"] + 301, "timestamp_too_old"), (V["timestamp"] - 301, "timestamp_in_future")]
)
def test_replays_and_future_timestamps(now: int, reason: str, verify: Verify) -> None:
    with pytest.raises(webhooks.WebhookVerificationError) as info:
        verify(V["payload"], headers(V), V["secret"], now=now)
    assert info.value.reason == reason


def test_tolerance(verify: Verify) -> None:
    delivery = verify(V["payload"], headers(V), V["secret"], now=V["timestamp"] + 900, tolerance=1000)
    assert delivery.id == V["id"]


@pytest.mark.parametrize(
    ("change", "secret", "reason"),
    [
        ({"webhook-signature": None}, V["secret"], "missing_header"),
        ({}, "not-a-secret", "invalid_secret"),
        ({}, "whsec_%%%", "invalid_secret"),
        ({"webhook-timestamp": "soon"}, V["secret"], "invalid_timestamp"),
        # A latin-1 0xB2 byte, as http.server and ASGI servers decode it: a digit to str.isdigit, not to int().
        ({"webhook-timestamp": "\u00b2"}, V["secret"], "invalid_timestamp"),
        # More digits than int() converts (Python 3.11+ limit) and than any clock needs.
        ({"webhook-timestamp": "1" * 5000}, V["secret"], "invalid_timestamp"),
        ({"webhook-timestamp": "1" * 16}, V["secret"], "invalid_timestamp"),
        ({"webhook-signature": "v1,!!!"}, V["secret"], "invalid_signature"),
    ],
)
def test_refusals(change: dict[str, Any], secret: str, reason: str, verify: Verify) -> None:
    h = {k: val for k, val in {**headers(V), **change}.items() if val is not None}
    with pytest.raises(webhooks.WebhookVerificationError) as info:
        verify(V["payload"], h, secret, now=V["timestamp"])
    assert info.value.reason == reason


def test_a_signed_body_that_is_not_json(verify: Verify) -> None:
    key = _scheme.secret_key(V["secret"])
    sig = _scheme.signature(key, "evt_x", V["timestamp"], b"not json")
    h = {"webhook-id": "evt_x", "webhook-timestamp": str(V["timestamp"]), "webhook-signature": sig}
    with pytest.raises(webhooks.WebhookVerificationError) as info:
        verify(b"not json", h, V["secret"], now=V["timestamp"])
    assert info.value.reason == "invalid_payload"


def test_a_repeated_id_is_refused_as_replayed(verify: Verify) -> None:
    first = verify(V["payload"], headers(V), V["secret"], now=V["timestamp"])
    assert first.id == V["id"]
    # The identical delivery captured and sent again, still inside the timestamp window.
    with pytest.raises(webhooks.WebhookVerificationError) as info:
        verify(V["payload"], headers(V), V["secret"], now=V["timestamp"] + 60)
    assert info.value.reason == "replayed"


def test_release_lets_a_repeat_through_after_handling_failed() -> None:
    store = webhooks.MemoryReplayStore()
    webhooks.verify(V["payload"], headers(V), V["secret"], now=V["timestamp"], replay_store=store)
    store.release(V["id"])
    assert webhooks.verify(V["payload"], headers(V), V["secret"], now=V["timestamp"], replay_store=store).id == V["id"]


def test_only_authentic_current_deliveries_claim_their_id() -> None:
    class Recording:
        def __init__(self) -> None:
            self.claims: list[tuple[str, int]] = []

        def claim(self, id: str, ttl: int) -> bool:
            self.claims.append((id, ttl))
            return True

        def release(self, id: str) -> None:
            raise AssertionError("verify never releases")

    store = Recording()
    forged = {**headers(V), "webhook-signature": "v1," + "A" * 44}
    with pytest.raises(webhooks.WebhookVerificationError):
        webhooks.verify(V["payload"], forged, V["secret"], now=V["timestamp"], replay_store=store)
    with pytest.raises(webhooks.WebhookVerificationError):
        webhooks.verify(V["payload"], headers(V), V["secret"], now=V["timestamp"] + 301, replay_store=store)
    assert store.claims == []
    webhooks.verify(V["payload"], headers(V), V["secret"], now=V["timestamp"], tolerance=120, replay_store=store)
    # Remembered at least as long as a replay could still pass the timestamp check.
    assert store.claims == [(V["id"], 240)]


def test_the_memory_store_forgets_after_the_ttl(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = [1000.0]
    monkeypatch.setattr(webhooks.time, "monotonic", lambda: clock[0])
    store = webhooks.MemoryReplayStore()
    assert store.claim("evt_a", 600) is True
    clock[0] += 599
    assert store.claim("evt_a", 600) is False
    clock[0] += 2
    assert store.claim("evt_a", 600) is True


def test_concurrent_claims_of_one_id_accept_one() -> None:
    store = webhooks.MemoryReplayStore()
    results: list[bool] = []
    barrier = threading.Barrier(8)

    def claim() -> None:
        barrier.wait()
        results.append(store.claim("evt_race", 600))

    threads = [threading.Thread(target=claim) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert sorted(results) == [False] * 7 + [True]


def test_averify_release_lets_a_repeat_through_after_handling_failed() -> None:
    async def run() -> str:
        store = webhooks.AsyncMemoryReplayStore()
        await webhooks.averify(V["payload"], headers(V), V["secret"], now=V["timestamp"], replay_store=store)
        with pytest.raises(webhooks.WebhookVerificationError) as info:
            await webhooks.averify(V["payload"], headers(V), V["secret"], now=V["timestamp"], replay_store=store)
        assert info.value.reason == "replayed"
        await store.release(V["id"])
        again = await webhooks.averify(V["payload"], headers(V), V["secret"], now=V["timestamp"], replay_store=store)
        return again.id

    assert asyncio.run(run()) == V["id"]


def test_averify_awaits_its_store_only_for_authentic_current_deliveries() -> None:
    class AsyncRecording:
        def __init__(self) -> None:
            self.claims: list[tuple[str, int]] = []

        async def claim(self, id: str, ttl: int) -> bool:
            await asyncio.sleep(0)  # a real async store yields to the event loop here
            self.claims.append((id, ttl))
            return len(self.claims) == 1

        async def release(self, id: str) -> None:
            raise AssertionError("averify never releases")

    async def run() -> AsyncRecording:
        store = AsyncRecording()
        forged = {**headers(V), "webhook-signature": "v1," + "A" * 44}
        with pytest.raises(webhooks.WebhookVerificationError):
            await webhooks.averify(V["payload"], forged, V["secret"], now=V["timestamp"], replay_store=store)
        with pytest.raises(webhooks.WebhookVerificationError):
            await webhooks.averify(V["payload"], headers(V), V["secret"], now=V["timestamp"] + 301, replay_store=store)
        assert store.claims == []
        delivery = await webhooks.averify(
            V["payload"], headers(V), V["secret"], now=V["timestamp"], tolerance=120, replay_store=store
        )
        assert delivery.id == V["id"]
        with pytest.raises(webhooks.WebhookVerificationError) as info:
            await webhooks.averify(
                V["payload"], headers(V), V["secret"], now=V["timestamp"], tolerance=120, replay_store=store
            )
        assert info.value.reason == "replayed"
        return store

    assert asyncio.run(run()).claims == [(V["id"], 240), (V["id"], 240)]


def test_concurrent_async_claims_of_one_id_accept_one() -> None:
    async def run() -> list[bool]:
        store = webhooks.AsyncMemoryReplayStore()
        return list(await asyncio.gather(*(store.claim("evt_race", 600) for _ in range(8))))

    assert sorted(asyncio.run(run())) == [False] * 7 + [True]
