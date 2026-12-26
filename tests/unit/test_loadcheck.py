import asyncio
import dataclasses
import logging

import pytest

from confluxius.core.clock import FakeClock
from confluxius.core.loadcheck import (
    GroupLoad,
    LoadFinding,
    LoadMonitor,
    ResourceInfo,
    check_load,
    request_estimate,
    run_estimate,
)
from confluxius.core.scheduler import Scheduler, run_once, run_pause
from tests.unit.test_scheduler import FakeConnection, FakeReader
from tests.unit.test_scheduler_night_mode import profile  # noqa: F401 - fixture
from tests.unit.test_scheduler_schedules import job_with, local, sets, stop

BUS = ResourceInfo("serial", 9600)


def test_estimate_at_9600_baud():
    assert request_estimate(BUS) == pytest.approx(0.1167, abs=1e-3)


def test_estimates_by_kind():
    assert request_estimate(ResourceInfo("tcp", None)) == pytest.approx(0.05)
    assert request_estimate(ResourceInfo("tcp", 9600)) == request_estimate(BUS)
    assert request_estimate(ResourceInfo("http", None)) == pytest.approx(0.3)
    assert run_estimate(BUS, 4) == pytest.approx(4 * request_estimate(BUS))


def test_pauses_leave_the_bus_free_but_count_for_the_interval():
    groups = [GroupLoad("bus", f"d{n}", "main", 10.0, 2.0, pause_seconds=5.0) for n in range(3)]
    assert check_load(groups) == []  # the pauses of one device are the time of the others
    findings = check_load([GroupLoad("bus", "dev", "slow", 10.0, 2.0, pause_seconds=9.0)])
    assert LoadFinding("interval_shorter_than_run", "bus", "dev/slow", 11.0) in findings


def test_the_pauses_of_all_groups_of_a_device_must_fit():
    groups = [GroupLoad("bus", "dev", f"g{n}", 10.0, 1.0, pause_seconds=2.0) for n in range(3)]
    assert check_load(groups) == [LoadFinding("bus_overbooked", "bus", None, pytest.approx(0.9))]


@pytest.mark.parametrize(("contiguous", "pause"), [(False, 1.5), (True, 0.5)])
def test_a_run_pauses_once_per_transaction(profile, contiguous, pause):  # noqa: F811
    job = job_with(profile, FakeReader(FakeClock()), sets({"every": 10}))
    group = dataclasses.replace(job.group, contiguous=contiguous)
    assert run_pause(dataclasses.replace(job, group=group, min_pause=0.5), 3) == pause


def test_overbooked_configuration():
    per_run = run_estimate(BUS, 4)
    groups = [GroupLoad("bus", f"dev{n}", "main", 1.0, per_run) for n in range(3)]
    findings = check_load(groups)
    assert findings == [LoadFinding("bus_overbooked", "bus", None, pytest.approx(3 * per_run))]
    assert 3 * per_run > 0.8


def test_interval_shorter_than_measured_run():
    findings = check_load([GroupLoad("bus", "dev", "slow", 10.0, 12.0)])
    assert LoadFinding("interval_shorter_than_run", "bus", "dev/slow", 12.0) in findings


def test_at_only_groups_do_not_count():
    groups = [GroupLoad("bus", "dev", "daily", None, 50.0), GroupLoad("bus", "d2", "m", 10, 1)]
    assert check_load(groups) == []
    monitor = LoadMonitor(lambda resource: BUS)
    monitor.update(groups)
    assert monitor.utilization("bus") == pytest.approx(0.1)


def test_unchecked_kinds_are_left_out():
    monitor = LoadMonitor(lambda resource: None)  # mqtt, serial_stream: no info
    assert monitor.update([GroupLoad("mq", "dev", "main", 1.0, 5.0)]) == []
    assert monitor.utilization("mq") is None


def test_findings_logged_once_per_change(caplog):
    caplog.set_level(logging.INFO)
    monitor = LoadMonitor(lambda resource: BUS)
    heavy = [GroupLoad("bus", f"dev{n}", "main", 1.0, 0.5) for n in range(3)]
    for _ in range(3):
        assert [f.code for f in monitor.update(heavy)] == ["bus_overbooked"]
    assert caplog.text.count("bus_overbooked") == 1
    assert monitor.findings("bus")[0].code == "bus_overbooked"
    monitor.update(heavy[:1])
    assert "load ok" in caplog.text
    assert monitor.findings("bus") == []


def test_scheduler_feeds_measured_durations(profile):  # noqa: F811
    async def scenario():
        clock = FakeClock(local(2026, 11, 20, 12, 0))
        monitor = LoadMonitor(lambda resource: BUS)
        job = dataclasses.replace(
            job_with(profile, FakeReader(clock, delay=2), sets({"every": 10})), resource="bus"
        )
        scheduler = Scheduler(clock, load=monitor)
        scheduler.add(job)
        estimated = monitor.groups("bus")[0].seconds_per_run
        assert estimated == pytest.approx(run_estimate(BUS, 1))
        task = asyncio.create_task(scheduler.run())
        await clock.advance(45)
        await stop(task)
        (group,) = monitor.groups("bus")
        assert 1.9 <= group.seconds_per_run <= 2.1
        assert group.every == 10.0

    asyncio.run(scenario())


def test_bus_seconds_leave_out_the_wait_for_the_bus(profile):  # noqa: F811
    async def scenario():
        clock = FakeClock(local(2026, 11, 20, 12, 0))
        shared = FakeConnection()
        jobs = [
            dataclasses.replace(
                job_with(profile, FakeReader(clock, delay=2), sets({"every": 10}), instance=n),
                connection=shared,
            )
            for n in ("a", "b")
        ]
        runs = asyncio.gather(*(run_once(job, clock=clock) for job in jobs))
        await clock.advance(5)
        return await runs

    first, second = asyncio.run(scenario())
    assert (first.duration_seconds, second.duration_seconds) == (2.0, 4.0)
    assert (first.bus_seconds, second.bus_seconds) == (2.0, 2.0)


def test_overbooked_clears_only_below_the_lower_limit(caplog):
    caplog.set_level(logging.INFO)
    monitor = LoadMonitor(lambda resource: BUS)

    def load(share):
        return monitor.update([GroupLoad("bus", "dev", "main", 10.0, share * 10)])

    assert [f.code for f in load(0.85)] == ["bus_overbooked"]
    assert [f.code for f in load(0.78)] == ["bus_overbooked"]  # still above 0.75
    assert "load ok" not in caplog.text
    assert load(0.70) == []
    assert caplog.text.count("load ok") == 1
    assert load(0.78) == []  # rises again, but not above 0.8
    assert caplog.text.count("bus_overbooked") == 1
