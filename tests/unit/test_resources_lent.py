"""A resource lent from a running platform to the throwaway platform of a setup test: its session
is the running one, its health is its own, and the borrower never opens or closes it."""

import asyncio

import pytest
from test_resources import LIMITS, manager_with, spec

from confluxius.core.bus import EventBus
from confluxius.core.clock import FakeClock
from confluxius.core.resources import ResourceError, ResourceKind, ResourceManager, ResourceSpec
from confluxius.plugin_api import CommunicationError, Priority
from confluxius.transports.memory import MemoryTransport


def test_only_an_open_transactional_resource_is_lendable():
    async def scenario():
        clock = FakeClock()
        manager, *_ = manager_with(clock)
        assert manager.lendable("bus1") is None  # not open yet
        await manager.open_all()
        assert manager.lendable("bus1") is manager.session("bus1")
        assert manager.lendable("nope") is None
        stream, _ = MemoryTransport.pair(clock, keys=frozenset({"serial:/dev/s"}))
        manager.register(spec("meter", ResourceKind.SERIAL_STREAM), stream)
        await manager.open_all()
        assert manager.lendable("meter") is None

    asyncio.run(scenario())


def test_the_borrower_uses_the_session_and_never_closes_it():
    async def scenario():
        clock = FakeClock()
        owner, _ours, peer, _ = manager_with(clock)
        await owner.open_all()
        borrower = ResourceManager(clock, EventBus())
        borrower.lend(spec("probe"), owner.session("bus1"))
        assert borrower.spec("probe").id == "probe"
        assert borrower.info() == []  # nothing of its own to open, watch or report
        await borrower.open_all()
        async with borrower.session("probe").transaction("7", Priority.MANUAL) as link:
            await link.send(b"\x07\x03")
        assert await peer.read(2, 1.0) == b"\x07\x03"
        await borrower.close(clock.monotonic() + 5)
        assert owner.lendable("bus1") is not None  # still open, still the owner's
        async with owner.session("bus1").transaction("1", Priority.SCHEDULED):
            pass

    asyncio.run(scenario())


def test_failures_of_the_borrower_count_toward_no_health():
    async def scenario():
        clock = FakeClock()
        owner, *_ = manager_with(clock)
        await owner.open_all()
        borrower = ResourceManager(clock, EventBus())
        borrower.lend(spec("probe"), owner.session("bus1"))
        for _ in range(10):
            with pytest.raises(CommunicationError):
                async with borrower.session("probe").transaction("7", Priority.MANUAL):
                    raise CommunicationError("response_timeout")
        assert owner.health("bus1").blocked_for("7") == 0
        assert borrower.health("probe").blocked_for("7") == 0

    asyncio.run(scenario())


def test_a_lent_id_is_taken():
    clock = FakeClock()
    borrower = ResourceManager(clock, EventBus())
    owner, *_ = manager_with(clock)
    borrower.lend(spec("probe"), owner.session("bus1"))
    with pytest.raises(ResourceError):
        borrower.lend(spec("probe"), owner.session("bus1"))
    other = ResourceSpec(id="probe", kind=ResourceKind.SERIAL, adapter="modbus_rtu", limits=LIMITS)
    ours, _ = MemoryTransport.pair(clock, keys=frozenset({"serial:/dev/z"}))
    with pytest.raises(ResourceError):
        borrower.register(other, ours)


def test_two_modbus_adapters_never_draw_the_same_transaction_number():
    # the throwaway platform of a setup test has a Modbus adapter of its own, but it sends over
    # the running device's connection: the numbers of both must not repeat each other
    from confluxius.integrations.modbus.plugin import ModbusAdapter

    first, second = ModbusAdapter(), ModbusAdapter()
    drawn = [next(first._ids), next(second._ids), next(first._ids), next(second._ids)]
    assert len(set(drawn)) == 4
