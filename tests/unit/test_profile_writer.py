"""ProfileWriter: one CONTROL transaction, fresh read first, exact encoding, read back."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from decimal import Decimal
from types import MappingProxyType

import pytest
from test_host_scheduling import PROFILE

from confluxius.plugin_api import CommunicationError, Priority, WriteRefused, WriteResult
from confluxius.plugin_api.profile import ProfileWrite
from confluxius.plugin_api.reading import ReadRequest, ReadSplit
from confluxius.plugins.profile_writer import ProfileWriter

VARIANT = PROFILE.variants["modbus"]
ADDRESS = {"table": "holding", "address": 40100}


class Bus:
    """The register at the point's address; every call is noted in `log`."""

    def __init__(self, held=0, blocked=False):
        self.held = held
        self.blocked = blocked
        self.log = []
        self.entered = []

    @asynccontextmanager
    async def transaction(
        self, priority=Priority.SCHEDULED, *, contiguous=False, respect_health=False
    ):
        if self.blocked:
            raise CommunicationError("device_blocked")
        self.entered.append((priority, respect_health))
        self.log.append("enter")
        try:
            yield self
        finally:
            self.log.append("leave")

    # reader
    def plan(self, addresses, options):
        return [ReadRequest(key="r", points=tuple(a.point for a in addresses), data={})]

    async def read(self, client, request):
        self.log.append(("read", request.points))
        return {name: (self.held,) for name in request.points}

    # writer
    async def write(self, client, address, data):
        self.log.append(("write", dict(address), data))
        self.held = data[0]


def writer_for(bus, profile=PROFILE):
    return ProfileWriter(profile=profile, variant=VARIANT, connection=bus, reader=bus, writer=bus)


def run(coro):
    return asyncio.run(coro)


def test_writes_encoded_words_in_one_control_transaction():
    bus = Bus(held=0)
    result = run(writer_for(bus).write("charge_limit", Decimal(1000)))
    assert result == WriteResult(Decimal(1000))
    assert bus.entered == [(Priority.CONTROL, True)]
    assert bus.log == [
        "enter",
        ("read", ("charge_limit",)),
        ("write", ADDRESS, (1000,)),
        ("read", ("charge_limit",)),
        "leave",
    ]


def test_same_value_is_not_written():
    bus = Bus(held=1000)
    result = run(writer_for(bus).write("charge_limit", Decimal(1000)))
    assert result == WriteResult(Decimal(1000), unchanged=True)
    assert not any(isinstance(e, tuple) and e[0] == "write" for e in bus.log)


def test_a_value_within_tolerance_is_not_written():
    bus = Bus(held=1040)  # tolerance is 50
    result = run(writer_for(bus).write("charge_limit", Decimal(1000)))
    assert result == WriteResult(Decimal(1040), unchanged=True)


def test_fresh_read_decides_not_cached_state():
    bus = Bus(held=3000)
    result = run(writer_for(bus).write("charge_limit", Decimal(1000)))
    assert result.unchanged is False
    assert ("write", ADDRESS, (1000,)) in bus.log


def _write_only(profile):
    point = profile.points["charge_limit"]
    spec = ProfileWrite(address={"address": 41000})
    points = {**profile.points, "charge_limit": replace(point, write_spec=spec)}
    return replace(profile, points=MappingProxyType(points))


def test_write_only_point_returns_no_readback():
    bus = Bus()
    result = run(writer_for(bus, _write_only(PROFILE)).write("charge_limit", Decimal(1000)))
    assert result == WriteResult(None)
    assert bus.log == ["enter", ("write", {"address": 41000}, (1000,)), "leave"]


def test_a_named_readback_point_is_read():
    profile = _write_only(PROFILE)
    point = profile.points["charge_limit"]
    spec = ProfileWrite(address={"address": 41000}, readback="charge_limit")
    profile = replace(
        profile,
        points=MappingProxyType(
            {**profile.points, "charge_limit": replace(point, write_spec=spec)}
        ),
    )
    bus = Bus(held=0)
    assert run(writer_for(bus, profile).write("charge_limit", Decimal(500))).readback == 500


