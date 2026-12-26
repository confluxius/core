"""The host reads the identification, filters the points by firmware and reads it again."""

import asyncio
import logging
import textwrap
from contextlib import asynccontextmanager
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

import pytest

from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.registry import Registry, device_uid
from confluxius.core.scheduler import Scheduler
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.plugin_api import (
    DeviceIntegration,
    Field,
    Priority,
    ReadGroup,
    ReadRequest,
    discovery_from_profile,
)
from confluxius.plugin_api.manifest import PLATFORMS, Manifest
from confluxius.plugin_api.vocabulary import Quality
from confluxius.plugins.discovery import Candidate
from confluxius.plugins.host import PluginHost
from confluxius.plugins.instances import HostSettings, InstanceConfig, InstanceState
from confluxius.plugins.profiles import load_profile

PROFILE_TEXT = textwrap.dedent(
    r"""
    manufacturer: Example
    model: EX-1000
    verification: field_tested
    identify:
      model: {point: model_text, pattern: "EX-1000.*"}
      firmware: {point: firmware_text, pattern: "(\\d+)\\.(\\d+)"}
    points:
      model_text:
        helper: true
        stages: {decode: {type: string}}
      firmware_text:
        helper: true
        stages: {decode: {type: string}}
      ac_power:
        entity: {name: entity.ac_power, entity_type: sensor, measurement_class: power, unit: W,
                 role: pv_production}
        stages: {decode: {type: s16}}
      battery_power:
        entity: {name: entity.battery_power, entity_type: sensor, measurement_class: power,
                 unit: W, role: battery_power, sign_convention: positive_charge}
        stages: {decode: {type: s16}}
        firmware: {from: "2.0", to: null}
    variants:
      modbus:
        transport: modbus
        addressing: register
        points:
          model_text: {address: 100, length: 8}
          firmware_text: {address: 110, length: 4}
          ac_power: {address: 200}
          battery_power: {address: 201}
    """
)


def words(text):
    """A text as the 16-bit registers of a Modbus string."""
    data = text.encode("ascii")
    data += bytes(len(data) % 2)
    return tuple(int.from_bytes(data[i : i + 2], "big") for i in range(0, len(data), 2))


class FakeConnection:
    def __init__(self, reader):
        self._reader = reader
        self.offline = False

    def reader(self):
        return self._reader

    def offline_expected(self):
        return self.offline

    @asynccontextmanager
    async def transaction(self, priority=Priority.SCHEDULED, *, contiguous=False):
        yield "client"


class FakeReader:
    addressing = "register"

    def __init__(self, clock, firmware="1.5"):
        self.clock = clock
        self.firmware = firmware
        self.silent = False
        self.identity_reads = 0
        self.plans = 0
        self.fail_plan_from = None
        self.fail_points = set()  # plan() raises for requests that include one of them
        self.answer_firmware = True

    def plan(self, addresses, options):
        self.plans += 1
        if self.fail_plan_from is not None and self.plans >= self.fail_plan_from:
            raise ValueError("cannot plan")
        if self.fail_points & {a.point for a in addresses}:
            raise ValueError("cannot plan")
        return [ReadRequest("all", tuple(a.point for a in addresses), {})]

    async def read(self, client, request):
        if "firmware_text" in request.points:
            self.identity_reads += 1
            if self.silent:
                await self.clock.sleep(10_000)
        answers = {
            "model_text": words("EX-1000"),
            "firmware_text": words(self.firmware),
            "ac_power": (500,),
            "battery_power": (5,),
        }
        if not self.answer_firmware:
            del answers["firmware_text"]
        return {p: answers[p] for p in request.points if p in answers}


class Device(DeviceIntegration):
    settings_schema = Field(kind="object", fields={})

    async def setup(self, context):
        self.context = context

    async def discover(self):
        return discovery_from_profile(
            self.context.profile, self.context.variant, device_key="SN1", interval_seconds=10
        )

    async def stop(self):
        pass


