import asyncio
import gc
import logging
import time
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


class LateClock(FakeClock):
    """The event loop stands still: a sleep ends `late` seconds after its time."""

    def __init__(self, late):
        super().__init__()
        self.late = late

    async def sleep(self, seconds):
        await super().sleep(seconds)
        late, self.late = self.late, 0.0
        self._move_to(self.monotonic() + late)


def test_within_does_not_count_a_standstill_of_the_program():
    async def scenario():
        clock = LateClock(late=1.5)
        answer = asyncio.get_running_loop().create_future()
        task = asyncio.create_task(within(clock, answer, 1.0))
        await clock.advance(1.0)
        assert not task.done()
        answer.set_result(7)
        assert await task == 7
        assert clock._sleepers == []

    asyncio.run(scenario())


@pytest.mark.parametrize(("late", "extra"), [(0.5, 0.5), (60.0, 1.0)])
def test_the_extra_time_after_a_standstill_is_bounded_and_given_once(late, extra):
    async def scenario():
        clock = LateClock(late)
        task = asyncio.create_task(within(clock, asyncio.Event().wait(), 1.0))
        await clock.advance(1.0)
        clock.late = 60.0  # late once more: no further time
        await clock.advance(extra - 0.01)
        assert not task.done()
        await clock.advance(0.02)
        with pytest.raises(TimeoutError):
            await task

    asyncio.run(scenario())


def test_a_timer_that_is_hardly_late_gives_no_extra_time():
    async def scenario():
        clock = LateClock(late=0.05)
        task = asyncio.create_task(within(clock, asyncio.Event().wait(), 1.0))
        await clock.advance(1.0)
        with pytest.raises(TimeoutError):
            await task

    asyncio.run(scenario())


def test_a_cancellation_in_the_extra_time_ends_work_and_timer():
    async def scenario():
        clock = LateClock(late=0.5)
        work = asyncio.ensure_future(asyncio.Event().wait())
        task = asyncio.create_task(within(clock, work, 1.0))
        await clock.advance(1.0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert work.cancelled()
        assert clock._sleepers == []

    asyncio.run(scenario())


def test_the_deadline_of_the_system_clock_needs_no_task_of_its_own():
    async def scenario():
        answer = asyncio.get_running_loop().create_future()
        task = asyncio.create_task(within(SystemClock(), answer, 30))
        for _ in range(3):
            await asyncio.sleep(0)
        others = asyncio.all_tasks() - {asyncio.current_task(), task}
        answer.set_result(7)
        return others, await task

    assert asyncio.run(scenario()) == (set(), 7)


def test_within_ends_the_work_at_the_deadline_of_the_system_clock():
    async def scenario():
        work = asyncio.ensure_future(asyncio.Event().wait())
        with pytest.raises(TimeoutError):
            await within(SystemClock(), work, 0.01)
        assert work.cancelled()

    asyncio.run(scenario())


def test_a_standstill_is_given_back_on_the_system_clock():
    async def scenario():
        loop = asyncio.get_running_loop()
        answer = loop.create_future()
        loop.call_soon(time.sleep, 0.5)  # the event loop stands still beyond the deadline
        loop.call_later(0.55, answer.set_result, 7)
        assert await within(SystemClock(), answer, 0.2) == 7

    asyncio.run(scenario())


def test_without_time_the_work_still_gets_a_turn_after_the_loop_looked_for_data():
    """`drain_input` waits 0 seconds: bytes that reached the socket have to be found."""

    async def scenario():
        assert await within(SystemClock(), asyncio.sleep(0, result=7), 0) == 7

    asyncio.run(scenario())


@pytest.mark.parametrize("turns", range(8))
def test_two_cancellations_on_the_system_clock_leave_no_work_behind(turns):
    async def scenario():
        work = asyncio.ensure_future(asyncio.Event().wait())
        task = asyncio.create_task(within(SystemClock(), work, 30))
        for _ in range(3):
            await asyncio.sleep(0)
        task.cancel()
        for _ in range(turns):
            await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        for _ in range(5):
            await asyncio.sleep(0)
        return work.cancelled(), asyncio.all_tasks() - {asyncio.current_task()}

    assert asyncio.run(scenario()) == (True, set())
