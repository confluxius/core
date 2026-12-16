import asyncio
import dataclasses
from datetime import date, timedelta
from itertools import pairwise

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.schedule import SunUp
from confluxius.core.scheduler import NightMode
from confluxius.plugin_api import CommunicationError
from confluxius.plugins.profiles import load_profile
from tests.unit.test_scheduler import EXAMPLE, FakeReader
from tests.unit.test_scheduler_schedules import (
    CAL,
    FakeTime,
    job_with,
    local,
    serve,
    sets,
    stop,
)


@pytest.fixture
def profile():
    loaded, problems = load_profile(EXAMPLE, default_catalog(), allow_unverified=False)
    assert problems == []
    return loaded


NIGHT = NightMode(night=SunUp(False), day=SunUp(True), interval=300)


def night_job(profile, reader, schedules, mode=NIGHT, offline_expected=None):
    job = job_with(profile, reader, schedules)
    return dataclasses.replace(job, night=mode, offline_expected=offline_expected)


def failing_until(clock, moment, code="response_timeout"):
    def fail():
        return CommunicationError(code) if clock.utc_now() < moment else None

    return fail


def test_asleep_at_night_runs_every_night_interval(profile):
    async def scenario():
        clock = FakeClock(local(2026, 11, 20, 23, 0))
        reader = FakeReader(clock, fail=lambda: CommunicationError("response_timeout"))
        scheduler, task = serve(clock, night_job(profile, reader, sets({"every": 10})))
        await clock.advance(7200)
        stats = scheduler.stats("dev")["main"]
        await stop(task)
        assert reader.starts == [300.0 * n for n in range(25)]
        assert stats.night == "asleep"

    asyncio.run(scenario())


def test_answer_at_night_wakes_the_group(profile):
    async def scenario():
        clock = FakeClock(local(2026, 11, 21, 4, 50))
        reader = FakeReader(clock, fail=failing_until(clock, local(2026, 11, 21, 5, 0)))
        scheduler, task = serve(clock, night_job(profile, reader, sets({"every": 10})))
        await clock.advance(630)
        stats = scheduler.stats("dev")["main"]
        await stop(task)
        assert reader.starts == [0.0, 300.0, 600.0, 610.0, 620.0, 630.0]
        assert stats.night == "awake"

    asyncio.run(scenario())


def test_answering_device_stays_awake_into_the_night(profile):
    async def scenario():
        sunset = CAL.times(date(2026, 11, 20)).sunset
        clock = FakeClock(sunset.replace(microsecond=0) - timedelta(seconds=35))
        reader = FakeReader(clock)
        scheduler, task = serve(clock, night_job(profile, reader, sets({"every": 10})))
        await clock.advance(120)
        stats = scheduler.stats("dev")["main"]
        await stop(task)
        gaps = [b - a for a, b in pairwise(reader.starts)]
        assert max(gaps) <= 10.0 + 1e-6  # no night pause at the start of the night
        assert reader.starts[-1] > 110.0
        assert stats.night == "awake"

    asyncio.run(scenario())


def test_silent_device_sleeps_at_the_start_of_the_night(profile):
    async def scenario():
        sunset = CAL.times(date(2026, 11, 20)).sunset
        clock = FakeClock(sunset.replace(microsecond=0) - timedelta(seconds=35))
        reader = FakeReader(clock, fail=lambda: CommunicationError("response_timeout"))
        scheduler, task = serve(clock, night_job(profile, reader, sets({"every": 10})))
        await clock.advance(120)
        stats = scheduler.stats("dev")["main"]
        await stop(task)
        assert all(start < 40.0 for start in reader.starts)  # night pace after sunset
        assert stats.night == "asleep"

    asyncio.run(scenario())


@pytest.mark.parametrize(("code", "pace"), [("frame_error", 10.0), ("response_timeout", 300.0)])
def test_timeout_sends_it_back_to_sleep_frame_error_does_not(profile, code, pace):
    async def scenario():
        clock = FakeClock(local(2026, 11, 21, 1, 0))
        broken = local(2026, 11, 21, 1, 0, 25)
        reader = FakeReader(
            clock,
            fail=lambda: CommunicationError(code) if clock.utc_now() >= broken else None,
        )
        _, task = serve(clock, night_job(profile, reader, sets({"every": 10})))
        await clock.advance(400)
        await stop(task)
        assert reader.starts[:4] == [0.0, 10.0, 20.0, 30.0]  # awake after the first answer
        assert reader.starts[4] == 30.0 + pace

    asyncio.run(scenario())


def test_night_interval_zero_never_asks_at_night(profile):
    async def scenario():
        start = local(2026, 11, 20, 23, 0)
        clock = FakeClock(start)
        reader = FakeReader(clock)
        mode = dataclasses.replace(NIGHT, interval=0)
        _, task = serve(clock, night_job(profile, reader, sets({"every": 10}), mode))
        sunrise = CAL.times(date(2026, 11, 21)).sunrise
        until = (sunrise - start).total_seconds()
        await clock.advance(until + 5)
        await stop(task)
        assert reader.starts == [pytest.approx(until, abs=1e-3)]

    asyncio.run(scenario())


def test_hourly_group_stays_hourly_at_night(profile):
    async def scenario():
        clock = FakeClock(local(2026, 11, 20, 23, 0))
        reader = FakeReader(clock, fail=lambda: CommunicationError("response_timeout"))
        _, task = serve(clock, night_job(profile, reader, sets({"every": "1h"})))
        await clock.advance(7200)
        await stop(task)
        assert reader.starts == [0.0, 3600.0, 7200.0]

    asyncio.run(scenario())


def test_night_counts_expected_offline(profile):
    async def scenario():
        clock = FakeClock(local(2026, 11, 20, 23, 0))
        reader = FakeReader(clock, fail=lambda: CommunicationError("response_timeout"))
        job = night_job(profile, reader, sets({"every": 10}), offline_expected=lambda: True)
        scheduler, task = serve(clock, job)
        await clock.advance(600)
        stats = scheduler.stats("dev")["main"]
        await stop(task)
        assert (stats.expected_offline_failures, stats.errors) == (3, 0)

    asyncio.run(scenario())


def test_by_day_the_night_field_is_empty(profile):
    async def scenario():
        clock = FakeClock(local(2026, 11, 20, 12, 0))
        reader = FakeReader(clock)
        scheduler, task = serve(clock, night_job(profile, reader, sets({"every": 10})))
        await clock.advance(25)
        stats = scheduler.stats("dev")["main"]
        await stop(task)
        assert reader.starts == [0.0, 10.0, 20.0]
        assert stats.night is None

    asyncio.run(scenario())


def test_untrusted_time_has_no_night(profile):
    async def scenario():
        clock = FakeClock(local(2026, 11, 20, 23, 0))
        reader = FakeReader(clock, fail=lambda: CommunicationError("response_timeout"))
        job = night_job(profile, reader, sets({"every": 10}), offline_expected=lambda: True)
        scheduler, task = serve(clock, job, time=FakeTime(trusted=False))
        await clock.advance(25)
        stats = scheduler.stats("dev")["main"]
        await stop(task)
        assert reader.starts == [0.0, 10.0, 20.0]
        assert (stats.expected_offline_failures, stats.errors, stats.night) == (0, 3, None)

    asyncio.run(scenario())
