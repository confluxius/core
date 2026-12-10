import asyncio
import dataclasses
import logging
from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.readplan import plan_groups, shortest_every
from confluxius.core.schedule import Every, Schedule, parse_schedules
from confluxius.core.scheduler import ReadJob, Scheduler
from confluxius.core.suncalendar import SunCalendar
from confluxius.plugin_api import ReadGroup
from confluxius.plugin_api.vocabulary import Flag, Quality
from confluxius.plugins.profiles import load_profile
from tests.unit.test_scheduler import EXAMPLE, FakeConnection, FakeReader

CAL = SunCalendar(50.0, 8.0, 0.0, "Europe/Berlin")
Z = CAL.zone


def local(y, m, d, hh, mm, ss=0):
    return datetime(y, m, d, hh, mm, ss, tzinfo=Z).astimezone(UTC)


@pytest.fixture
def profile():
    loaded, problems = load_profile(EXAMPLE, default_catalog(), allow_unverified=False)
    assert problems == []
    return loaded


def sets(*raw):
    found, issues = parse_schedules(list(raw), ())
    assert issues == []
    return found


def job_with(profile, reader, schedules, published=None, *, instance="dev"):
    variant = profile.variants["modbus"]
    (group,) = plan_groups(
        profile, variant, [ReadGroup(name="main", points=("ac_power",))], default_interval=30
    )
    shortest = shortest_every(schedules)
    group = dataclasses.replace(
        group, schedules=schedules, interval_seconds=shortest if shortest else 3600.0
    )
    sink = [] if published is None else published

    def publish(key, point, value, at, quality, flags=frozenset()):
        sink.append((point, value, at, quality, flags))
        return True

    return ReadJob(
        instance=instance,
        device_key="SN1",
        device_uid="example_device:SN1",
        group=group,
        profile=profile,
        variant=variant,
        connection=FakeConnection(),
        reader=reader,
        publish=publish,
        postprocess=None,
    )


def serve(clock, *jobs, **options):
    scheduler = Scheduler(clock, calendar=CAL, zone=Z, **options)
    for job in jobs:
        scheduler.add(job)
    return scheduler, asyncio.create_task(scheduler.run())


async def stop(task):
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


def test_every_with_sun_up_first_run_at_sunrise(profile):
    async def scenario():
        start = local(2026, 11, 20, 3, 0)
        clock = FakeClock(start)
        reader = FakeReader(clock)
        job = job_with(profile, reader, sets({"every": "1h", "when": [{"sun": "up"}]}))
        _, task = serve(clock, job)
        sunrise = CAL.times(date(2026, 11, 20)).sunrise
        until = (sunrise - start).total_seconds()
        await clock.advance(until - 1)
        assert reader.starts == []
        await clock.advance(2)
        await stop(task)
        assert reader.starts == [pytest.approx(until, abs=1e-3)]

    asyncio.run(scenario())


def test_entity_condition_false_counts_condition_skipped(profile):
    async def scenario():
        clock = FakeClock(local(2026, 11, 20, 12, 0))
        states = {"shelly:abc:switch": SimpleNamespace(value="off", quality=Quality.VALID)}
        reader = FakeReader(clock)
        schedules = sets({"every": 10, "when": [{"entity": "shelly:abc:switch", "is": "on"}]})
        scheduler, task = serve(clock, job_with(profile, reader, schedules), state_of=states.get)
        await clock.advance(25)
        stats = scheduler.stats("dev")["main"]
        assert (stats.runs, stats.condition_skipped, stats.skipped) == (0, 3, 0)
        states["shelly:abc:switch"] = SimpleNamespace(value="on", quality=Quality.VALID)
        await clock.advance(10)
        await stop(task)
        assert reader.starts == [30.0]

    asyncio.run(scenario())


def test_stale_or_missing_entity_does_not_satisfy(profile):
    async def scenario():
        clock = FakeClock(local(2026, 11, 20, 12, 0))
        states = {"a:b:c": SimpleNamespace(value="on", quality=Quality.STALE)}
        reader = FakeReader(clock)
        schedules = sets(
            {"every": 10, "when": [{"entity": "a:b:c", "is": "on"}]},
            {"every": 10, "when": [{"entity": "a:b:missing", "is": "on"}]},
        )
        scheduler, task = serve(clock, job_with(profile, reader, schedules), state_of=states.get)
        await clock.advance(25)
        await stop(task)
        assert reader.starts == []
        assert scheduler.stats("dev")["main"].condition_skipped >= 3

    asyncio.run(scenario())


