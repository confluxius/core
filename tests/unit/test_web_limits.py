"""The two limits in front of the routes: the size of a request body and the attempts at a
password or a setup code from one address."""

import asyncio

import pytest
from test_web_auth import PASSWORD, scenario
from web_fakes import FakeProvider, request

from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.web.api import create_app
from confluxius.web.limits import (
    ATTEMPTS_BURST,
    MAX_BODY,
    AttemptLimiter,
    AttemptMiddleware,
    client_key,
)

LOGIN = "/api/v1/auth/login"
WRONG = {"name": "admin", "password": "wrong wrong wrong"}


@pytest.fixture
def translator():
    result = Translator()
    result.load_namespace("core", CORE_LOCALES)
    return result


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


# ---- the attempt limiter on its own ---------------------------------------------------------


def test_a_full_bucket_refuses_and_tells_when_to_try_again():
    clock = Clock()
    limiter = AttemptLimiter(capacity=3, refill_seconds=30.0, clock=clock)
    assert [limiter.take("a") for _ in range(3)] == [None, None, None]
    assert limiter.take("a") == 30.0
    clock.now += 10
    assert limiter.take("a") == pytest.approx(20.0)


def test_an_attempt_comes_back_with_time():
    clock = Clock()
    limiter = AttemptLimiter(capacity=2, refill_seconds=30.0, clock=clock)
    limiter.take("a")
    limiter.take("a")
    clock.now += 30
    assert limiter.take("a") is None
    assert limiter.take("a") is not None


def test_a_refunded_attempt_does_not_count():
    limiter = AttemptLimiter(capacity=2, refill_seconds=30.0, clock=Clock())
    for _ in range(10):
        assert limiter.take("a") is None
        limiter.refund("a")


def test_addresses_are_counted_apart():
    limiter = AttemptLimiter(capacity=1, refill_seconds=30.0, clock=Clock())
    assert limiter.take("a") is None
    assert limiter.take("a") is not None
    assert limiter.take("b") is None


def test_the_number_of_remembered_addresses_is_bounded():
    clock = Clock()
    limiter = AttemptLimiter(capacity=1, refill_seconds=30.0, clock=clock, max_clients=3)
    for name in ("a", "b", "c", "d"):
        limiter.take(name)
    assert len(limiter) <= 3


def test_full_buckets_are_forgotten_first():
    clock = Clock()
    limiter = AttemptLimiter(capacity=1, refill_seconds=30.0, clock=clock, max_clients=2)
    limiter.take("old")
    clock.now += 60  # "old" is full again
    limiter.take("busy")
    limiter.take("new")
    assert limiter.take("busy") is not None  # still remembered, still empty


# ---- through the application ----------------------------------------------------------------


def test_wrong_logins_from_one_address_end_in_429(tmp_path, translator):
    async def body(rig):
        await rig.operator()
        for _ in range(ATTEMPTS_BURST):  # the right login of rig.operator() does not count
            assert (await rig.call("POST", LOGIN, json=WRONG)).status_code == 401
        refused = await rig.call("POST", LOGIN, json=WRONG)
        assert refused.status_code == 429
        assert refused.json()["error"]["code"] == "too_many_attempts"
        assert int(refused.headers["Retry-After"]) > 0
        # also the right password waits: the attempt is refused before it is checked
        right = await rig.call("POST", LOGIN, json={"name": "admin", "password": PASSWORD})
        assert right.status_code == 429
        other = await request(
            rig.app, LOGIN, method="POST", json=WRONG, client=("127.0.0.2", 50000)
        )
        assert other.status_code == 401

    scenario(tmp_path, translator, body)


def test_right_logins_do_not_count(tmp_path, translator):
    async def body(rig):
        await rig.operator()
        for _ in range(ATTEMPTS_BURST * 2):
            await rig.login("admin", PASSWORD)

    scenario(tmp_path, translator, body)


