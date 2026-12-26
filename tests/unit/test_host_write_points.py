"""The host remembers the write points of the profile a device is read by (phase 8b1)."""

import asyncio
import logging
from dataclasses import replace
from decimal import Decimal

from test_host_scheduling import PROFILE, FakeScheduler, build
from test_host_use_profile import Learner, discovery

from confluxius.core.registry import device_uid
from confluxius.plugin_api import (
    OutputAction,
    OutputKind,
    WritePoint,
    WriteResult,
)
from confluxius.plugin_api.profile import Verification

UID = device_uid("dev", "SN1")
LIMIT = WritePoint(point="charge_limit", minimum=Decimal(0), maximum=Decimal(5000))


class Writing(Learner):
    async def write(self, point, value):
        return WriteResult(value)


class UnverifiedWithListedWrites(Writing):
    """Like the Shelly: the profile is built from the device and unverified, yet the
    discovery lists write points."""

    async def run(self):
        profile = replace(PROFILE, verification=Verification.UNVERIFIED)
        found = replace(discovery(self.context), write_points=(LIMIT,))
        self.context.use_profile(found, profile, "modbus")
        await asyncio.Event().wait()


class ReplacingProfile(Writing):
    """The profile is chosen twice; the second one has no write point."""

    async def run(self):
        self.context.use_profile(discovery(self.context), PROFILE, "modbus")
        await asyncio.sleep(0)
        no_writes = replace(PROFILE, points={k: _read_only(p) for k, p in PROFILE.points.items()})
        self.context.use_profile(discovery(self.context), no_writes, "modbus")
        await asyncio.Event().wait()


def _read_only(point):
    return replace(point, write=None)


def session(cls, *probes):
    """Run the host with plugin class `cls` and call each probe (host) while it runs."""
    scheduler = FakeScheduler()
    host, clock = build(cls, scheduler)

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        await asyncio.sleep(0.01)
        seen = [probe(host) for probe in probes]
        await host.stop(clock.monotonic() + 5)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        return seen, host

    return asyncio.run(scenario())


def test_a_verified_profile_exposes_its_write_points():
    (points,), _ = session(Writing, lambda host: dict(host.facts.write_points(UID)))

    assert list(points) == ["charge_limit"]
    assert points["charge_limit"].maximum == Decimal(5000)


def test_an_unverified_profile_exposes_none_even_if_the_discovery_lists_write_points():
    (points, writer), _ = session(
        UnverifiedWithListedWrites,
        lambda host: dict(host.facts.write_points(UID)),
        lambda host: host.facts.writer(UID),
    )

    assert points == {}
    assert writer is not None  # the plugin could write; the profile is what keeps it shut


def test_write_points_are_replaced_by_a_new_plan_and_dropped_when_the_instance_ends():
    (points,), host = session(ReplacingProfile, lambda host: dict(host.facts.write_points(UID)))

    assert points == {}  # the second profile has none
    (verified,), host = session(Writing, lambda host: dict(host.facts.write_points(UID)))
    assert list(verified) == ["charge_limit"]
    assert dict(host.facts.write_points(UID)) == {}  # the instance has ended


def test_writer_returns_the_plugin_only_while_it_runs_and_only_if_it_writes():
    (writer,), host = session(Writing, lambda host: host.facts.writer(UID))
    assert isinstance(writer, Writing)
    assert host.facts.writer(UID) is None  # stopped

    (plain,), _ = session(Learner, lambda host: host.facts.writer(UID))
    assert plain is None  # runs, but does not override write


def test_an_unknown_device_has_no_write_points_and_no_writer():
    (points, writer), _ = session(
        Writing,
        lambda host: dict(host.facts.write_points("dev:other")),
        lambda host: host.facts.writer("dev:other"),
    )

    assert points == {} and writer is None


class ClaimingOutputs(Writing):
    """The discovery says more about the output than the profile in use does."""

    async def run(self):
        claim = replace(
            PROFILE.write_points()["charge_limit"],
            output="shared",
            kind=OutputKind.ROLLER,
            action=OutputAction.STOP,
        )
        found = replace(discovery(self.context), write_points=(claim,))
        self.context.use_profile(found, PROFILE, "modbus")
        await asyncio.Event().wait()


def test_output_information_comes_from_the_profile_not_the_discovery():
    (points,), _ = session(ClaimingOutputs, lambda host: dict(host.facts.write_points(UID)))

    found = points["charge_limit"]
    assert found.action is None
    assert (found.output, found.kind) == ("charge_limit", OutputKind.VALUE)


def _stop_on_a_number(point):
    if point.write is None:
        return point
    return replace(point, write=replace(point.write, action=OutputAction.STOP))


class WrongStop(Writing):
    """The profile is used twice; both times it puts a stop on a number."""

    async def run(self):
        points = {name: _stop_on_a_number(p) for name, p in PROFILE.points.items()}
        profile = replace(PROFILE, points=points)
        for _ in range(2):
            self.context.use_profile(discovery(self.context), profile, "modbus")
            await asyncio.sleep(0)
        await asyncio.Event().wait()


def test_a_finding_about_outputs_is_warned_once_with_codes_and_ids_only(caplog):
    (points,), _ = session(WrongStop, lambda host: dict(host.facts.write_points(UID)))

    assert points["charge_limit"].action is None
    warned = [r for r in caplog.records if "stop_not_button" in r.getMessage()]
    assert [(r.levelno, r.getMessage()) for r in warned] == [
        (logging.WARNING, "plugin instance inst: outputs: stop_not_button")
    ]
