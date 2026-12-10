"""The connection test of the wizard for a PI30 inverter behind a serial network adapter."""

import asyncio

from test_setup_network import service_of

from confluxius.simulator.pi30 import ANSWERS_PI30, Pi30Inverter, serve_pi30_tcp
from tests.ports import free_port


def draft(port):
    return {
        "plugin": "mppsolar",
        "resource": {"kind": "tcp", "host": "127.0.0.1", "port": port, "mode": "serial_over_tcp"},
        "settings": {"interval_seconds": 5},
        "profile": "pi30",
        "variant": "tcp",
    }


def test_setup_identifies_pi30_and_shows_serial_and_firmware(tmp_path):
    answer = asyncio.run(against(ANSWERS_PI30, tmp_path))
    assert answer["ok"] is True and answer["problem"] is None
    identity = answer["identity"]
    assert identity["model"] == "PI30"
    assert identity["serial"] == "92931909100412"
    assert identity["firmware"]
    assert identity["checks"] == []


def test_setup_flags_another_protocol(tmp_path):
    answer = asyncio.run(against({**ANSWERS_PI30, "QPI": "PI16"}, tmp_path))
    assert "model_mismatch" in answer["identity"]["checks"]


async def against(answers, tmp_path):
    port = free_port()
    server = await serve_pi30_tcp(Pi30Inverter(answers), "127.0.0.1", port)
    try:
        return await service_of(tmp_path).test(draft(port))
    finally:
        server.close()
        await server.wait_closed()