def test_wrong_setup_codes_end_in_429(tmp_path, translator):
    async def body(rig):
        attempt = {"code": "AAAA-AAAA-AAAA", "name": "admin", "password": PASSWORD}
        for _ in range(ATTEMPTS_BURST):
            reply = await rig.call("POST", "/api/v1/auth/setup", json=attempt)
            assert reply.status_code == 401
        assert (await rig.call("POST", "/api/v1/auth/setup", json=attempt)).status_code == 429

    scenario(tmp_path, translator, body)


def test_wrong_current_passwords_end_in_429(tmp_path, translator):
    async def body(rig):
        token = await rig.operator()
        change = {"current": "wrong wrong wrong", "new": "another long one"}
        for _ in range(ATTEMPTS_BURST):
            reply = await rig.call("POST", "/api/v1/auth/password", token, json=change)
            assert reply.status_code == 403
        reply = await rig.call("POST", "/api/v1/auth/password", token, json=change)
        assert reply.status_code == 429

    scenario(tmp_path, translator, body)


def test_a_body_over_the_limit_is_413(tmp_path, translator):
    async def body(rig):
        big = b'{"name": "' + b"x" * MAX_BODY + b'"}'
        reply = await rig.call(
            "POST", LOGIN, content=big, headers={"Content-Type": "application/json"}
        )
        assert reply.status_code == 413
        assert reply.json()["error"]["code"] == "body_too_large"

    scenario(tmp_path, translator, body)


def test_a_body_without_length_is_counted_as_it_comes(tmp_path, translator):
    async def chunks():
        yield b'{"name": "'
        for _ in range(MAX_BODY // 65536 + 2):
            yield b"x" * 65536
        yield b'"}'

    async def body(rig):
        reply = await rig.call(
            "POST", LOGIN, content=chunks(), headers={"Content-Type": "application/json"}
        )
        assert reply.status_code == 413
        assert reply.json()["error"]["code"] == "body_too_large"

    scenario(tmp_path, translator, body)


def test_a_body_under_the_limit_passes(tmp_path, translator):
    async def body(rig):
        await rig.operator()
        reply = await rig.call(
            "POST", LOGIN, json={"name": "admin", "password": "y" * (MAX_BODY // 2)}
        )
        assert reply.status_code == 401

    scenario(tmp_path, translator, body)


def test_the_upload_of_a_restore_has_its_own_limit(translator):
    async def main():
        app = create_app(FakeProvider(), translator)
        reply = await request(
            app, "/api/v1/restore/file", method="PUT", content=b"x" * (MAX_BODY + 1)
        )
        assert reply.status_code != 413

    asyncio.run(main())


# ---- who a client is ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("address", "key"),
    [
        ("192.168.1.20", "192.168.1.20"),
        ("::ffff:192.168.1.20", "192.168.1.20"),
        ("fd00:1:2:3:aaaa::1", "fd00:1:2:3::/64"),
        ("fe80::1%eth0", "fe80::/64"),
        ("::1", "::1"),
        ("testclient", "testclient"),
        ("", ""),
    ],
)
def test_a_client_is_an_ipv4_address_or_an_ipv6_network(address, key):
    assert client_key(address) == key


def test_other_addresses_of_one_ipv6_network_bring_no_new_attempts(translator):
    seen = []

    async def refuse(scope, receive, send):
        await send({"type": "http.response.start", "status": 401, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    async def send(message):
        if message["type"] == "http.response.start":
            seen.append(message["status"])

    async def run():
        app = AttemptMiddleware(refuse, translator, AttemptLimiter(clock=Clock()))
        for number in range(ATTEMPTS_BURST + 5):
            scope = {
                "type": "http",
                "method": "POST",
                "path": LOGIN,
                "headers": [],
                "client": (f"fd00::{number + 1:x}", 1),
            }
            await app(scope, None, send)

    asyncio.run(run())
    assert seen == [401] * ATTEMPTS_BURST + [429] * 5
