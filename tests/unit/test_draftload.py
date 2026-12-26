import dataclasses

import pytest

from confluxius.core.clock import FakeClock
from confluxius.core.draftload import SchedulerLoadEstimator
from confluxius.core.loadcheck import LoadMonitor, ResourceInfo, run_estimate
from confluxius.core.readplan import DeviceSchedules, instance_schedules, plan_groups
from confluxius.core.scheduler import ReadJob, Scheduler, plan_requests
from confluxius.plugin_api import ReadGroup
from tests.unit.test_scheduler import FakeConnection, FakeReader
from tests.unit.test_scheduler_night_mode import profile  # noqa: F401 - fixture
from tests.unit.test_scheduler_schedules import local, sets

BUS = ResourceInfo("serial", 9600)
GROUPS = (ReadGroup(name="main", points=("ac_power", "charge_limit")),)
PAUSE = 1.0  # makes a run long enough to overbook the bus at a short interval


def entry(identifier="dev", every=30, *, enabled=True, entities=None, devices=None):
    return {
        "id": identifier,
        "plugin": "example_device",
        "enabled": enabled,
        "schedules": [{"every": every}],
        "entities": entities or {},
        "devices": devices or {},
    }


def jobs_for(profile, raw_entry, clock, groups=GROUPS):  # noqa: F811
    """The jobs the host would plan for one device of the entry."""
    variant = profile.variants["modbus"]
    schedules = instance_schedules(raw_entry)
    planned = plan_groups(
        profile,
        variant,
        groups,
        default_interval=30,
        instance=raw_entry["id"],
        device=schedules["device_schedules"].get("SN1"),
        entities=schedules["entity_schedules"],
        integration=schedules["schedules"],
    )
    return [
        ReadJob(
            instance=raw_entry["id"],
            device_key="SN1",
            device_uid="example_device:SN1",
            group=group,
            profile=profile,
            variant=variant,
            connection=FakeConnection(),
            reader=FakeReader(clock),
            publish=lambda *args: True,
            postprocess=None,
            resource="bus",
            min_pause=PAUSE,
            read_groups=groups,
        )
        for group in planned
    ]


def running(profile, raw_entry):  # noqa: F811
    clock = FakeClock(local(2026, 11, 21, 12, 0))
    monitor = LoadMonitor(lambda resource: BUS)
    scheduler = Scheduler(clock, load=monitor)
    for job in jobs_for(profile, raw_entry, clock):
        scheduler.add(job)
    return scheduler, SchedulerLoadEstimator(scheduler, monitor, default_interval=30)


def seconds(job):
    return run_estimate(BUS, len(plan_requests(job)))


def test_unchanged_config_gives_the_running_load(profile):  # noqa: F811
    _, estimator = running(profile, entry())
    load = estimator.estimate({"integrations": [entry()]})
    assert (load.findings, load.unknown) == ((), ())


def test_shorter_interval_overbooks(profile):  # noqa: F811
    _, estimator = running(profile, entry(every=30))
    load = estimator.estimate({"integrations": [entry(every=1)]})
    assert [(f.code, f.resource) for f in load.findings if f.code == "bus_overbooked"] == [
        ("bus_overbooked", "bus")
    ]


def test_entity_schedule_adds_a_group(profile):  # noqa: F811
    _, estimator = running(profile, entry(every=30))
    base = estimator.groups({"integrations": [entry(every=30)]})
    split = estimator.groups(
        {
            "integrations": [
                entry(every=30, entities={"charge_limit": {"schedules": [{"every": 10}]}})
            ]
        }
    )
    assert len(split) == len(base) + 1
    assert sum(g.seconds_per_run / g.every for g in split) > sum(
        g.seconds_per_run / g.every for g in base
    )


def test_device_schedule_is_used(profile):  # noqa: F811
    _, estimator = running(profile, entry(every=30))
    groups = estimator.groups(
        {"integrations": [entry(every=30, devices={"SN1": {"schedules": [{"every": 5}]}})]}
    )
    assert {g.every for g in groups} == {5.0}


def test_measured_duration_is_used_for_an_unchanged_group(profile):  # noqa: F811
    scheduler, estimator = running(profile, entry(every=10))
    for task in scheduler._tasks.values():  # the moving mean of the running group
        task.mean_duration = 2.0
    (group,) = estimator.groups({"integrations": [entry(every=10)]})
    assert group.seconds_per_run == 2.0
    assert group.pause_seconds == pytest.approx(
        PAUSE * len(plan_requests(scheduler.load_basis()[0].job))
    )
    # how often it runs does not change how long it takes
    (rarer,) = estimator.groups({"integrations": [entry(every=20)]})
    assert (rarer.every, rarer.seconds_per_run) == (20.0, 2.0)


