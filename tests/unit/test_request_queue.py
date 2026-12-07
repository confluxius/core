import asyncio

import pytest

from confluxius.core.clock import FakeClock
from confluxius.core.request_queue import RequestQueue
from confluxius.plugin_api import CommunicationError, Priority


def run(coro):
    return asyncio.run(coro)


async def hold(queue, order, device, priority, max_wait=100.0):
    grant = await queue.acquire(device, priority, max_wait)
    order.append(device)
    queue.release(grant)


def test_grant_is_immediate_when_a_slot_is_free():
    async def scenario():
        queue = RequestQueue(FakeClock())
        grant = await queue.acquire("a", Priority.SCHEDULED, 1.0)
        assert queue.stats.active == 1
        queue.release(grant)
        queue.release(grant)  # harmless
        assert queue.stats.active == 0

    run(scenario())


def test_control_overtakes_waiting_scheduled_requests():
    async def scenario():
        clock = FakeClock()
        queue = RequestQueue(clock)
        first = await queue.acquire("x", Priority.SCHEDULED, 1.0)
        order: list[str] = []
        waiters = [
            asyncio.create_task(hold(queue, order, "a", Priority.SCHEDULED)),
            asyncio.create_task(hold(queue, order, "b", Priority.MAINTENANCE)),
            asyncio.create_task(hold(queue, order, "c", Priority.CONTROL)),
            asyncio.create_task(hold(queue, order, "d", Priority.MANUAL)),
        ]
        await clock.advance(0)
        queue.release(first)
        await asyncio.gather(*waiters)
        assert order == ["c", "d", "a", "b"]

    run(scenario())


def test_devices_take_turns_within_a_level():
    async def scenario():
        clock = FakeClock()
        queue = RequestQueue(clock)
        first = await queue.acquire("x", Priority.SCHEDULED, 1.0)
        order: list[str] = []
        waiters = []
        for device in ["a", "a", "a", "b", "c", "b"]:
            waiters.append(asyncio.create_task(hold(queue, order, device, Priority.SCHEDULED)))
            await clock.advance(0)
        queue.release(first)
        await asyncio.gather(*waiters)
        assert order == ["a", "b", "c", "a", "b", "a"]

    run(scenario())


def test_slow_device_does_not_starve_the_others():
    async def scenario():
        clock = FakeClock()
        queue = RequestQueue(clock)
        first = await queue.acquire("x", Priority.SCHEDULED, 1.0)
        order: list[str] = []
        waiters = [
            asyncio.create_task(hold(queue, order, "slow", Priority.SCHEDULED)) for _ in range(10)
        ]
        await clock.advance(0)
        waiters.append(asyncio.create_task(hold(queue, order, "fast", Priority.SCHEDULED)))
        await clock.advance(0)
        queue.release(first)
        await asyncio.gather(*waiters)
        assert order.index("fast") == 1

    run(scenario())


def test_overdue_scheduled_request_is_dropped_and_counted():
    async def scenario():
        clock = FakeClock()
        queue = RequestQueue(clock)
        first = await queue.acquire("x", Priority.SCHEDULED, 1.0)
        waiter = asyncio.create_task(queue.acquire("a", Priority.SCHEDULED, 5.0))
        await clock.advance(5.0)
        with pytest.raises(CommunicationError) as raised:
            await waiter
        assert raised.value.code == "overdue"
        assert queue.stats.dropped_overdue == 1 and queue.stats.waiting == 0
        queue.release(first)

    run(scenario())


def test_manual_request_that_waits_too_long_is_a_queue_timeout():
    async def scenario():
        clock = FakeClock()
        queue = RequestQueue(clock)
        first = await queue.acquire("x", Priority.SCHEDULED, 1.0)
        waiter = asyncio.create_task(queue.acquire("a", Priority.MANUAL, 2.0))
        await clock.advance(2.0)
        with pytest.raises(CommunicationError) as raised:
            await waiter
        assert raised.value.code == "queue_timeout" and queue.stats.timed_out == 1
        queue.release(first)

    run(scenario())


def test_cancelled_waiter_leaves_the_queue():
    async def scenario():
        clock = FakeClock()
        queue = RequestQueue(clock)
        first = await queue.acquire("x", Priority.SCHEDULED, 1.0)
        waiter = asyncio.create_task(queue.acquire("a", Priority.SCHEDULED, 100.0))
        await clock.advance(0)
        waiter.cancel()
        await asyncio.gather(waiter, return_exceptions=True)
        assert queue.stats.waiting == 0
        queue.release(first)
        assert queue.stats.active == 0

    run(scenario())


