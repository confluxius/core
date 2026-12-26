import asyncio

import pytest
from test_scheduler import FakeReader, make_job, profile, serve, stop  # noqa: F401

from confluxius.core.clock import FakeClock
from confluxius.core.scheduler import UNAVAILABLE_AFTER_FAILED_RUNS
from confluxius.plugin_api import CommunicationError, ReadRequest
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


class PartlySilent(FakeReader):
    """Two requests: `ac_power` first, then `charge_limit`; `silent()` names the points whose
    request fails."""

    def __init__(self, clock, silent):
        points = {"ac_power": ("ac_power", "power_scale"), "charge_limit": ("charge_limit",)}
        requests = [ReadRequest(key, wanted, {}) for key, wanted in points.items()]
        super().__init__(clock, requests=requests)
        self.silent = silent

    async def read(self, client, request):
        if request.key in self.silent():
            raise CommunicationError("response_timeout")
        return await super().read(client, request)


def partly_silent_runs(profile, silent_by_run):  # noqa: F811
    """What a group publishes as (run, point, quality), one run every 10 s; `silent_by_run`
    lists the silent points of each run."""

    async def scenario():
        clock = FakeClock()
        published, seen = [], []
        run = [0]
        reader = PartlySilent(clock, lambda: silent_by_run[run[0]])
        job = make_job(profile, clock, reader, published, points=("ac_power", "charge_limit"))
        _, task = serve(clock, job)
        await clock.advance(5)
        for number in range(len(silent_by_run)):
            seen += [(number, p[0], p[3]) for p in published]
            published.clear()
            if number + 1 < len(silent_by_run):
                run[0] = number + 1
                await clock.advance(10)
        await stop(task)
        return seen

    return asyncio.run(scenario())


def lost(seen):
    return sorted((run, point) for run, point, quality in seen if quality is Quality.UNAVAILABLE)


def test_a_value_read_in_the_third_failed_run_stays(profile):  # noqa: F811
    seen = partly_silent_runs(profile, [{"charge_limit"}] * 5)
    assert lost(seen) == [(2, "charge_limit")]
    assert [run for run, point, _ in seen if point == "ac_power"] == [0, 1, 2, 3, 4]


def test_a_value_that_falls_silent_later_is_lost_after_its_own_three_runs(profile):  # noqa: F811
    both = {"ac_power", "charge_limit"}
    seen = partly_silent_runs(profile, [{"charge_limit"}] * 4 + [both] * 5)
    assert lost(seen) == [(2, "charge_limit"), (6, "ac_power")]


def test_a_value_that_came_back_in_a_failed_run_can_be_lost_again(profile):  # noqa: F811
    both = {"ac_power", "charge_limit"}
    # four silent runs: the fifth begins with `ac_power` again
    seen = partly_silent_runs(profile, [both] * 4 + [{"charge_limit"}] + [both] * 3)
    assert (4, "ac_power", Quality.VALID) in seen
    assert lost(seen) == [(2, "ac_power"), (2, "charge_limit"), (7, "ac_power")]
