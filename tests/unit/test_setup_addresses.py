"""The check of a typed address, as every test of the device wizard uses it."""

import asyncio

import pytest

from confluxius.core.netguard import check_target
from confluxius.core.tool_errors import ToolError
from confluxius.setup_addresses import AddressCheck


def recording(seen):
    async def netcheck(host, port, **options):
        seen.append((host, port, options))
        return "192.168.1.9"

    return netcheck


def test_a_check_knows_the_ports_and_addresses_of_this_machine():
    seen = []
    check = AddressCheck(recording(seen), lambda: [8080])
    assert asyncio.run(check.one("meter.lan", 502)) == "192.168.1.9"

    def local():
        return ["192.168.1.2"]

    check.local_addresses = local
    asyncio.run(check.one("meter.lan", 502))

    assert seen == [
        ("meter.lan", 502, {"own_ports": {8080}}),
        ("meter.lan", 502, {"own_ports": {8080}, "local_addresses": local}),
    ]


def test_only_a_broker_may_run_on_this_machine():
    check = AddressCheck(check_target, lambda: ())

    assert asyncio.run(check.every("127.0.0.1", 1883)) == ["127.0.0.1"]
    with pytest.raises(ToolError) as refused:
        asyncio.run(check.one("127.0.0.1", 1883))
    assert refused.value.code == "address_not_allowed"


def test_a_check_put_in_is_used_for_a_broker_too():
    seen = []
    check = AddressCheck(recording(seen), lambda: ())

    assert asyncio.run(check.every("broker.lan", 1883)) == ["192.168.1.9"]
    assert seen == [("broker.lan", 1883, {"own_ports": set(), "allow_loopback": True})]