def test_cancel_after_grant_passes_the_slot_on():
    async def scenario():
        clock = FakeClock()
        queue = RequestQueue(clock)
        first = await queue.acquire("x", Priority.SCHEDULED, 1.0)
        doomed = asyncio.create_task(queue.acquire("a", Priority.SCHEDULED, 100.0))
        await clock.advance(0)
        order: list[str] = []
        other = asyncio.create_task(hold(queue, order, "b", Priority.SCHEDULED))
        await clock.advance(0)
        queue.release(first)  # grants "a" ...
        doomed.cancel()  # ... which is cancelled before it resumes
        await asyncio.gather(doomed, return_exceptions=True)
        await other
        assert order == ["b"] and queue.stats.active == 0

    run(scenario())


def test_close_fails_waiters_and_later_requests():
    async def scenario():
        clock = FakeClock()
        queue = RequestQueue(clock)
        first = await queue.acquire("x", Priority.SCHEDULED, 1.0)
        waiter = asyncio.create_task(queue.acquire("a", Priority.CONTROL, 100.0))
        await clock.advance(0)
        queue.close()
        for awaitable in (waiter, queue.acquire("b", Priority.CONTROL, 1.0)):
            with pytest.raises(CommunicationError) as raised:
                await awaitable
            assert raised.value.code == "closed"
        queue.release(first)

    run(scenario())


def test_fail_waiters_uses_the_given_code():
    async def scenario():
        clock = FakeClock()
        queue = RequestQueue(clock)
        first = await queue.acquire("x", Priority.SCHEDULED, 1.0)
        waiter = asyncio.create_task(queue.acquire("a", Priority.SCHEDULED, 100.0))
        await clock.advance(0)
        queue.fail_waiters("resource_unavailable")
        with pytest.raises(CommunicationError) as raised:
            await waiter
        assert raised.value.code == "resource_unavailable"
        queue.release(first)

    run(scenario())


def test_two_slots_serve_two_devices_at_once():
    async def scenario():
        queue = RequestQueue(FakeClock(), capacity=2)
        a = await queue.acquire("a", Priority.SCHEDULED, 1.0)
        b = await queue.acquire("b", Priority.SCHEDULED, 1.0)
        assert queue.stats.active == 2
        queue.release(a)
        queue.release(b)

    run(scenario())


def test_releasing_a_grant_twice_does_not_free_the_slot_of_another_grant():
    async def scenario():
        queue = RequestQueue(FakeClock(), capacity=2)
        first = await queue.acquire("a", Priority.SCHEDULED, 1.0)
        second = await queue.acquire("a", Priority.SCHEDULED, 1.0)  # same device, same priority
        assert queue.stats.active == 2
        queue.release(first)
        queue.release(first)
        assert queue.stats.active == 1
        queue.release(second)
        assert queue.stats.active == 0

    run(scenario())


def test_cancel_after_fail_waiters_marks_the_failure_retrieved():
    async def scenario():
        clock = FakeClock()
        queue = RequestQueue(clock)
        first = await queue.acquire("x", Priority.SCHEDULED, 1.0)
        waiter = asyncio.create_task(queue.acquire("a", Priority.SCHEDULED, 100.0))
        await clock.advance(0)
        queue.fail_waiters("closed")
        waiter.cancel()
        await asyncio.gather(waiter, return_exceptions=True)
        assert queue.stats.waiting == 0
        queue.release(first)
        assert queue.stats.active == 0

    run(scenario())


def test_waiters_are_served_by_capacity_when_a_slot_frees_up():
    async def scenario():
        clock = FakeClock()
        queue = RequestQueue(clock, capacity=2)
        a = await queue.acquire("a", Priority.SCHEDULED, 1.0)
        b = await queue.acquire("b", Priority.SCHEDULED, 1.0)
        order: list[str] = []
        waiter = asyncio.create_task(hold(queue, order, "c", Priority.SCHEDULED))
        await clock.advance(0)
        assert queue.stats.waiting == 1
        queue.release(b)
        await waiter
        assert order == ["c"]
        queue.release(a)
        assert queue.stats.active == 0

    run(scenario())


def test_grants_carry_the_lowest_free_slot():
    async def main():
        queue = RequestQueue(FakeClock(), capacity=2)
        first = await queue.acquire("a", Priority.SCHEDULED, 1.0)
        second = await queue.acquire("b", Priority.SCHEDULED, 1.0)
        assert (first.slot, second.slot) == (0, 1)
        queue.release(first)
        third = await queue.acquire("c", Priority.SCHEDULED, 1.0)
        assert third.slot == 0
        queue.release(second)
        fourth = await queue.acquire("d", Priority.SCHEDULED, 1.0)
        assert fourth.slot == 1

    asyncio.run(main())


def test_a_waiter_gets_the_slot_that_was_released():
    async def main():
        clock = FakeClock()
        queue = RequestQueue(clock, capacity=2)
        first = await queue.acquire("a", Priority.SCHEDULED, 1.0)
        second = await queue.acquire("b", Priority.SCHEDULED, 1.0)
        waiter = asyncio.create_task(queue.acquire("c", Priority.SCHEDULED, 10.0))
        await clock.advance(0)
        queue.release(second)
        assert (await waiter).slot == 1
        queue.release(first)

    asyncio.run(main())
