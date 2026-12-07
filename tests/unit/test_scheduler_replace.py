"""Scheduler.replace swaps the jobs of an instance, or changes nothing if planning fails."""

import asyncio
import logging
from pathlib import Path

import pytest
from test_scheduler import FakeReader, make_job

from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.scheduler import LastRun, Scheduler
from confluxius.plugins.profiles import load_profile

EXAMPLE = (
    Path(__file__).resolve().parents[2]
    / "examples"
    / "plugins"
    / "example_device"
    / "profiles"
    / "ex_1000.yaml"
)


@pytest.fixture
def profile():
    loaded, problems = load_profile(EXAMPLE, default_catalog(), allow_unverified=False)
    assert problems == []
    return loaded


def test_replace_swaps_jobs(profile):
    async def scenario():
        clock = FakeClock()
        scheduler = Scheduler(clock)
        old = make_job(profile, clock, FakeReader(clock), [])
        scheduler.add(old)
        task = asyncio.create_task(scheduler.run())
        await clock.advance(1)
        new = make_job(profile, clock, FakeReader(clock), [], points=("charge_limit",))
        assert scheduler.replace("dev", [new]) is True
        assert scheduler.jobs("dev") == [new]
        await clock.advance(1)
        assert scheduler.stats("dev")["main"].runs == 1  # the new job started its own count
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())


def test_replace_other_instances_stay(profile):
    clock = FakeClock()
    scheduler = Scheduler(clock)
    other = make_job(profile, clock, FakeReader(clock), [], instance="other")
    scheduler.add(other)
    scheduler.replace("dev", [make_job(profile, clock, FakeReader(clock), [])])
    assert scheduler.jobs("other") == [other]


def test_replace_keeps_old_jobs_if_planning_fails(profile, caplog):
    class Broken(FakeReader):
        def plan(self, addresses, options):
            raise ValueError("secret text")

    async def scenario():
        clock = FakeClock()
        scheduler = Scheduler(clock)
        old_reader = FakeReader(clock)
        old = make_job(profile, clock, old_reader, [])
        scheduler.add(old)
        task = asyncio.create_task(scheduler.run())
        broken = make_job(profile, clock, Broken(clock), [], points=("charge_limit",))
        caplog.set_level(logging.WARNING)
        assert scheduler.replace("dev", [broken]) is False
        assert scheduler.jobs("dev") == [old]
        await clock.advance(25)
        assert len(old_reader.starts) == 3  # the old job runs on
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(scenario())
    assert "ValueError" in caplog.text and "secret text" not in caplog.text


def test_replace_forgets_pushed_runs_like_remove(profile):
    clock = FakeClock()
    scheduler = Scheduler(clock)
    run = LastRun(
        group="telegram", started_at=clock.utc_now(), duration_seconds=0.0, error=None, points={}
    )
    scheduler.record_push("dev", "example_device:SN1", run)
    assert scheduler.push_runs("dev") == [run]
    scheduler.replace("dev", [])
    assert scheduler.push_runs("dev") == []