def test_long_run_across_edge_counts_skips_once(profile):
    async def scenario():
        start = local(2026, 11, 20, 9, 59, 35)
        clock = FakeClock(start)
        reader = FakeReader(clock, delay=40)
        schedules = sets({"every": 10, "when": [{"window": {"from": "08:00", "to": "10:00"}}]})
        scheduler, task = serve(clock, job_with(profile, reader, schedules))
        await clock.advance(300)
        stats = scheduler.stats("dev")["main"]
        await stop(task)
        assert stats.runs == 1
        assert stats.skipped == 2  # 09:59:45 and 09:59:55; 10:00:05 is outside the window
        assert stats.next_run == local(2026, 11, 21, 8, 0)
        assert reader.max_running == 1

    asyncio.run(scenario())


def test_next_run_and_active_schedule_in_stats(profile):
    async def scenario():
        start = local(2026, 11, 20, 12, 0)
        clock = FakeClock(start)
        reader = FakeReader(clock)
        scheduler, task = serve(clock, job_with(profile, reader, sets({"every": 10})))
        await clock.advance(1)
        stats = scheduler.stats("dev")["main"]
        await stop(task)
        assert stats.next_run == start + timedelta(seconds=10)
        assert stats.active_schedule == Schedule(Every(10.0))

    asyncio.run(scenario())


def test_self_referencing_condition_warns(profile, caplog):
    caplog.set_level(logging.WARNING)
    clock = FakeClock(local(2026, 11, 20, 12, 0))
    schedules = sets({"every": 10, "when": [{"entity": "example_device:SN1:ac_power", "above": 0}]})
    scheduler = Scheduler(clock, calendar=CAL, zone=Z)
    scheduler.add(job_with(profile, FakeReader(clock), schedules))
    assert caplog.text.count("schedule_self_condition") == 1


def test_clock_schedule_without_zone_is_not_run(profile, caplog):
    async def scenario():
        clock = FakeClock(local(2026, 11, 20, 12, 0))
        reader = FakeReader(clock)
        scheduler = Scheduler(clock)
        scheduler.add(job_with(profile, reader, sets({"at": "12:00:00"[:5]})))
        task = asyncio.create_task(scheduler.run())
        await clock.advance(86400 * 2)
        await stop(task)
        assert reader.starts == []

    caplog.set_level(logging.WARNING)
    asyncio.run(scenario())
    assert caplog.text.count("schedule_needs_timezone") == 1


def test_at_runs_at_its_local_time(profile):
    async def scenario():
        start = local(2026, 11, 20, 13, 0)
        clock = FakeClock(start)
        reader = FakeReader(clock)
        _, task = serve(clock, job_with(profile, reader, sets({"at": "14:05"})))
        await clock.advance(86400 + 7200)
        await stop(task)
        assert reader.starts == [3900.0, 3900.0 + 86400]

    asyncio.run(scenario())


class FakeTime:
    def __init__(self, trusted=True):
        self.trusted = trusted
        self.callbacks = []

    def subscribe(self, callback):
        self.callbacks.append(callback)

    def signal(self, delta):
        for callback in self.callbacks:
            callback(delta)


def test_backward_jump_keeps_interval_and_does_not_repeat_at(profile):
    async def scenario():
        start = local(2026, 11, 20, 11, 59, 55)
        clock = FakeClock(start)
        time = FakeTime()
        every_reader, at_reader = FakeReader(clock), FakeReader(clock)
        every = job_with(profile, every_reader, sets({"every": 10}), instance="a")
        at = job_with(profile, at_reader, sets({"at": "12:00"}), instance="b")
        _, task = serve(clock, every, at, time=time, stagger_seconds=0)
        await clock.advance(10)  # 12:00:05, the at-group ran at 12:00
        assert at_reader.starts == [5.0]
        clock.set_utc(clock.utc_now() - timedelta(hours=1))
        time.signal(-3600.0)
        await clock.advance(40)
        assert every_reader.starts == [0.0, 10.0, 20.0, 30.0, 40.0, 50.0]
        await clock.advance(86400 - 45 - 1)  # wall: 12:00 of the next day minus 1 s, plus 1 h
        assert at_reader.starts == [5.0]
        await clock.advance(3600 + 2)
        await stop(task)
        assert at_reader.starts == [5.0, pytest.approx(5.0 + 86400 + 3600)]

    asyncio.run(scenario())


def test_values_before_sync_are_time_uncertain(profile):
    async def scenario():
        clock = FakeClock(local(2026, 11, 20, 11, 59, 55))
        time = FakeTime(trusted=False)
        published, at_reader = [], FakeReader(clock)
        every = job_with(profile, FakeReader(clock), sets({"every": 10}), published, instance="a")
        at = job_with(profile, at_reader, sets({"at": "12:00"}), instance="b")
        _, task = serve(clock, every, at, time=time)
        await clock.advance(15)
        assert published and all(flags == {Flag.TIME_UNCERTAIN} for *_, flags in published)
        assert all(quality is Quality.VALID for *_, quality, _ in published)
        assert at_reader.starts == []
        time.trusted = True
        time.signal(0.0)
        published.clear()
        await clock.advance(10)
        await stop(task)
        assert published and all(flags == frozenset() for *_, flags in published)

    asyncio.run(scenario())