class Learner(DeviceIntegration):
    learns_devices = True
    settings_schema = Field(kind="object", fields={})

    async def setup(self, context):
        self.context = context

    async def discover(self):
        raise AssertionError

    async def run(self):
        profile = self.context.profiles[0]
        found = discovery_from_profile(
            profile, profile.variants["modbus"], device_key="SN1", interval_seconds=10
        )
        found = replace(found, read_groups=(ReadGroup(name="main", points=("ac_power",)),))
        self.context.use_profile(found, profile, "modbus")
        self.context.use_profile(found, profile, "modbus")
        await asyncio.Event().wait()


@pytest.fixture
def profile(tmp_path):
    path = tmp_path / "ex_1000.yaml"
    path.write_text(PROFILE_TEXT, encoding="utf-8")
    loaded, problems = load_profile(path, default_catalog(), allow_unverified=False)
    assert problems == []
    return loaded


class Setup:
    def __init__(self, profile, cls=Device, *, firmware="1.5", known_firmware=None, key="ex_1000"):
        self.clock = FakeClock()
        self.bus = EventBus()
        self.registry = Registry(default_catalog())
        self.sources = SourceSelector(self.clock, self.bus, hold_seconds=60)
        self.states = StateManager(self.clock, self.bus, observer=self.sources.observe)
        self.scheduler = Scheduler(self.clock)
        self.reader = FakeReader(self.clock, firmware)
        self.connection = FakeConnection(self.reader)
        self.uid = device_uid("dev", "SN1")
        if known_firmware is not None:
            self.registry.add_device(
                "dev",
                "SN1",
                name="Known",
                manufacturer="Example",
                model="EX-1000",
                firmware=known_firmware,
            )
        self.host = PluginHost(
            clock=self.clock,
            bus=self.bus,
            registry=self.registry,
            states=self.states,
            sources=self.sources,
            settings=HostSettings(default_interval=10.0),
            scheduler=self.scheduler,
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
        candidate.profiles.append(profile)
        self.candidate = candidate
        config = InstanceConfig(
            id="inst",
            plugin="dev",
            enabled=True,
            settings={},
            path=("integrations", 0),
            connection=self.connection,
            profile=profile.key if cls is not Learner else "",
            variant="modbus" if cls is not Learner else "",
        )
        self.host.prepare([candidate], [config])
        self.task = None

    async def start(self, seconds=0.0):
        self.task = asyncio.create_task(self.host.run())
        await self.clock.advance(seconds)

    async def finish(self):
        await self.host.stop(self.clock.monotonic() + 5)
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)

    def points(self):
        return [p for job in self.scheduler.jobs("inst") for p in job.group.points]

    def entity_points(self):
        return sorted(e.description.point for e in self.registry.entities(self.uid))

    @property
    def state(self):
        return self.host.facts.status()[0].state


def test_identity_read_after_discovery_filters_points(profile):
    async def scenario():
        s = Setup(profile, firmware="1.5")
        await s.start()
        assert s.state is InstanceState.RUNNING
        assert s.entity_points() == ["ac_power"]
        assert s.points() == ["ac_power"]
        assert s.registry.device(s.uid).firmware == "1.5"
        assert s.registry.device(s.uid).model == "EX-1000"
        assert all(job.group.name != "identify" for job in s.scheduler.jobs("inst"))
        report = s.host.facts.identity("inst")
        assert report.identity.read and report.identity.numbers == (1, 5)
        assert report.checks == ()
        await s.finish()

    asyncio.run(scenario())


def test_the_point_is_planned_with_a_new_enough_firmware(profile):
    async def scenario():
        s = Setup(profile, firmware="2.0")
        await s.start()
        assert s.entity_points() == ["ac_power", "battery_power"]
        assert "battery_power" in s.points()
        await s.finish()

    asyncio.run(scenario())


