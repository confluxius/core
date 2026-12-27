"""use_profile: a plugin that learns its device hands the profile to the scheduler (API 0.8)."""

import asyncio
from dataclasses import replace
from typing import ClassVar

import pytest
from test_host_scheduling import EVENTS, PROFILE, FakeScheduler, build, run_host

from confluxius.plugin_api import (
    DeviceIntegration,
    Field,
    PluginError,
    ReadGroup,
    discovery_from_profile,
)


def discovery(context, *groups):
    found = discovery_from_profile(PROFILE, PROFILE.variants["modbus"], device_key="SN1")
    return replace(found, read_groups=groups)


class Learner(DeviceIntegration):
    learns_devices = True
    settings_schema = Field(kind="object", fields={})
    calls = ((ReadGroup(name="main", points=("ac_power",), interval_seconds=10),),)
    errors: ClassVar[list] = []

    async def setup(self, context):
        self.context = context

    async def discover(self):
        raise AssertionError("the host must not call discover()")

    async def run(self):
        for groups in self.calls:
            self.context.use_profile(discovery(self.context, *groups), PROFILE, "modbus")
        await asyncio.Event().wait()


class Twice(Learner):
    calls = (
        (ReadGroup(name="main", points=("ac_power",), interval_seconds=10),),
        (
            ReadGroup(name="a", points=("ac_power",)),
            ReadGroup(name="b", points=("charge_limit",)),
        ),
    )


class NotLearning(Learner):
    learns_devices = False

    async def discover(self):
        return discovery(self.context)

    async def run(self):
        try:
            self.context.use_profile(discovery(self.context), PROFILE, "modbus")
        except PluginError as error:
            Learner.errors.append(error.code)
        await asyncio.Event().wait()


class UnknownVariant(Learner):
    async def run(self):
        try:
            self.context.use_profile(discovery(self.context), PROFILE, "nope")
        except PluginError as error:
            Learner.errors.append(error.code)
        await asyncio.Event().wait()


class Scheduler(FakeScheduler):
    """Keeps the jobs by instance like the real one."""

    def add(self, job):
        super().add(job)
        EVENTS.append(f"add {job.group.name}")

    def replace(self, instance, jobs):
        self.remove(instance)
        for job in jobs:
            self.add(job)
        return True

    def jobs(self, instance):
        return [j for j in self.added if j.instance == instance]

    def remove(self, instance):
        super().remove(instance)
        self.added = [j for j in self.added if j.instance != instance]


def test_use_profile_schedules_groups():
    scheduler = Scheduler()
    host, clock = build(Learner, scheduler)
    scheduler.remove = lambda instance: None  # keep the jobs for the look after the stop
    run_host(host, clock)
    added = scheduler.added
    assert len(added) == 1
    assert added[0].group.interval_seconds == 10
    assert added[0].reader == "reader" and added[0].device_key == "SN1"


def test_use_profile_twice_replaces_jobs():
    scheduler = Scheduler()
    host, clock = build(Twice, scheduler)
    scheduler.removed = []
    original = scheduler.remove

    def remove(instance):
        scheduler.removed.append([j.group.name for j in scheduler.added])
        original(instance)

    scheduler.remove = remove
    run_host(host, clock)
    # first call: nothing to cancel; second: the old job "main" is removed before a, b are added
    assert scheduler.removed[:2] == [[], ["main"]]
    assert EVENTS[:4] == ["remove inst", "add main", "remove inst", "add a"]
    assert EVENTS[4] == "add b"


def test_use_profile_without_learns_devices_fails(monkeypatch):
    monkeypatch.setattr(Learner, "errors", [])
    scheduler = Scheduler()
    host, clock = build(NotLearning, scheduler)
    run_host(host, clock)
    assert Learner.errors == ["not_learning"]


def test_use_profile_unknown_variant_fails(monkeypatch):
    monkeypatch.setattr(Learner, "errors", [])
    host, clock = build(UnknownVariant, Scheduler())
    run_host(host, clock)
    assert Learner.errors == ["unknown_variant"]


def test_use_profile_jobs_removed_on_release():
    scheduler = Scheduler()
    host, clock = build(Learner, scheduler)
    run_host(host, clock)
    assert scheduler.jobs("inst") == []
    assert EVENTS[-2:] == ["add main", "remove inst"]


@pytest.mark.parametrize("name", ["auth_required", "auth_failed"])
def test_auth_codes_known(name):
    from confluxius.plugin_api import CommunicationError

    assert CommunicationError(name).code == name


def test_use_profile_for_another_device_retires_the_old_one():
    from decimal import Decimal

    from test_plugin_context import make_context

    from confluxius.core.registry import entity_uid
    from confluxius.plugin_api import PluginKind, Quality

    ctx, registry, states, *_ = make_context(PluginKind.DEVICE)
    ctx._learns_devices = True
    variant = PROFILE.variants["modbus"]

    def use(key):
        found = discovery_from_profile(PROFILE, variant, device_key=key)
        ctx.use_profile(found, PROFILE, "modbus")
        return found

    first = use("A")
    old = [entity_uid("example_device", "A", e.point) for e in first.entities]
    for e in first.entities:
        ctx.publish("A", e.point, Decimal(1))
    use("A")  # the same device again: nothing is retired
    assert all(not registry.entity(uid).orphaned for uid in old)
    second = use("B")
    new = [entity_uid("example_device", "B", e.point) for e in second.entities]
    assert all(registry.entity(uid).orphaned for uid in old)
    assert all(states.get(uid).quality is Quality.UNAVAILABLE for uid in old)
    assert all(not registry.entity(uid).orphaned for uid in new)
    ctx.publish("B", second.entities[0].point, Decimal(2))
    assert states.get(new[0]).quality is Quality.VALID


def test_the_learned_profile_is_what_a_report_names():
    host, clock = build(Learner, Scheduler())
    inst = host._instances["inst"]
    inst.config = replace(inst.config, profile=None)
    assert host.facts.feedback_kind("inst") is None  # nothing learned yet

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        found = host.facts.feedback_kind("inst"), host.facts.profile_in_use("inst")
        checked = host.facts.profile_check_state("inst")
        await host.stop(clock.monotonic() + 5)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return found, checked

    (kind, used), checked = asyncio.run(scenario())
    assert kind == "profile"
    assert (used["profile"], used["variant"]) == (PROFILE.key, "modbus")
    assert checked == "not_required"  # nobody is asked to verify it