def test_not_representable_is_refused_before_sending():
    bus = Bus()
    with pytest.raises(WriteRefused) as refused:
        run(writer_for(bus).write("charge_limit", Decimal("1000.5")))
    assert refused.value.code == "value_not_representable"
    assert bus.log == [] and bus.entered == []


def test_blocked_device_is_refused():
    with pytest.raises(WriteRefused) as refused:
        run(writer_for(Bus(blocked=True)).write("charge_limit", Decimal(1000)))
    assert refused.value.code == "device_unhealthy"


def test_other_communication_errors_pass_through():
    class Failing(Bus):
        async def write(self, client, address, data):
            raise CommunicationError("response_timeout")

    with pytest.raises(CommunicationError):
        run(writer_for(Failing()).write("charge_limit", Decimal(1000)))


def test_a_split_read_is_read_by_its_parts():
    class Splitting(Bus):
        async def read(self, client, request):
            if request.key == "r":
                raise ReadSplit([ReadRequest(key="p", points=request.points, data={})])
            return await super().read(client, request)

    bus = Splitting(held=0)
    assert run(writer_for(bus).write("charge_limit", Decimal(1000))).readback == 1000


def test_a_failing_readback_after_a_write_propagates_unchanged():
    class ReadbackFails(Bus):
        async def read(self, client, request):
            if any(isinstance(e, tuple) and e[0] == "write" for e in self.log):
                raise CommunicationError("response_timeout")
            return await super().read(client, request)

    bus = ReadbackFails(held=0)
    with pytest.raises(CommunicationError) as failed:
        run(writer_for(bus).write("charge_limit", Decimal(1000)))
    assert failed.value.code == "response_timeout"


def test_a_refusal_of_the_point_writer_passes_through_unchanged():
    class Refusing(Bus):
        async def write(self, client, address, data):
            raise WriteRefused("device_rejected_value")

    with pytest.raises(WriteRefused) as refused:
        run(writer_for(Refusing()).write("charge_limit", Decimal(1000)))
    assert refused.value.code == "device_rejected_value"


def test_a_value_error_of_the_point_writer_is_a_target_mismatch():
    class Mismatch(Bus):
        async def write(self, client, address, data):
            raise ValueError("table")

    with pytest.raises(WriteRefused) as refused:
        run(writer_for(Mismatch()).write("charge_limit", Decimal(1000)))
    assert refused.value.code == "write_target_mismatch"


def test_a_cancelled_write_leaves_the_transaction():
    class Hanging(Bus):
        async def write(self, client, address, data):
            self.log.append("writing")
            await asyncio.Event().wait()

    async def scenario():
        bus = Hanging()
        task = asyncio.create_task(writer_for(bus).write("charge_limit", Decimal(1000)))
        while "writing" not in bus.log:
            await asyncio.sleep(0)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return bus

    bus = run(scenario())
    assert bus.log[-1] == "leave"


def test_an_unverified_profile_is_refused_before_anything_else():
    from confluxius.plugin_api.profile import Verification

    bus = Bus()
    unverified = replace(PROFILE, verification=Verification.UNVERIFIED)
    with pytest.raises(WriteRefused) as refused:
        run(writer_for(bus, unverified).write("charge_limit", Decimal(5)))
    assert refused.value.code == "point_not_writable"
    assert bus.log == [] and bus.entered == []


def test_a_point_that_is_not_a_write_point_is_refused_even_if_unknown():
    bus = Bus()
    for name in ("no_such_point", "voltage"):
        with pytest.raises(WriteRefused) as refused:
            run(writer_for(bus).write(name, Decimal(5)))
        assert refused.value.code == "point_not_writable"
    assert bus.log == []
