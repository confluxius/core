"""A refused block is split by the reader and read by the scheduler within transaction limits.

The real session with its default limits (8 telegrams per transaction), a Modbus unit with a
hole in the middle of a block of more than 8 points (final review, C1)."""

import asyncio
import dataclasses
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.readplan import plan_groups
from confluxius.core.resources import ResourceKind, ResourceManager, ResourceSpec
from confluxius.core.scheduler import ReadJob, run_once
from confluxius.core.session import DeviceTiming, SessionLimits
from confluxius.integrations.modbus.plugin import ModbusAdapter
from confluxius.plugin_api import Priority, ReadGroup, ReadRequest, ReadSplit
from confluxius.plugins.connections import ManagedConnection
from confluxius.plugins.profiles import load_profile
from confluxius.simulator.rtu import RtuSimulator
from confluxius.simulator.slave import ModbusSlave
from confluxius.transports.memory import MemoryTransport

EXAMPLE = (
    Path(__file__).resolve().parents[2]
    / "examples"
    / "plugins"
    / "example_device"
    / "profiles"
    / "ex_1000.yaml"
)
HOLE = 105
NAMES = [f"p{i}" for i in range(10)] + ["b0", "b1"]
LIMITS = SessionLimits(
    response_timeout=30.0, frame_gap=0.0, max_requests=8, contiguous_max_requests=64
)


def many_points_profile():
    """p0..p9 are u16 registers 100..109, b0 and b1 are bits of register 110."""
    loaded, problems = load_profile(EXAMPLE, default_catalog(), allow_unverified=False)
    assert problems == []
    template = loaded.points["ac_power"]
    points, addresses = {}, {}
    for number in range(10):
        points[f"p{number}"] = dataclasses.replace(
            template, name=f"p{number}", stages={"decode": {"type": "u16"}}
        )
        addresses[f"p{number}"] = {"address": 100 + number}
    for number in range(2):
        points[f"b{number}"] = dataclasses.replace(
            template, name=f"b{number}", stages={"decode": {"type": "bool", "bit": number}}
        )
        addresses[f"b{number}"] = {"address": 110}
    variant = dataclasses.replace(
        loaded.variants["modbus"], points=addresses, no_read_together=(), unsupported=frozenset()
    )
    profile = dataclasses.replace(loaded, points=points, variants={"modbus": variant})
    return profile, variant


def holding():
    registers = {100 + number: 10 + number for number in range(10) if 100 + number != HOLE}
    registers[110] = 0b10
    return registers


def run(*, contiguous, limits=LIMITS):
    profile, variant = many_points_profile()

    async def scenario():
        clock = FakeClock()
        manager = ResourceManager(clock, EventBus())
        ours, theirs = MemoryTransport.pair(clock)
        spec = ResourceSpec(id="bus", kind=ResourceKind.SERIAL, adapter="modbus_rtu", limits=limits)
        manager.register(spec, ours)
        await manager.open_all()
        server = asyncio.create_task(
            RtuSimulator(clock, [ModbusSlave(1, holding=holding())]).serve(theirs)
        )
        adapter = ModbusAdapter()
        connection = ManagedConnection(manager, "bus", "1", "modbus_rtu", adapter, DeviceTiming())
        (group,) = plan_groups(
            profile,
            variant,
            [
                ReadGroup(
                    name="main", points=tuple(NAMES), interval_seconds=10, contiguous=contiguous
                )
            ],
            default_interval=30,
        )
        published = {}

        def publish(key, point, value, at, quality):
            published[point] = (value, quality)
            return True

        job = ReadJob(
            instance="dev",
            device_key="SN1",
            device_uid="example_device:SN1",
            group=group,
            profile=profile,
            variant=variant,
            connection=connection,
            reader=connection.reader(),
            publish=publish,
            postprocess=None,
        )
        try:
            task = asyncio.create_task(run_once(job, priority=Priority.SCHEDULED, clock=clock))
            while not task.done():
                await clock.advance(1)
            return await task, published, manager
        finally:
            server.cancel()
            await asyncio.gather(server, return_exceptions=True)
            await manager.close(clock.monotonic() + 1.0)

    return asyncio.run(scenario())


@pytest.mark.parametrize("contiguous", [False, True])
def test_refused_block_of_twelve_points_delivers_all_present_points(contiguous):
    last, published, _ = run(contiguous=contiguous)
    assert last.error is None
    assert "p5" not in published  # the hole is the only point that is missing
    assert {name for name in NAMES if name not in published} == {"p5"}
    assert str(published["p0"][0]) == "10" and str(published["p9"][0]) == "19"
    assert published["b0"][0] is False and published["b1"][0] is True  # two bits, one register


def test_contiguous_budget_runs_out_keeps_the_points_read_so_far():
    tight = SessionLimits(
        response_timeout=30.0, frame_gap=0.0, max_requests=8, contiguous_max_requests=6
    )
    last, published, _ = run(contiguous=True, limits=tight)
    assert last.error == "transaction_limit"
    # block (1 telegram) + five singles fit; the rest is missing, never the whole group
    assert set(published) == {"p0", "p1", "p2", "p3", "p4"}


def test_split_of_a_split_fails_the_run_as_reader_failed():
    class Splitting:
        addressing = "register"

        def plan(self, addresses, options):
            return [ReadRequest("a", ("p0",), {})]

        async def read(self, client, request):
            raise ReadSplit([ReadRequest("again", ("p0",), {})])

    profile, variant = many_points_profile()

    async def scenario():
        clock = FakeClock()
        (group,) = plan_groups(
            profile,
            variant,
            [ReadGroup(name="main", points=("p0",), interval_seconds=10)],
            default_interval=30,
        )

        class Connection:
            @asynccontextmanager
            async def transaction(self, priority=Priority.SCHEDULED, *, contiguous=False):
                yield "client"

        job = ReadJob(
            instance="dev",
            device_key="SN1",
            device_uid="example_device:SN1",
            group=group,
            profile=profile,
            variant=variant,
            connection=Connection(),
            reader=Splitting(),
            publish=lambda *args: True,
            postprocess=None,
        )
        return await run_once(job, clock=clock)

    last = asyncio.run(scenario())
    assert last.error == "reader_failed" and last.error_type == "ReadSplit"
