import asyncio

import pytest
from test_scheduler import FakeReader, make_job, profile, serve, stop  # noqa: F401

from confluxius.core.clock import FakeClock
from confluxius.core.scheduler import UNAVAILABLE_AFTER_FAILED_RUNS
from confluxius.plugin_api import CommunicationError
from confluxius.plugin_api.vocabulary import Quality


def unavailable(published):
    return [p for p in published if p[3] is Quality.UNAVAILABLE]


def test_unavailable_after_three_failed_runs_then_valid(profile):  # noqa: F811
    assert UNAVAILABLE_AFTER_FAILED_RUNS == 3
    failing = [True]

    async def scenario():
        clock = FakeClock()
        published = []
        reader = FakeReader(
            clock, fail=lambda: CommunicationError("response_timeout") if failing[0] else None
        )
        _, task = serve(clock, make_job(profile, clock, reader, published))
        await clock.advance(15)  # runs at 0 and 10
        assert unavailable(published) == []
        await clock.advance(10)  # third run at 20
        (one,) = unavailable(published)
        assert one[0] == "ac_power" and one[1] is None
        await clock.advance(20)  # runs 4 and 5
        assert len(unavailable(published)) == 1
        failing[0] = False
        await clock.advance(10)
        await stop(task)
        assert published[-1][3] is Quality.VALID

    asyncio.run(scenario())


@pytest.mark.parametrize("error", [ValueError("x"), CommunicationError("transaction_limit")])
def test_other_failures_do_not_mark_unavailable(profile, error):  # noqa: F811
    async def scenario():
        clock = FakeClock()
        published = []
        reader = FakeReader(clock, fail=error)
        _, task = serve(clock, make_job(profile, clock, reader, published))
        await clock.advance(45)
        await stop(task)
        assert unavailable(published) == []

    asyncio.run(scenario())


def test_a_second_series_publishes_again(profile):  # noqa: F811
    outcomes = [True] * 3 + [False] + [True] * 3

    async def scenario():
        clock = FakeClock()
        published = []
        it = iter(outcomes)
        reader = FakeReader(
            clock, fail=lambda: CommunicationError("frame_error") if next(it, True) else None
        )
        _, task = serve(clock, make_job(profile, clock, reader, published))
        await clock.advance(65)
        await stop(task)
        assert len(unavailable(published)) == 2

    asyncio.run(scenario())


def test_a_valid_run_after_a_transaction_limit_run_resets_the_failure_counter(profile):  # noqa: F811
    outcomes = iter(
        [
            CommunicationError("response_timeout"),
            CommunicationError("response_timeout"),
            CommunicationError("transaction_limit"),  # neither counts nor resets
            None,  # a valid run resets the counter
            CommunicationError("response_timeout"),
            CommunicationError("response_timeout"),
        ]
    )

    async def scenario():
        clock = FakeClock()
        published = []
        reader = FakeReader(clock, fail=lambda: next(outcomes, None))
        _, task = serve(clock, make_job(profile, clock, reader, published))
        await clock.advance(55)  # six runs at 0..50
        await stop(task)
        assert unavailable(published) == []

    asyncio.run(scenario())


def test_unavailable_before_the_time_is_synchronized_is_time_uncertain(profile):  # noqa: F811
    import dataclasses
    from types import SimpleNamespace

    from confluxius.core.scheduler import Scheduler
    from confluxius.plugin_api.vocabulary import Flag

    async def scenario():
        clock = FakeClock()
        flagged = []

        def publish(key, point, value, at, quality, flags=frozenset()):
            flagged.append((quality, flags))
            return True

        reader = FakeReader(clock, fail=lambda: CommunicationError("response_timeout"))
        job = dataclasses.replace(make_job(profile, clock, reader, []), publish=publish)
        time = SimpleNamespace(trusted=False, subscribe=lambda callback: None)
        scheduler = Scheduler(clock, stagger_seconds=0.5, time=time)
        scheduler.add(job)
        task = asyncio.create_task(scheduler.run())
        await clock.advance(25)
        await stop(task)
        marks = [flags for quality, flags in flagged if quality is Quality.UNAVAILABLE]
        assert marks == [frozenset({Flag.TIME_UNCERTAIN})]

    asyncio.run(scenario())