def test_a_group_with_other_points_is_estimated(profile):  # noqa: F811
    scheduler, estimator = running(profile, entry(every=10))
    for task in scheduler._tasks.values():
        task.mean_duration = 2.0
    split = entry(every=10, entities={"charge_limit": {"schedules": [{"every": 5}]}})
    assert 2.0 not in {g.seconds_per_run for g in estimator.groups({"integrations": [split]})}


@pytest.mark.parametrize(
    ("settings", "every"),
    [({"interval_seconds": 60}, 60.0), ({}, 5.0), ({"interval_seconds": {"$secret": "x"}}, 5.0)],
)
def test_the_interval_of_the_settings_is_used(profile, settings, every):  # noqa: F811
    """Most plugins take the interval of their main group from this setting."""
    clock = FakeClock(local(2026, 11, 21, 12, 0))
    monitor = LoadMonitor(lambda resource: BUS)
    scheduler = Scheduler(clock, load=monitor)
    raw = dict(entry(), schedules=[])
    groups = (
        ReadGroup(name="main", points=("ac_power",), interval_seconds=5),
        ReadGroup(name="slow", points=("charge_limit",), interval_seconds=300),
    )
    for job in jobs_for(profile, raw, clock, groups):
        scheduler.add(dataclasses.replace(job, interval_setting=5.0))
    estimator = SchedulerLoadEstimator(scheduler, monitor, default_interval=30)
    planned = estimator.groups({"integrations": [{**raw, "settings": settings}]})
    assert {g.group: g.every for g in planned} == {"main": every, "slow": 300.0}


def test_new_integration_is_unknown(profile):  # noqa: F811
    _, estimator = running(profile, entry())
    load = estimator.estimate({"integrations": [entry(), entry("neu", every=1)]})
    assert (load.findings, load.unknown) == ((), ("neu",))


def test_disabled_integration_does_not_count(profile):  # noqa: F811
    _, estimator = running(profile, entry(every=1))
    assert estimator.estimate({"integrations": [entry(every=1)]}).findings
    load = estimator.estimate({"integrations": [entry(every=1, enabled=False)]})
    assert (load.findings, load.unknown) == ((), ())


def test_resource_without_info_is_left_out(profile):  # noqa: F811
    clock = FakeClock(local(2026, 11, 21, 12, 0))
    monitor = LoadMonitor(lambda resource: None)
    scheduler = Scheduler(clock, load=monitor)
    for job in jobs_for(profile, entry(every=1), clock):
        scheduler.add(job)
    estimator = SchedulerLoadEstimator(scheduler, monitor, default_interval=30)
    assert estimator.estimate({"integrations": [entry(every=1)]}).findings == ()


def test_load_basis_lists_jobs_with_a_resource(profile):  # noqa: F811
    scheduler, _ = running(profile, entry())
    basis = scheduler.load_basis()
    assert [b.job.instance for b in basis] == ["dev"]
    assert basis[0].mean_duration is None
    assert basis[0].job.read_groups == GROUPS


def test_instance_schedules_moved():
    raw = entry(
        every=30,
        entities={"ac_power": {"schedules": [{"every": 10}]}},
        devices={
            "SN1": {
                "schedules": [{"every": 5}],
                "entities": {"charge_limit": {"schedules": [{"every": 60}]}},
            }
        },
    )
    found = instance_schedules(raw)
    assert found["schedules"] == sets({"every": 30})
    assert found["entity_schedules"] == {"ac_power": sets({"every": 10})}
    assert found["device_schedules"] == {
        "SN1": DeviceSchedules(
            schedules=sets({"every": 5}), entities={"charge_limit": sets({"every": 60})}
        )
    }
    assert dataclasses.is_dataclass(found["device_schedules"]["SN1"])


def test_draft_default_interval_is_used(profile):  # noqa: F811
    _, estimator = running(profile, entry(every=30))
    raw = dict(entry(), schedules=[])
    load = estimator.estimate({"scheduler": {"default_interval_seconds": 1}, "integrations": [raw]})
    assert "bus_overbooked" in [f.code for f in load.findings]
