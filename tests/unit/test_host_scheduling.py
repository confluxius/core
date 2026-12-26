import asyncio
import logging
from dataclasses import replace
from pathlib import Path

from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.readplan import DeviceSchedules
from confluxius.core.registry import Registry
from confluxius.core.schedule import Every, Schedule, SunUp
from confluxius.core.scheduler import NightMode
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.plugin_api import (
    DeviceIntegration,
    DeviceProfile,
    Discovery,
    EntityDescription,
    EntityType,
    Field,
    ProfilePoint,
    ProfileVariant,
    ReadGroup,
    Verification,
    discovery_from_profile,
)
from confluxius.plugin_api.manifest import PLATFORMS, Manifest
from confluxius.plugin_api.schema import Issue
from confluxius.plugins.discovery import Candidate
from confluxius.plugins.host import PluginHost
from confluxius.plugins.instances import HostSettings, InstanceConfig, InstanceState
from confluxius.plugins.profiles import load_profile

EXAMPLE = (
    Path(__file__).resolve().parents[2]
    / "examples"
    / "plugins"
    / "example_device"
    / "profiles"
    / "ex_1000.yaml"
)
PROFILE, _ = load_profile(EXAMPLE, default_catalog(), allow_unverified=False)
EVENTS: list[str] = []


class Device(DeviceIntegration):
    settings_schema = Field(kind="object", fields={})
    groups = (ReadGroup(name="main", points=("ac_power",)),)

    async def setup(self, context):
        self.context = context

    async def discover(self):
        found = discovery_from_profile(
            self.context.profile, self.context.variant, device_key="SN1", interval_seconds=1
        )
        return replace(found, read_groups=self.groups)

    async def stop(self):
        EVENTS.append("plugin stop")


class WithPostprocess(Device):
    def postprocess(self, point, values):
        return values["x"]


class NoGroups(Device):
    groups = ()


class FakeScheduler:
    def __init__(self, fail=False):
        self.added = []
        self.fail = fail

    def add(self, job):
        if self.fail:
            raise RuntimeError("boom")
        self.added.append(job)

    def replace(self, instance, jobs):
        if self.fail:
            raise RuntimeError("boom")
        self.added.extend(jobs)
        return True

    def remove(self, instance):
        EVENTS.append(f"remove {instance}")

    def record_push(self, instance, device_uid, run):
        self.pushed = [*getattr(self, "pushed", []), (instance, run)]


class FakeConnection:
    def __init__(self, reader="reader"):
        self._reader = reader

    def reader(self):
        return self._reader


def build(
    cls,
    scheduler,
    *,
    connection=None,
    profile="ex_1000",
    variant="modbus",
    issues=(),
    profile_obj=None,
    profile_check=None,
    settings=None,
    **schedules,
):
    EVENTS.clear()
    clock = FakeClock()
    bus = EventBus()
    registry = Registry(default_catalog())
    selector = SourceSelector(clock, bus, hold_seconds=60)
    states = StateManager(clock, bus, observer=selector.observe)
    host = PluginHost(
        clock=clock,
        bus=bus,
        registry=registry,
        states=states,
        sources=selector,
        settings=settings or HostSettings(default_interval=12.0),
        scheduler=scheduler,
    )
    manifest = Manifest(
        id="dev",
        version="1.0.0",
        kind="device",
        entry="plugin:X",
        api=">=0.33,<0.34",
        platforms=PLATFORMS,
    )
    candidate = Candidate(
        directory=Path("."), manifest=manifest, problems=[], warnings=[], plugin_class=cls
    )
    candidate.profiles.append(profile_obj or PROFILE)
    config = InstanceConfig(
        id="inst",
        plugin="dev",
        enabled=True,
        settings={},
        path=("integrations", 0),
        connection=connection if connection is not None else FakeConnection(),
        profile=profile,
        variant=variant,
        profile_check=profile_check,
        entry_issues=tuple(issues),
        **schedules,
    )
    host.prepare([candidate], [config])
    return host, clock


def run_host(host, clock):
    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        state = host.facts.status()[0].state
        await host.stop(clock.monotonic() + 5)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return state

    return asyncio.run(scenario())


def test_the_effective_groups_become_jobs_and_go_before_the_plugin_stops():
    scheduler = FakeScheduler()
    host, clock = build(Device, scheduler)
    assert run_host(host, clock) is InstanceState.RUNNING
    (job,) = scheduler.added
    assert (job.instance, job.device_key, job.group.name) == ("inst", "SN1", "main")
    assert job.group.points == ("ac_power", "power_scale")  # the helper joined the group
    assert job.group.interval_seconds == 12.0  # the default of the configuration
    assert job.postprocess is None and job.reader == "reader"
    assert EVENTS == ["remove inst", "plugin stop"]


def test_postprocess_is_handed_over_only_when_the_plugin_overrides_it():
    scheduler = FakeScheduler()
    host, clock = build(WithPostprocess, scheduler)
    run_host(host, clock)
    assert scheduler.added[0].postprocess is not None


def test_instance_with_profile_findings_gets_no_job():
    scheduler = FakeScheduler()
    issue = Issue(("integrations", 0, "profile"), "profile_unknown")
    host, clock = build(Device, scheduler, issues=[issue])
    assert run_host(host, clock) is InstanceState.CONFIG_INVALID
    assert scheduler.added == []