def test_identity_unreadable_at_start_uses_registry_then_rereads(profile):
    async def scenario():
        s = Setup(profile, firmware="2.1", known_firmware="2.1")
        s.reader.silent = True
        await s.start(5.5)  # the identification gave up after 5 s
        assert s.state is InstanceState.RUNNING
        assert "battery_power" in s.points()
        assert s.registry.device(s.uid).firmware == "2.1"
        assert s.host.facts.identity("inst").identity.read is False
        jobs = s.scheduler.jobs("inst")
        s.reader.silent = False
        await s.clock.advance(30)
        assert s.reader.identity_reads == 2
        assert s.host.facts.identity("inst").identity.read is True
        assert s.scheduler.jobs("inst") == jobs  # the plan is the same
        assert s.registry.device(s.uid).firmware == "2.1"
        await s.finish()

    asyncio.run(scenario())


@pytest.mark.parametrize(
    ("stored", "reads_model", "shown"),
    [
        ("EX-1000 Pro", True, "EX-1000 Pro"),  # the device told it in an earlier run
        ("", True, "EX-1000"),
        ("EX-1000 Pro", False, "EX-1000"),  # this profile can never correct it
        ("EX-500", True, "EX-1000"),  # the name of another profile: nobody told it
    ],
)
def test_a_silent_device_keeps_the_model_it_told(profile, stored, reads_model, shown):
    async def scenario():
        chosen = profile
        if not reads_model:
            identify = replace(profile.identify, model_point=None, model_pattern=None)
            chosen = replace(profile, identify=identify)
        s = Setup(chosen, known_firmware="2.1")
        s.registry.update_device(s.uid, model=stored)
        s.candidate.profiles.append(replace(profile, key="ex_500", model="EX-500"))
        s.reader.silent = True
        await s.start(5.5)
        assert s.registry.device(s.uid).model == shown
        assert s.host.facts.identity("inst").identity.model is None  # not told in this run
        s.reader.silent = False
        await s.clock.advance(30)
        assert s.registry.device(s.uid).model == "EX-1000"
        await s.finish()

    asyncio.run(scenario())


def test_identity_unknown_without_registry_excludes_ranged_points(profile):
    async def scenario():
        s = Setup(profile)
        s.reader.silent = True
        await s.start(5.5)
        assert s.state is InstanceState.RUNNING
        assert s.entity_points() == ["ac_power"]
        assert s.host.facts.identity("inst").firmware_unchecked == ("battery_power",)
        await s.finish()

    asyncio.run(scenario())


def test_identity_not_retried_while_offline_expected(profile):
    async def scenario():
        s = Setup(profile)
        s.reader.silent = True
        s.connection.offline = True
        await s.start(5.5)
        assert s.reader.identity_reads == 1
        await s.clock.advance(1000)
        assert s.reader.identity_reads == 1
        s.connection.offline = False
        s.reader.silent = False
        await s.clock.advance(600)
        assert s.reader.identity_reads == 2
        assert s.host.facts.identity("inst").identity.read is True
        await s.finish()

    asyncio.run(scenario())


def test_daily_reread_held_back_by_the_night_happens_soon_after_the_window(profile):
    async def scenario():
        s = Setup(profile, firmware="1.5")
        await s.start()
        assert s.reader.identity_reads == 1
        s.connection.offline = True  # the daily time falls into the night
        await s.clock.advance(86_400 + 1000)
        assert s.reader.identity_reads == 1
        s.connection.offline = False
        await s.clock.advance(61)
        assert s.reader.identity_reads == 2
        await s.clock.advance(86_400 - 100)  # and the daily cadence goes on from there
        assert s.reader.identity_reads == 2
        await s.clock.advance(200)
        assert s.reader.identity_reads == 3
        await s.finish()

    asyncio.run(scenario())


def test_attempt_after_the_night_that_fails_is_retried_after_600_seconds(profile):
    async def scenario():
        s = Setup(profile, firmware="1.5")
        await s.start()
        s.connection.offline = True
        await s.clock.advance(86_400 + 100)
        s.connection.offline = False
        s.reader.silent = True  # the first attempt after the night gets no answer
        await s.clock.advance(60)
        assert s.reader.identity_reads == 2
        s.reader.silent = False
        await s.clock.advance(300)
        assert s.reader.identity_reads == 2
        await s.clock.advance(300)
        assert s.reader.identity_reads == 3
        await s.finish()

    asyncio.run(scenario())


