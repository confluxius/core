"""The resource kind `multicast` in the configuration and the transport factory."""

import pytest

from confluxius.config.validation import CORE_SCHEMA, RESOURCE_SCHEMA, resource_checks
from confluxius.core.clock import FakeClock
from confluxius.core.endpoints import multicast_key
from confluxius.core.resources import ResourceKind
from confluxius.plugin_api.schema import validate
from confluxius.transports import create_transports, peer_of, resource_spec
from confluxius.transports.multicast import MulticastTransport
from confluxius.transports.resolver import Resolver

FULL = {"id": "multicast_9522", "kind": "multicast", "group": "239.12.255.254", "port": 9522}


def issues_of(*entries):
    config, issues = validate(CORE_SCHEMA, {"resources": list(entries)})
    found = [(i.path, i.code) for i in issues]
    if issues:
        return found
    return [(i.path, i.code) for i in resource_checks(config)]


def test_a_full_multicast_entry_is_valid():
    assert issues_of(FULL) == []
    assert issues_of({**FULL, "interface": "192.168.1.20"}) == []


@pytest.mark.parametrize(
    ("change", "expected"),
    [
        ({"group": ""}, ("group", "required_for_kind")),
        ({"group": None}, None),
        ({"port": None}, ("port", "required_for_kind")),
        ({"group": "192.168.1.5"}, ("group", "not_multicast_group")),
        ({"group": "239.1.2"}, ("group", "not_multicast_group")),
        ({"group": "ff02::1"}, ("group", "not_multicast_group")),
        ({"host": "gw"}, ("host", "not_applicable")),
        ({"device": "/dev/ttyS0"}, ("device", "not_applicable")),
        ({"interface": "eth0"}, ("interface", "not_ipv4_address")),
        ({"interface": "239.1.1.1"}, ("interface", "not_ipv4_address")),
        ({"connections": 2}, ("connections", "connections_not_allowed")),
    ],
)
def test_a_wrong_multicast_entry_is_refused(change, expected):
    found = issues_of({**FULL, **change})
    if expected is None:
        assert found  # a null group is refused one way or the other
        return
    assert (("resources", 0, expected[0]), expected[1]) in found


def test_group_and_interface_belong_to_multicast_only():
    found = issues_of({"id": "r", "kind": "http", "host": "dev", "adapter": "http", "group": "x"})
    assert (("resources", 0, "group"), "not_applicable") in found


def test_two_resources_on_one_group_and_port_collide():
    found = issues_of(FULL, {**FULL, "id": "second"})
    assert (("resources", 1, "group"), "duplicate_endpoint") in found
    assert issues_of(FULL, {**FULL, "id": "second", "port": 9523}) == []


def build(**fields):
    entry, issues = validate(RESOURCE_SCHEMA, {**FULL, **fields})
    assert issues == []
    resolver = Resolver()
    try:
        return entry, create_transports(entry, FakeClock(), resolver)
    finally:
        resolver.close()


def test_the_factory_builds_one_multicast_transport():
    entry, transports = build(interface="192.168.1.20")
    assert len(transports) == 1 and isinstance(transports[0], MulticastTransport)
    assert transports[0].keys == {multicast_key("239.12.255.254", 9522, "192.168.1.20")}
    assert peer_of(entry) == ""
    assert resource_spec(entry).kind is ResourceKind.MULTICAST
