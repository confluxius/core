"""A web host this machine does not have: from a backup of another device, or a network that is
not up yet. The interface stayed unreachable ("web server cannot listen"); now it listens on all
addresses, as a new installation does."""

import pytest

from confluxius.web.access import present_host


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "127.0.0.1", "::1", "localhost", "pi.fritz.box"])
def test_unspecified_loopback_and_names_stay(host):
    assert present_host(host, can_bind=lambda _host: False) == host


def test_an_address_of_this_machine_stays():
    assert present_host("192.168.178.20", can_bind=lambda _host: True) == "192.168.178.20"


def test_an_address_this_machine_does_not_have_becomes_all_addresses():
    assert present_host("192.168.178.20", can_bind=lambda _host: False) == "0.0.0.0"
    assert present_host("fd00::20", can_bind=lambda _host: False) == "::"


def test_the_real_check_knows_loopback_and_a_documentation_address():
    # 192.0.2.0/24 is reserved for documentation: no machine has it
    assert present_host("192.0.2.10") == "0.0.0.0"
    assert present_host("127.0.0.1") == "127.0.0.1"