def test_failed_replan_is_retried_after_600_seconds(profile):
    async def scenario():
        s = Setup(profile, firmware="2.1")
        await s.start()
        s.reader.fail_points = {"ac_power"}  # the new plan cannot be made
        s.reader.firmware = "1.9"
        await s.clock.advance(86_400 + 1)
        assert s.reader.identity_reads == 2
        await s.clock.advance(598)
        assert s.reader.identity_reads == 2
        s.reader.fail_points = set()
        await s.clock.advance(3)
        assert s.reader.identity_reads == 3
        assert "battery_power" not in s.points()
        assert s.host.facts.identity("inst").identity.numbers == (1, 9)
        await s.finish()

    asyncio.run(scenario())


def test_morning_after_a_silent_start_plans_the_ranged_point(profile):
    async def scenario():
        s = Setup(profile, firmware="2.1")
        s.reader.silent = True
        s.connection.offline = True
        await s.start(5.5)  # night: the identification is not read
        assert s.entity_points() == ["ac_power"]
        assert "battery_power" not in s.points()
        await s.clock.advance(1000)
        assert s.reader.identity_reads == 1
        s.connection.offline = False
        s.reader.silent = False
        await s.clock.advance(61)
        assert s.host.facts.identity("inst").identity.numbers == (2, 1)
        assert s.entity_points() == ["ac_power", "battery_power"]
        assert "battery_power" in s.points()
        assert not any(e.orphaned for e in s.registry.entities(s.uid))
        await s.finish()

    asyncio.run(scenario())


def test_firmware_change_replans_and_orphans(profile, caplog):
    async def scenario():
        s = Setup(profile, firmware="2.1")
        await s.start()
        assert "battery_power" in s.points()
        (record,) = [
            e for e in s.registry.entities(s.uid) if e.description.point == "battery_power"
        ]
        s.states.update(
            record.uid, Decimal(5), measured_at=s.clock.utc_now(), quality=Quality.VALID
        )
        s.reader.firmware = "1.9"
        caplog.set_level(logging.INFO)
        await s.clock.advance(86_400 + 1)
        assert s.registry.entity(record.uid).orphaned
        assert s.states.get(record.uid).quality is Quality.UNAVAILABLE
        assert "battery_power" not in s.points()
        assert s.registry.device(s.uid).firmware == "1.9"
        assert s.host.facts.identity("inst").identity.numbers == (1, 9)
        await s.finish()

    asyncio.run(scenario())
    assert "instance inst: firmware changed, read plan renewed" in caplog.text
    assert all("1.9" not in r.getMessage() for r in caplog.records)  # no firmware text in the log


def test_text_change_with_same_numbers_registers_without_replanning(profile):
    async def scenario():
        s = Setup(profile, firmware="2.1")
        await s.start()
        jobs = s.scheduler.jobs("inst")
        s.reader.firmware = "v2.1"  # another text, the same numbers
        await s.clock.advance(86_400 + 1)
        assert s.scheduler.jobs("inst") == jobs
        assert s.registry.device(s.uid).firmware == "v2.1"
        await s.finish()

    asyncio.run(scenario())


def test_reschedule_failure_keeps_old_jobs(profile, caplog):
    async def scenario():
        s = Setup(profile, cls=Learner)
        # the first planning works, the second one (the repeated use_profile) fails
        s.reader.fail_plan_from = 2
        caplog.set_level(logging.WARNING)
        await s.start()
        assert s.state is InstanceState.RUNNING
        assert [job.group.name for job in s.scheduler.jobs("inst")] == ["main"]
        await s.finish()

    asyncio.run(scenario())
    assert "not replaced" in caplog.text


def test_identity_task_ends_with_instance(profile, caplog):
    async def scenario():
        s = Setup(profile)
        caplog.set_level(logging.WARNING)
        await s.start()
        names = lambda: [t.get_name() for t in asyncio.all_tasks()]
        assert any(n.startswith("identity:") for n in names())
        await s.finish()
        assert not any(n.startswith("identity:") for n in names())
        await s.clock.advance(100_000)
        assert s.reader.identity_reads == 1

    asyncio.run(scenario())
    assert [r for r in caplog.records if r.levelno >= logging.WARNING] == []


