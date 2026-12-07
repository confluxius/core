import asyncio

import pytest

from confluxius.core.bus import EventBus
from confluxius.core.events import GroupFailed
from confluxius.core.supervisor import GroupState, SupervisedGroup


async def forever():
    await asyncio.Event().wait()


async def fail():
    raise ValueError("boom")


def test_failure_ends_only_its_own_group_and_is_announced():
    async def scenario():
        bus = EventBus()
        failures = bus.subscribe(GroupFailed, name="test")
        sibling_cancelled = asyncio.Event()

        async def sibling():
            try:
                await forever()
            finally:
                sibling_cancelled.set()

        broken = SupervisedGroup("broken", bus)
        healthy = SupervisedGroup("healthy", bus)
        healthy.start(forever)
        broken.start(fail, sibling)

        event = await asyncio.wait_for(failures.get(), 1)
        assert event == GroupFailed(group="broken", error="ValueError")
        assert broken.state is GroupState.FAILED
        assert broken.error == "ValueError"
        assert sibling_cancelled.is_set()
        assert healthy.state is GroupState.RUNNING
        assert await healthy.stop(1)

    asyncio.run(scenario())


def test_stop_cancels_running_tasks():
    async def scenario():
        group = SupervisedGroup("g", EventBus())
        group.start(forever, forever)
        await asyncio.sleep(0)
        assert await group.stop(1) is True
        assert group.state is GroupState.STOPPED

    asyncio.run(scenario())


def test_stop_immediately_after_start_ends_as_stopped():
    async def scenario():
        group = SupervisedGroup("g", EventBus())
        group.start(forever)
        assert await group.stop(1) is True
        assert group.state is GroupState.STOPPED

    asyncio.run(scenario())


def test_stop_reports_a_task_that_ignores_cancellation():
    async def scenario():
        async def stubborn():
            try:
                await forever()
            except asyncio.CancelledError:
                await asyncio.sleep(0.5)

        group = SupervisedGroup("stubborn", EventBus())
        group.start(stubborn)
        await asyncio.sleep(0)
        assert await group.stop(0.05) is False

    asyncio.run(scenario())


def test_group_whose_tasks_all_return_ends_as_stopped():
    async def scenario():
        async def quick():
            return None

        group = SupervisedGroup("quick", EventBus())
        group.start(quick)
        await asyncio.sleep(0.05)
        assert group.state is GroupState.STOPPED
        assert await group.stop(1) is True

    asyncio.run(scenario())


def test_group_cannot_be_started_twice():
    async def scenario():
        group = SupervisedGroup("g", EventBus())
        group.start(forever)
        with pytest.raises(RuntimeError):
            group.start(forever)
        await group.stop(1)

    asyncio.run(scenario())


def test_failure_reports_only_the_exception_type():
    async def scenario():
        bus = EventBus()
        events = bus.subscribe(GroupFailed, name="t")
        group = SupervisedGroup("g", bus)

        async def leak():
            raise ValueError("password=hunter2")

        group.start(leak)
        return group, await asyncio.wait_for(events.get(), 1)

    group, event = asyncio.run(scenario())
    assert group.error == "ValueError"
    assert event == GroupFailed(group="g", error="ValueError")


def test_failure_log_has_type_and_frames_but_no_message(caplog):
    async def leaky_task():
        raise ValueError("password=" + "hunter" + "2")

    async def scenario():
        bus = EventBus()
        events = bus.subscribe(GroupFailed, name="t")
        group = SupervisedGroup("g", bus)
        group.start(leaky_task)
        await asyncio.wait_for(events.get(), 1)

    with caplog.at_level("ERROR"):
        asyncio.run(scenario())
    assert "ValueError" in caplog.text
    assert "leaky_task" in caplog.text
    assert "hunter2" not in caplog.text


def test_failure_log_has_no_source_lines(caplog):
    async def marked_task():
        raise ValueError("x")  # SOURCE-MARKER

    async def scenario():
        bus = EventBus()
        events = bus.subscribe(GroupFailed, name="t")
        group = SupervisedGroup("g", bus)
        group.start(marked_task)
        await asyncio.wait_for(events.get(), 1)

    with caplog.at_level("ERROR"):
        asyncio.run(scenario())
    assert "marked_task" in caplog.text
    assert "SOURCE-MARKER" not in caplog.text


def test_wait_returns_final_state():
    async def scenario():
        bus = EventBus()
        failing = SupervisedGroup("failing", bus)
        failing.start(fail)
        assert await failing.wait() is GroupState.FAILED

        cancelled = SupervisedGroup("cancelled", bus)
        cancelled.start(forever)
        waiter = asyncio.create_task(cancelled.wait())
        await asyncio.sleep(0)
        assert not waiter.done()
        await cancelled.stop(1)
        assert await waiter is GroupState.STOPPED

        assert await SupervisedGroup("idle", bus).wait() is GroupState.IDLE

    asyncio.run(scenario())
