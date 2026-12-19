"""The address check for a device the user types (phase 10d): only the home network."""

import asyncio

import pytest

from confluxius.core.netguard import check_target, check_targets
from confluxius.core.tool_errors import ToolError


def resolver_of(answers):
    async def resolve(host, port):
        return list(answers.get(host, []))

    return resolve


def check(host, port=80, **options):
    return asyncio.run(check_target(host, port, **options))


@pytest.mark.parametrize(
    "host",
    [
        "192.168.1.5",
        "10.0.0.9",
        "172.16.0.1",
        "172.31.255.255",
        "169.254.1.1",
        "fe80::1",
        "fd00::1",
        "::ffff:192.168.1.5",
    ],
)
def test_private_literals_are_allowed(host):
    assert check(host)  # the checked address comes back


def test_a_name_that_resolves_only_to_a_private_address_gives_that_address_back():
    resolver = resolver_of({"shelly.fritz.box": ["192.168.178.30"]})
    assert check("shelly.fritz.box", resolver=resolver) == "192.168.178.30"


@pytest.mark.parametrize(
    "host",
    [
        "127.0.0.1",
        "127.1.2.3",
        "::1",
        "0.0.0.0",
        "::",
        "224.0.0.1",
        "8.8.8.8",
        "172.32.0.1",
        "172.15.255.255",
        "100.64.0.1",
        "192.0.2.1",
        "::ffff:127.0.0.1",
        "::ffff:8.8.8.8",
        "2001:db8::1",
        "255.255.255.255",
    ],
)
def test_other_literals_are_refused(host):
    with pytest.raises(ToolError) as refused:
        check(host)
    assert refused.value.code == "address_not_allowed"


@pytest.mark.parametrize(
    "answers",
    [
        ["192.168.1.5", "127.0.0.1"],
        ["192.168.1.5", "8.8.8.8"],
        ["127.0.0.1"],
        ["8.8.8.8"],
        ["::ffff:127.0.0.1"],
    ],
)
def test_every_answer_of_a_name_must_be_allowed(answers):
    with pytest.raises(ToolError) as refused:
        check("device.example", resolver=resolver_of({"device.example": answers}))
    assert refused.value.code == "address_not_allowed"


@pytest.mark.parametrize("host", ["localhost", "LOCALHOST", "shelly.localhost", "localhost."])
def test_localhost_is_refused_whatever_the_resolver_says(host):
    resolver = resolver_of({host: ["192.168.1.5"]})
    with pytest.raises(ToolError) as refused:
        check(host, resolver=resolver)
    assert refused.value.code == "address_not_allowed"


@pytest.mark.parametrize(
    ("host", "port"),
    [
        ("", 80),
        ("fe80::1%eth0", 80),
        ("a b", 80),
        ("192.168.1.5", 0),
        ("192.168.1.5", 70000),
        ("x" * 300, 80),
    ],
)
def test_unusable_input_is_unsupported(host, port):
    with pytest.raises(ToolError) as refused:
        check(host, port)
    assert refused.value.code == "unsupported_host"


def test_a_name_that_does_not_resolve_is_unreachable():
    with pytest.raises(ToolError) as refused:
        check("nobody.example", resolver=resolver_of({}))
    assert refused.value.code == "unreachable"


def test_the_own_port_on_an_address_of_this_machine_is_refused():
    options = {"own_ports": {8470}, "local_addresses": lambda: {"192.168.1.20"}}
    with pytest.raises(ToolError) as refused:
        check("192.168.1.20", 8470, **options)
    assert refused.value.code == "own_port"
    assert check("192.168.1.20", 80, **options)  # another port of this machine is fine
    assert check("192.168.1.21", 8470, **options)  # the same port of another machine too


def test_loopback_is_only_allowed_when_a_test_asks_for_it():
    assert check("127.0.0.1", allow_loopback=True) == "127.0.0.1"
    with pytest.raises(ToolError):
        check("8.8.8.8", allow_loopback=True)  # nothing else changes


def test_an_address_of_this_machine_is_found_by_binding_to_it():
    import socket

    from confluxius.core.netguard import _bindable

    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.168.255.254", 9))
        except OSError:
            pytest.skip("no route to a private network")
        mine = probe.getsockname()[0]
    assert _bindable(mine)
    assert _bindable("127.0.0.1")
    assert not _bindable("192.0.2.1")  # TEST-NET-1: never an address of this machine


def test_without_a_list_the_own_port_check_asks_the_machine(monkeypatch):
    # an IPv6 address of this machine (ULA, another interface) is found as well
    from confluxius.core import netguard

    asked = []
    monkeypatch.setattr(netguard, "_bindable", lambda text: asked.append(text) or True)
    with pytest.raises(ToolError) as refused:
        check("fd00::20", 8470, own_ports={8470})
    assert refused.value.code == "own_port"
    assert asked == ["fd00::20"]
    asked.clear()
    assert check("fd00::20", 80, own_ports={8470}) == "fd00::20"
    assert asked == []  # another port needs no question


def test_a_name_that_does_not_resolve_in_time_is_unreachable():
    async def slow(host, port):
        await asyncio.sleep(30)
        return ["192.168.1.5"]

    with pytest.raises(ToolError) as refused:
        check("langsam.example", resolver=slow, resolve_seconds=0.05)
    assert refused.value.code == "unreachable"


def test_with_loopback_allowed_localhost_resolves_and_still_meets_the_rules():
    resolver = resolver_of({"localhost": ["127.0.0.1", "::1"], "localhost.": ["8.8.8.8"]})
    assert check("localhost", allow_loopback=True, resolver=resolver) == "127.0.0.1"
    with pytest.raises(ToolError) as refused:
        check("localhost.", allow_loopback=True, resolver=resolver)
    assert refused.value.code == "address_not_allowed"


def test_loopback_at_the_port_of_the_platform_is_its_own_port():
    with pytest.raises(ToolError) as refused:
        check(
            "127.0.0.1",
            8470,
            allow_loopback=True,
            own_ports={8470},
            local_addresses=lambda: {"127.0.0.1"},
        )
    assert refused.value.code == "own_port"


def test_every_checked_address_of_a_name_in_the_order_of_the_lookup():
    async def both(_host, _port):
        return ["::1", "127.0.0.1"]

    assert asyncio.run(check_targets("localhost", 1883, resolver=both, allow_loopback=True)) == [
        "::1",
        "127.0.0.1",
    ]
    assert asyncio.run(check_target("localhost", 1883, resolver=both, allow_loopback=True)) == "::1"


def test_one_address_not_allowed_refuses_the_whole_name():
    async def mixed(_host, _port):
        return ["192.168.1.10", "8.8.8.8"]

    with pytest.raises(ToolError, match="address_not_allowed"):
        asyncio.run(check_targets("broker.example", 1883, resolver=mixed))
