"""The ports the tests start their servers on."""

import socket

from tests import ports

# the lowest port a system hands out on its own (Linux; Windows starts at 49152)
EPHEMERAL = 32768


def test_a_port_lies_below_the_range_the_system_hands_out_itself():
    found = [ports.free_port() for _ in range(50)]
    assert all(1024 < port < EPHEMERAL for port in found)
    assert len(set(found)) == 50


def test_a_busy_port_is_passed_over():
    first = ports.free_port()
    with socket.socket() as blocker:
        blocker.bind(("127.0.0.1", first + 1))
        blocker.listen()
        assert ports.free_port() != first + 1


def test_each_worker_of_a_parallel_run_has_its_own_ports():
    blocks = [set(ports.block(f"gw{number}")) for number in range(24)]
    assert sum(len(block) for block in blocks) == len(set().union(*blocks))
    assert max(set().union(*blocks)) < EPHEMERAL
    assert ports.block("master") == ports.block("gw0")
