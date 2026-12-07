"""Resources added and removed while the manager runs (the device wizard)."""

import asyncio

import pytest
from test_resources import LIMITS, manager_with, spec

from confluxius.core.bus import EventBus
from confluxius.core.clock import FakeClock
from confluxius.core.resources import ResourceError, ResourceKind, ResourceManager, ResourceSpec
from confluxius.transports.memory import MemoryTransport


def stream_spec(resource_id="meter"):
    return ResourceSpec(id=resource_id, kind=ResourceKind.SERIAL_STREAM, adapter="", limits=LIMITS)


def info(manager, resource_id):
    return next(i for i in manager.info() if i.id == resource_id)


def test_add_registers_opens_and_reports_open():
    async def scenario():
        clock = FakeClock()
        manager, *_ = manager_with(clock)
        ours, _ = MemoryTransport.pair(clock, keys=frozenset({"serial:/dev/b"}))
        status = await manager.add(spec("bus2"), ours)
        assert status.value == "open"
        assert info(manager, "bus2").status == "open"
        assert ours.opened == 1

    asyncio.run(scenario())


def test_add_starts_the_read_loop_of_a_stream_resource_without_restart():
    async def scenario():
        clock = FakeClock()
        manager, *_ = manager_with(clock)
        runner = asyncio.create_task(manager.run())
        await clock.advance(0)
        ours, peer = MemoryTransport.pair(clock, keys=frozenset({"serial:/dev/m"}))
        await manager.add(stream_spec(), ours)
        attachment = manager.stream("meter")  # chunks are counted for an attached receiver
        await clock.advance(0)
        await peer.write(b"telegram")
        await clock.advance(1.0)
        assert info(manager, "meter").messages >= 1
        del attachment
        runner.cancel()
        await asyncio.gather(runner, return_exceptions=True)

    asyncio.run(scenario())


def test_add_duplicate_id_is_refused():
    async def scenario():
        clock = FakeClock()
        manager, *_ = manager_with(clock)
        other, _ = MemoryTransport.pair(clock, keys=frozenset({"serial:/dev/z"}))
        with pytest.raises(ResourceError) as raised:
            await manager.add(spec("bus1"), other)
        assert raised.value.code == "duplicate_resource"
        assert [i.id for i in manager.info()] == ["bus1"]
        assert other.opened == 0  # a refused resource never touches its port

    asyncio.run(scenario())


def test_add_shared_port_is_refused():
    async def scenario():
        clock = FakeClock()
        manager, *_ = manager_with(clock, keys=frozenset({"serial:/dev/a"}))
        other, _ = MemoryTransport.pair(clock, keys=frozenset({"serial:/dev/a"}))
        with pytest.raises(ResourceError) as raised:
            await manager.add(spec("bus2"), other)
        assert raised.value.code == "duplicate_resource"
        assert other.opened == 0

    asyncio.run(scenario())


def test_add_failing_open_reports_failed_and_run_retries():
    async def scenario():
        clock = FakeClock()
        manager, *_ = manager_with(clock)
        runner = asyncio.create_task(manager.run())
        ours, _ = MemoryTransport.pair(clock, keys=frozenset({"serial:/dev/b"}))
        ours.break_link()
        status = await manager.add(spec("bus2"), ours)
        assert status.value == "failed"
        ours.repair()
        await clock.advance(60.0)
        assert info(manager, "bus2").status == "open"
        runner.cancel()
        await asyncio.gather(runner, return_exceptions=True)

    asyncio.run(scenario())


def test_remove_closes_and_forgets():
    async def scenario():
        clock = FakeClock()
        manager, *_ = manager_with(clock)
        ours, _ = MemoryTransport.pair(clock, keys=frozenset({"serial:/dev/b"}))
        await manager.add(spec("bus2"), ours)
        await manager.remove("bus2", 1.0)
        assert [i.id for i in manager.info()] == ["bus1"]
        # the port is free again for a new resource
        again, _ = MemoryTransport.pair(clock, keys=frozenset({"serial:/dev/b"}))
        assert (await manager.add(spec("bus3"), again)).value == "open"

    asyncio.run(scenario())


def test_remove_unknown_is_a_noop():
    async def scenario():
        clock = FakeClock()
        manager, *_ = manager_with(clock)
        await manager.remove("nope", 1.0)
        assert [i.id for i in manager.info()] == ["bus1"]

    asyncio.run(scenario())


def test_other_resources_keep_running_during_add_and_remove():
    async def scenario():
        clock = FakeClock()
        manager = ResourceManager(clock, EventBus())
        first, first_peer = MemoryTransport.pair(clock, keys=frozenset({"serial:/dev/m1"}))
        manager.register(stream_spec("m1"), first)
        await manager.open_all()
        attachment = manager.stream("m1")
        runner = asyncio.create_task(manager.run())
        await clock.advance(0)
        seen = []
        for round_ in range(3):
            await first_peer.write(b"x")
            await clock.advance(1.0)
            seen.append(info(manager, "m1").messages)
            if round_ == 0:
                second, _ = MemoryTransport.pair(clock, keys=frozenset({"serial:/dev/m2"}))
                await manager.add(stream_spec("m2"), second)
            if round_ == 1:
                await manager.remove("m2", 1.0)
        assert seen == sorted(seen) and seen[-1] > seen[0]
        assert info(manager, "m1").status == "open"
        del attachment
        runner.cancel()
        await asyncio.gather(runner, return_exceptions=True)

    asyncio.run(scenario())