def test_backward_jump_does_not_repeat_at_in_a_mixed_group(profile):
    async def scenario():
        clock = FakeClock(local(2026, 11, 20, 11, 59, 55))
        time = FakeTime()
        reader = FakeReader(clock)
        job = job_with(profile, reader, sets({"at": "12:00"}, {"every": "7m"}))
        _, task = serve(clock, job, time=time)
        await clock.advance(10)
        assert reader.starts == [0.0, 5.0]  # every at the start, at at 12:00
        clock.set_utc(clock.utc_now() - timedelta(hours=1))
        time.signal(-3600.0)
        await clock.advance(3700)
        await stop(task)
        assert not [s for s in reader.starts if 3600 <= s <= 3610]  # 12:00 of the new wall time
        assert reader.starts[2:5] == [425.0, 845.0, 1265.0]  # the pace follows the last run

    asyncio.run(scenario())


def test_entity_never_published_warns_once_after_the_start_grace(profile, caplog):
    async def scenario():
        clock = FakeClock(local(2026, 11, 20, 12, 0))
        schedules = sets({"every": 10, "when": [{"entity": "a:b:missing", "is": "on"}]})
        _, task = serve(clock, job_with(profile, FakeReader(clock), schedules), state_of={}.get)
        await clock.advance(200)
        assert "schedule_entity_unknown" not in caplog.text
        await clock.advance(400)
        await stop(task)

    caplog.set_level(logging.WARNING)
    asyncio.run(scenario())
    assert caplog.text.count("schedule_entity_unknown") == 1


def test_a_backward_jump_of_a_year_does_not_block_at(profile):
    async def scenario():
        clock = FakeClock(local(2026, 11, 20, 11, 59, 55))
        time = FakeTime()
        reader = FakeReader(clock)
        _, task = serve(clock, job_with(profile, reader, sets({"at": "12:00"})), time=time)
        await clock.advance(10)
        assert reader.starts == [5.0]  # 12:00 of 2026-11-20
        clock.set_utc(clock.utc_now() - timedelta(days=365))  # a dead RTC battery, say
        time.signal(-365 * 86400.0)
        await clock.advance(86400 + 10)
        await stop(task)
        assert len(reader.starts) == 2  # 12:00 of the new wall day still runs

    asyncio.run(scenario())


def test_a_sun_group_starts_once_the_place_arrives(profile):
    async def scenario():
        start = local(2026, 11, 20, 3, 0)
        clock = FakeClock(start)
        reader = FakeReader(clock)
        scheduler = Scheduler(clock)
        scheduler.add(job_with(profile, reader, sets({"every": "1h", "when": [{"sun": "up"}]})))
        task = asyncio.create_task(scheduler.run())
        await clock.advance(600)
        assert reader.starts == []
        scheduler.set_place(CAL, Z)
        sunrise = CAL.times(date(2026, 11, 20)).sunrise
        await clock.advance((sunrise - start).total_seconds() - 600 + 2)
        await stop(task)
        assert len(reader.starts) == 1

    asyncio.run(scenario())


def test_without_a_place_again_a_sun_group_is_no_longer_planned(profile, caplog):
    async def scenario():
        clock = FakeClock(local(2026, 11, 20, 12, 0))
        reader = FakeReader(clock)
        job = job_with(profile, reader, sets({"every": "1h", "when": [{"sun": "up"}]}))
        scheduler, task = serve(clock, job)
        await clock.advance(10)
        before = len(reader.starts)
        scheduler.set_place(None, None)
        await clock.advance(86400)
        await stop(task)
        assert len(reader.starts) == before

    caplog.set_level(logging.WARNING)
    asyncio.run(scenario())
    assert "not scheduled" in caplog.text


def test_a_failure_outside_the_run_does_not_end_the_group(profile, caplog):
    # code around the run (conditions, planning, counting) may fail: the group goes on
    async def scenario():
        clock = FakeClock(local(2026, 11, 20, 12, 0))
        calls = []

        def state_of(uid):
            calls.append(uid)
            if len(calls) <= 2:
                raise RuntimeError("secret 4711")
            return SimpleNamespace(value="on", quality=Quality.VALID)

        reader = FakeReader(clock)
        schedules = sets({"every": 10, "when": [{"entity": "shelly:abc:switch", "is": "on"}]})
        _, task = serve(clock, job_with(profile, reader, schedules), state_of=state_of)
        await clock.advance(200)
        done = task.done()
        await stop(task)
        return done, reader.starts

    caplog.set_level(logging.WARNING)
    done, starts = asyncio.run(scenario())
    assert not done
    assert starts  # it reads again after the pause
    assert caplog.text.count("read dev/main: scheduling failed: RuntimeError") == 1
    assert "4711" not in caplog.text
