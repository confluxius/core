import asyncio
import ctypes
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path

from confluxius.core.clock import FakeClock
from confluxius.core.timewatch import TimeWatch, system_time_synced

START = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)


def watching(clock, **options):
    seen = []
    watch = TimeWatch(clock, **options)
    watch.subscribe(seen.append)
    return watch, seen, asyncio.create_task(watch.run())


async def stop(task):
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


def test_forward_and_backward_jumps_are_reported(caplog):
    async def scenario():
        clock = FakeClock(START)
        watch, seen, task = watching(clock, grace_seconds=300, synced=lambda: True)
        await clock.advance(10)
        clock.set_utc(clock.utc_now() + timedelta(hours=1))
        await clock.advance(10)
        clock.set_utc(clock.utc_now() - timedelta(hours=1))
        await clock.advance(10)
        await clock.advance(10)
        await stop(task)
        assert seen == [3600.0, -3600.0]
        assert watch.last_jump[1] == -3600.0

    caplog.set_level(logging.INFO)
    asyncio.run(scenario())
    assert "time jump of +3600 s" in caplog.text


def test_small_drift_is_not_a_jump():
    async def scenario():
        clock = FakeClock(START)
        _, seen, task = watching(clock, grace_seconds=300, synced=lambda: True)
        await clock.advance(10)
        clock.set_utc(clock.utc_now() + timedelta(seconds=1.5))
        await clock.advance(20)
        await stop(task)
        assert seen == []

    asyncio.run(scenario())


def test_waiting_until_synced_then_released():
    async def scenario():
        clock = FakeClock(START)
        synced = {"now": False}
        watch, seen, task = watching(clock, grace_seconds=300, synced=lambda: synced["now"])
        await clock.advance(10)
        assert (watch.state, watch.trusted) == ("waiting", False)
        synced["now"] = True
        await clock.advance(10)
        await stop(task)
        assert (watch.state, watch.trusted) == ("synchronized", True)
        assert seen == [0.0]

    asyncio.run(scenario())


def test_grace_expires(caplog):
    async def scenario():
        clock = FakeClock(START)
        watch, seen, task = watching(clock, grace_seconds=300, synced=lambda: False)
        await clock.advance(290)
        assert watch.trusted is False
        await clock.advance(10)
        await stop(task)
        assert (watch.state, watch.trusted) == ("grace_expired", True)
        assert seen == [0.0]

    caplog.set_level(logging.WARNING)
    asyncio.run(scenario())
    assert "time not synchronized after 300 s" in caplog.text
    assert "host" not in caplog.text


def test_in_a_container_the_grace_warning_names_the_host(caplog):
    async def scenario():
        clock = FakeClock(START)
        _watch, _seen, task = watching(
            clock, grace_seconds=300, synced=lambda: False, container=True
        )
        await clock.advance(300)
        await stop(task)

    caplog.set_level(logging.WARNING)
    asyncio.run(scenario())
    assert "time not synchronized after 300 s" in caplog.text
    assert "harmless if the clock of the host is right" in caplog.text


def test_synced_at_start_is_trusted_at_once():
    watch = TimeWatch(FakeClock(START), grace_seconds=300, synced=lambda: True)
    assert (watch.state, watch.trusted) == ("synchronized", True)


def test_system_time_synced_never_raises(monkeypatch):
    def broken(*_args, **_kwargs):
        raise OSError("nope")

    monkeypatch.setattr(Path, "exists", broken)
    monkeypatch.setattr(ctypes, "CDLL", broken)
    assert system_time_synced() is False


def test_a_synchronization_after_the_grace_time_is_still_noticed():
    async def scenario():
        clock = FakeClock(START)
        synced = {"now": False}
        watch, seen, task = watching(clock, grace_seconds=300, synced=lambda: synced["now"])
        await clock.advance(310)
        assert watch.state == "grace_expired"
        synced["now"] = True
        await clock.advance(10)
        await clock.advance(10)
        await stop(task)
        assert watch.state == "synchronized"
        assert seen == [0.0, 0.0]

    asyncio.run(scenario())


def test_a_failing_subscriber_is_logged_by_type_only(caplog):
    clock = FakeClock(START)
    watch = TimeWatch(clock, grace_seconds=300, synced=lambda: True)

    def failing(_delta):
        raise RuntimeError("secret 4711")

    seen = []
    watch.subscribe(failing)
    watch.subscribe(seen.append)
    caplog.set_level(logging.WARNING)
    clock.set_utc(clock.utc_now() + timedelta(hours=1))
    watch.check()
    assert seen == [3600.0]  # the next subscriber is still told
    assert "time watch subscriber failed: RuntimeError" in caplog.text
    assert "4711" not in caplog.text
    assert "Traceback" not in caplog.text
