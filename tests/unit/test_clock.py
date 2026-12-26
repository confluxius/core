import asyncio
import gc
import logging
from datetime import UTC, datetime, timedelta

import pytest

from confluxius.core.clock import CANCEL_GRACE, FakeClock, SystemClock, within


def test_sleeper_wakes_only_after_enough_time_has_passed():
    async def scenario():
        clock = FakeClock()
        woke_at = []

        async def sleeper():
            await clock.sleep(10)
            woke_at.append(clock.monotonic())

        task = asyncio.create_task(sleeper())
        await clock.advance(9.9)
        assert woke_at == []
        await clock.advance(0.2)
        assert woke_at == [1010.0]
        await task

    asyncio.run(scenario())


def test_one_advance_drives_a_periodic_loop_through_every_tick():
    async def scenario():
        clock = FakeClock()
        ticks = []

        async def ticker():
            while True:
                await clock.sleep(1)
                ticks.append(clock.monotonic())

        task = asyncio.create_task(ticker())
        await clock.advance(5)
        task.cancel()
        assert ticks == [1001.0, 1002.0, 1003.0, 1004.0, 1005.0]

    asyncio.run(scenario())


def test_utc_moves_with_advance_but_a_wall_clock_jump_leaves_monotonic_alone():
    async def scenario():
        start = datetime(2026, 3, 1, 12, 0, tzinfo=UTC)
        clock = FakeClock(start)
        await clock.advance(90)
        assert clock.utc_now() == start + timedelta(seconds=90)

        before = clock.monotonic()
        clock.set_utc(datetime(2030, 1, 1, tzinfo=UTC))
        assert clock.monotonic() == before
        assert clock.utc_now().year == 2030

    asyncio.run(scenario())


def test_system_clock_reports_aware_utc():
    clock = SystemClock()
    assert clock.utc_now().tzinfo is UTC
    assert clock.monotonic() <= clock.monotonic()


def test_within_follows_fake_clock():
    clock = FakeClock()

    async def scenario():
        never = asyncio.Event()
        task = asyncio.create_task(within(clock, never.wait(), 30))
        await clock.advance(29.9)
        assert not task.done()
        await clock.advance(0.2)
        with pytest.raises(TimeoutError):
            await task
        assert await within(clock, asyncio.sleep(0, result=7), 30) == 7

    asyncio.run(scenario())


def test_within_propagates_the_awaitables_exception_and_cancels_both_on_cancel():
    clock = FakeClock()

    async def scenario():
        async def broken():
            raise ValueError("x")

        with pytest.raises(ValueError):
            await within(clock, broken(), 30)
        assert clock._sleepers == []

        inner_cancelled = asyncio.Event()

        async def waiting():
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                inner_cancelled.set()
                raise

        task = asyncio.create_task(within(clock, waiting(), 30))
        await clock.advance(1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert inner_cancelled.is_set()
        assert clock._sleepers == []

    asyncio.run(scenario())


def test_within_abandons_an_awaitable_that_ignores_cancellation():
    clock = FakeClock()

    async def scenario():
        gate = asyncio.Event()

        async def stubborn():
            while True:
                try:
                    await gate.wait()
                    return
                except asyncio.CancelledError:
                    if gate.is_set():
                        raise

        task = asyncio.create_task(within(clock, stubborn(), 30))
        await clock.advance(30)
        assert not task.done()  # still within the grace period
        await clock.advance(CANCEL_GRACE)
        with pytest.raises(TimeoutError):
            await task
        gate.set()
        await clock.advance(0)

    asyncio.run(scenario())


def test_exception_text_of_a_cancelled_awaitable_is_never_logged(caplog):
    caplog.set_level(logging.DEBUG)
    clock = FakeClock()

    async def scenario():
        async def raises_on_cancel():
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                raise ValueError("secret=hunter2") from None

        task = asyncio.create_task(within(clock, raises_on_cancel(), 30))
        await clock.advance(30)
        with pytest.raises(TimeoutError):
            await task

        gate = asyncio.Event()

        async def raises_after_abandon():
            while not gate.is_set():
                try:
                    await gate.wait()
                except asyncio.CancelledError:
                    pass
            raise ValueError("secret=hunter2")

        task = asyncio.create_task(within(clock, raises_after_abandon(), 30))
        await clock.advance(30 + CANCEL_GRACE)
        with pytest.raises(TimeoutError):
            await task
        gate.set()  # the abandoned task now ends with an exception nobody awaits
        await clock.advance(0)
        task = None
        gc.collect()
        await asyncio.sleep(0)

    asyncio.run(scenario())
    gc.collect()
    assert "hunter2" not in caplog.text
    assert "never retrieved" not in caplog.text


@pytest.mark.parametrize("first", ["deadline", "cancel"])
@pytest.mark.parametrize("turns", range(25))
def test_a_cancellation_right_after_the_end_leaves_no_work_behind(first, turns):
    """The caller is cancelled while `within` still tidies up after the deadline or after a
    first cancellation; `turns` moves that through every step of the loop."""

    async def scenario():
        clock, state = FakeClock(), {}

        async def work():
            state["running"] = True
            try:
                await asyncio.Event().wait()
            finally:
                state["running"] = False

        task = asyncio.create_task(within(clock, work(), 5))
        for _ in range(5):
            await asyncio.sleep(0)
        advancing = asyncio.create_task(clock.advance(5 if first == "deadline" else 0))
        if first == "cancel":
            task.cancel()
        for _ in range(turns):
            await asyncio.sleep(0)
        task.cancel()
        await asyncio.gather(task, advancing, return_exceptions=True)
        for _ in range(5):
            await asyncio.sleep(0)
        others = asyncio.all_tasks() - {asyncio.current_task()}
        return state["running"], others

    assert asyncio.run(scenario()) == (False, set())