def test_instance_without_identify_unchanged():
    example = (
        Path(__file__).resolve().parents[2]
        / "examples"
        / "plugins"
        / "example_device"
        / "profiles"
        / "ex_1000.yaml"
    )
    loaded, problems = load_profile(example, default_catalog(), allow_unverified=False)
    assert problems == []

    class Reader(FakeReader):
        async def read(self, client, request):
            return {p: (1,) for p in request.points}

    async def scenario():
        s = Setup(loaded, key="ex_1000")
        s.reader = Reader(s.clock)
        s.connection._reader = s.reader
        await s.start()
        assert s.state is InstanceState.RUNNING
        (job,) = s.scheduler.jobs("inst")
        assert job.group.points == ("ac_power", "charge_limit", "power_scale")
        assert s.host.facts.identity("inst") is None
        assert not any(t.get_name().startswith("identity:") for t in asyncio.all_tasks())
        await s.finish()

    asyncio.run(scenario())


class TwoGroups(Device):
    async def discover(self):
        found = await super().discover()
        return replace(
            found,
            read_groups=(
                ReadGroup(name="main", points=("ac_power",)),
                ReadGroup(name="battery", points=("battery_power",)),
            ),
        )


def test_initial_planning_skips_a_group_that_cannot_be_planned(profile):
    async def scenario():
        s = Setup(profile, cls=TwoGroups, firmware="2.1")
        s.reader.fail_points = {"battery_power"}
        await s.start()
        assert s.state is InstanceState.RUNNING
        assert [job.group.name for job in s.scheduler.jobs("inst")] == ["main"]
        await s.finish()

    asyncio.run(scenario())


def test_partial_identity_keeps_the_stored_firmware_and_retries_in_600_seconds(profile):
    async def scenario():
        s = Setup(profile, firmware="2.1", known_firmware="2.1")
        s.reader.answer_firmware = False  # the model answers, the firmware does not
        await s.start()
        assert s.host.facts.identity("inst").identity.model == "EX-1000"
        assert s.registry.device(s.uid).firmware == "2.1"
        assert "battery_power" in s.points()
        assert s.reader.identity_reads == 1
        await s.clock.advance(599)
        assert s.reader.identity_reads == 1
        s.reader.answer_firmware = True
        await s.clock.advance(2)
        assert s.reader.identity_reads == 2
        assert s.registry.device(s.uid).firmware == "2.1"
        await s.finish()

    asyncio.run(scenario())


def test_failed_replan_after_a_firmware_change_changes_nothing(profile, caplog):
    async def scenario():
        s = Setup(profile, firmware="2.1")
        await s.start()
        jobs = s.scheduler.jobs("inst")
        s.reader.fail_points = {"ac_power"}  # the new plan cannot be made
        s.reader.firmware = "1.9"
        caplog.set_level(logging.INFO)
        await s.clock.advance(86_400 + 1)
        assert s.scheduler.jobs("inst") == jobs
        assert "battery_power" in s.entity_points()
        assert not any(e.orphaned for e in s.registry.entities(s.uid))
        assert s.registry.device(s.uid).firmware == "2.1"
        assert s.host.facts.identity("inst").identity.numbers == (2, 1)
        await s.finish()

    asyncio.run(scenario())
    assert "read plan not renewed" in caplog.text
    assert "read plan renewed" not in caplog.text.replace("not renewed", "")
    assert all("1.9" not in r.getMessage() for r in caplog.records)


def test_job_asks_the_connection_whether_offline_is_expected(profile):
    async def scenario():
        s = Setup(profile)
        await s.start()
        (job, *_) = s.scheduler.jobs("inst")
        assert job.offline_expected() is False
        s.connection.offline = True
        assert job.offline_expected() is True
        await s.finish()

    asyncio.run(scenario())
