"""The connection test of the wizard for a plugin that has a profile (Emlog): what is told when
nothing answers and when something else answers."""

import asyncio

from test_setup_network import against, service_of
from test_shelly_end_to_end import free_port

from confluxius.simulator.http import HttpDevice


def draft(port):
    return {
        "plugin": "emlog",
        "profile": "zaehler_1",
        "variant": "http",
        "resource": {"kind": "http", "host": "127.0.0.1", "port": port},
        "settings": {"interval_seconds": 5},
    }


def test_an_address_where_nothing_answers_is_unreachable_not_another_device(tmp_path):
    port = free_port()  # nothing listens
    answer = asyncio.run(service_of(tmp_path).test(draft(port)))
    assert (answer["ok"], answer["problem"]) == (False, "unreachable")


def test_something_else_at_the_address_is_not_a_device(tmp_path):
    port = free_port()
    device = HttpDevice()  # answers, but the page of the logger is not there (404)
    answer = asyncio.run(against(device, port, service_of(tmp_path), draft(port)))
    assert (answer["ok"], answer["problem"]) == (False, "not_a_device")