def test_nothing_is_scheduled_without_the_needed_parts():
    for kwargs, cls in [
        ({"connection": FakeConnection(reader=None)}, Device),  # the adapter has no reader
        ({"variant": "nope"}, Device),  # no variant
        ({"profile": ""}, Device),  # no profile
        ({}, NoGroups),  # no read groups: the plugin has its own run()
    ]:
        scheduler = FakeScheduler()
        host, clock = build(cls, scheduler, **kwargs)
        asyncio.run(_start_and_stop(host, clock))
        assert scheduler.added == [], kwargs


async def _start_and_stop(host, clock):
    task = asyncio.create_task(host.run())
    await clock.advance(0)
    await host.stop(clock.monotonic() + 5)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


def test_without_a_scheduler_nothing_happens():
    host, clock = build(Device, None)
    assert run_host(host, clock) is InstanceState.RUNNING


def test_a_failing_scheduler_does_not_fail_the_instance():
    host, clock = build(Device, FakeScheduler(fail=True))
    assert run_host(host, clock) is InstanceState.RUNNING


SENSOR = EntityDescription(
    point="energy",
    name="Energy",
    entity_type=EntityType.SENSOR,
    measurement_class="energy",
    unit="kWh",
    value_behavior="total_increasing",
)


def stream_profile():
    point = ProfilePoint(name="energy", entity=SENSOR, stages={"decode": {"type": "u16"}})
    variant = ProfileVariant(name="stream", transport="meter", points={"energy": {"address": 0}})
    return DeviceProfile(
        key="m",
        manufacturer="m",
        model="m",
        firmware_from=None,
        firmware_to=None,
        verification=Verification.UNVERIFIED,
        points={"energy": point},
        variants={"stream": variant},
        test_cases=(),
    )


class Pusher(DeviceIntegration):
    """Learns its device in run() and evaluates values; stop() still evaluates one."""

    learns_devices = True
    settings_schema = Field(kind="object", fields={})

    async def setup(self, context):
        self.context = context

    async def discover(self):
        raise AssertionError("the host must not call discover()")

    async def run(self):
        self.context.register_device(Discovery(device_key="SN1", name="M", entities=(SENSOR,)))
        self.context.evaluate("SN1", stream_profile(), {"energy": (1,)})
        await asyncio.Event().wait()

    async def stop(self):
        # run() may still push until stop() has taken effect: such a run is not recorded
        self.context.evaluate("SN1", stream_profile(), {"energy": (2,)}, group="late")


def test_runs_evaluated_after_the_release_began_are_not_recorded():
    scheduler = FakeScheduler()
    host, clock = build(Pusher, scheduler)
    run_host(host, clock)
    assert [(instance, run.group) for instance, run in scheduler.pushed] == [("inst", "telegram")]


class TwoPointDevice(Device):
    groups = (ReadGroup(name="main", points=("ac_power", "charge_limit")),)


def test_device_schedules_reach_the_scheduler():
    hourly = frozenset({Schedule(Every(120.0))})
    scheduler = FakeScheduler()
    host, clock = build(
        TwoPointDevice,
        scheduler,
        device_schedules={"SN1": DeviceSchedules(None, {"charge_limit": hourly})},
    )
    assert run_host(host, clock) is InstanceState.RUNNING
    by_schedule = {job.group.schedules: job.group for job in scheduler.added}
    assert set(by_schedule) == {frozenset({Schedule(Every(12.0))}), hourly}
    assert "charge_limit" in by_schedule[hourly].publish
    assert "ac_power" not in by_schedule[hourly].publish


def test_night_mode_reaches_the_jobs():
    mode = NightMode(night=SunUp(False, 30, 30), day=SunUp(True, 30, 30), interval=300)
    scheduler = FakeScheduler()
    host, clock = build(Device, scheduler, night=mode)
    assert run_host(host, clock) is InstanceState.RUNNING
    assert [job.night for job in scheduler.added] == [mode]


class ResourceConnection(FakeConnection):
    resource = "gw"
    min_pause = 0.2


def test_jobs_know_their_resource_and_pause():
    scheduler = FakeScheduler()
    host, clock = build(Device, scheduler, connection=ResourceConnection())
    assert run_host(host, clock) is InstanceState.RUNNING
    assert {(job.resource, job.min_pause) for job in scheduler.added} == {("gw", 0.2)}


def test_schedules_for_an_unknown_device_key_warn(caplog):
    caplog.set_level(logging.WARNING)
    devices = {"SN9": DeviceSchedules(schedules=frozenset({Schedule(Every(10.0))}))}
    host, clock = build(Device, FakeScheduler(), device_schedules=devices)
    assert run_host(host, clock) is InstanceState.RUNNING
    assert caplog.text.count("schedule_unknown_device") == 1


def test_schedules_on_a_device_without_read_groups_warn(caplog):
    caplog.set_level(logging.WARNING)
    host, clock = build(NoGroups, FakeScheduler(), schedules=frozenset({Schedule(Every(10.0))}))
    assert run_host(host, clock) is InstanceState.RUNNING
    assert caplog.text.count("schedule_not_applicable") == 1


def test_no_schedule_warnings_without_schedules(caplog):
    caplog.set_level(logging.WARNING)
    host, clock = build(NoGroups, FakeScheduler())
    assert run_host(host, clock) is InstanceState.RUNNING
    assert "schedule_" not in caplog.text
