import asyncio
import socket
import threading
import time

import pytest

from confluxius.core.clock import SystemClock
from confluxius.transports.resolver import ResolveFailed, Resolver


def _resolver_threads() -> list[threading.Thread]:
    return [t for t in threading.enumerate() if t.name == "confluxius-resolver"]


def test_ip_literal_needs_no_thread():
    resolver = Resolver()
    assert asyncio.run(resolver.resolve(SystemClock(), "127.0.0.1", 80, 1.0)) == ("127.0.0.1",)
    assert asyncio.run(resolver.resolve(SystemClock(), "::1", 80, 1.0)) == ("::1",)
    assert resolver._thread is None  # the resolver's own thread, not threading.enumerate()


def test_localhost_resolves_in_the_resolver_thread():
    resolver = Resolver()
    try:
        addresses = asyncio.run(resolver.resolve(SystemClock(), "localhost", 80, 5.0))
        assert {"127.0.0.1", "::1"} & set(addresses)
        assert len(addresses) <= 4
        assert len(set(addresses)) == len(addresses)
        assert resolver._thread is not None
        assert resolver._thread.name == "confluxius-resolver" and resolver._thread.daemon
    finally:
        resolver.close()


def test_unresolvable_host_raises_resolve_failed(monkeypatch):
    def fail(*args, **kwargs):
        raise socket.gaierror("secret.example not known")

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    resolver = Resolver()
    try:
        with pytest.raises(ResolveFailed) as info:
            asyncio.run(resolver.resolve(SystemClock(), "secret.example", 80, 5.0))
        assert str(info.value) == ""
    finally:
        resolver.close()


def test_empty_and_long_results_are_trimmed(monkeypatch):
    def many(host, port, **kwargs):
        addresses = ["10.0.0.1", "10.0.0.1", "10.0.0.2", "10.0.0.3", "10.0.0.4", "10.0.0.5"]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in addresses]

    monkeypatch.setattr(socket, "getaddrinfo", many)
    resolver = Resolver()
    try:
        result = asyncio.run(resolver.resolve(SystemClock(), "name.example", 80, 5.0))
        assert result == ("10.0.0.1", "10.0.0.2", "10.0.0.3", "10.0.0.4")
        monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [])
        with pytest.raises(ResolveFailed):
            asyncio.run(resolver.resolve(SystemClock(), "name.example", 80, 5.0))
    finally:
        resolver.close()


def test_cancelled_request_is_skipped_before_getaddrinfo(monkeypatch):
    release = threading.Event()
    started = threading.Event()
    calls = []

    def lookup(host, port, **kwargs):
        calls.append(host)
        started.set()
        release.wait(5.0)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", port))]

    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    resolver = Resolver()

    async def scenario():
        first = asyncio.create_task(resolver.resolve(SystemClock(), "first.example", 80, 5.0))
        while not started.is_set():
            await asyncio.sleep(0.01)
        second = asyncio.create_task(resolver.resolve(SystemClock(), "second.example", 80, 5.0))
        await asyncio.sleep(0.05)  # it sits in the queue behind the first
        second.cancel()
        await asyncio.gather(second, return_exceptions=True)
        release.set()
        assert await first == ("10.0.0.1",)
        third = await resolver.resolve(SystemClock(), "third.example", 80, 5.0)
        assert third == ("10.0.0.1",)

    try:
        asyncio.run(scenario())
        assert calls == ["first.example", "third.example"]
    finally:
        release.set()
        resolver.close()


def test_hanging_resolution_times_out_and_does_not_block_exit(monkeypatch):
    release = threading.Event()
    started = threading.Event()

    def hang(*args, **kwargs):
        started.set()
        release.wait(10.0)
        raise socket.gaierror

    monkeypatch.setattr(socket, "getaddrinfo", hang)
    resolver = Resolver()
    begin = time.monotonic()
    try:
        with pytest.raises(TimeoutError):
            asyncio.run(resolver.resolve(SystemClock(), "slow.example", 80, 0.2))
        assert time.monotonic() - begin < 1.0
        assert started.is_set()
    finally:
        release.set()
        resolver.close()


def test_close_ends_the_thread_and_a_late_answer_on_a_closed_loop_is_swallowed(monkeypatch):
    release = threading.Event()
    started = threading.Event()

    def late(*args, **kwargs):
        started.set()
        release.wait(5.0)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", 80))]

    monkeypatch.setattr(socket, "getaddrinfo", late)
    resolver = Resolver()
    try:
        with pytest.raises(TimeoutError):
            asyncio.run(resolver.resolve(SystemClock(), "slow.example", 80, 0.1))
        thread = resolver._thread
        resolver.close()
        release.set()
        thread.join(2.0)
        assert not thread.is_alive()
    finally:
        release.set()
        resolver.close()


def test_concurrent_lookups_of_one_name_share_one_getaddrinfo(monkeypatch):
    calls = []

    def slow(host, port, **kwargs):
        calls.append((host, port))
        time.sleep(0.4)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", port))]

    monkeypatch.setattr(socket, "getaddrinfo", slow)
    resolver = Resolver()

    async def scenario():
        # Two connections of one resource: a serial lookup (2 x 0.4 s) would overrun 0.6 s.
        return await asyncio.gather(
            *(resolver.resolve(SystemClock(), "meter.local", 502, 0.6) for _ in range(3))
        )

    try:
        results = asyncio.run(scenario())
        assert results == [("10.0.0.1",)] * 3
        assert calls == [("meter.local", 502)]
    finally:
        resolver.close()


def test_a_failed_shared_lookup_fails_every_caller(monkeypatch):
    def fail(*args, **kwargs):
        time.sleep(0.1)
        raise socket.gaierror

    monkeypatch.setattr(socket, "getaddrinfo", fail)
    resolver = Resolver()

    async def scenario():
        return await asyncio.gather(
            *(resolver.resolve(SystemClock(), "x.example", 80, 2.0) for _ in range(2)),
            return_exceptions=True,
        )

    try:
        results = asyncio.run(scenario())
        assert all(isinstance(r, ResolveFailed) for r in results)
    finally:
        resolver.close()


def test_a_caller_that_gives_up_does_not_affect_the_other_caller(monkeypatch):
    calls = []

    def slow(host, port, **kwargs):
        calls.append(host)
        time.sleep(0.5)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", port))]

    monkeypatch.setattr(socket, "getaddrinfo", slow)
    resolver = Resolver()

    async def scenario():
        patient = asyncio.create_task(resolver.resolve(SystemClock(), "a.example", 80, 3.0))
        await asyncio.sleep(0.05)
        with pytest.raises(TimeoutError):
            await resolver.resolve(SystemClock(), "a.example", 80, 0.1)
        cancelled = asyncio.create_task(resolver.resolve(SystemClock(), "a.example", 80, 3.0))
        await asyncio.sleep(0.05)
        cancelled.cancel()
        await asyncio.gather(cancelled, return_exceptions=True)
        return await patient

    try:
        assert asyncio.run(scenario()) == ("10.0.0.1",)
        assert calls == ["a.example"]
    finally:
        resolver.close()


def test_when_every_caller_gives_up_the_next_call_asks_again(monkeypatch):
    calls = []

    def slow(host, port, **kwargs):
        calls.append(host)
        time.sleep(0.3)
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", port))]

    monkeypatch.setattr(socket, "getaddrinfo", slow)
    resolver = Resolver()

    async def scenario():
        with pytest.raises(TimeoutError):
            await resolver.resolve(SystemClock(), "b.example", 80, 0.05)
        return await resolver.resolve(SystemClock(), "b.example", 80, 3.0)

    try:
        assert asyncio.run(scenario()) == ("10.0.0.1",)
        assert len(calls) == 2
    finally:
        resolver.close()
