"""The Sungrow plugin reads a hybrid inverter through the platform. The simulated device knows only
the input registers the profile names, so a request across a gap would be refused."""

import asyncio
from decimal import Decimal

from test_growatt_setup import service_of
from test_kostal_reading import RecordingSlave, put, put_text
from test_reading_end_to_end import QuietPlatform, free_port, wait_until

from confluxius.app import App
from confluxius.core.registry import entity_uid
from confluxius.plugin_api.vocabulary import Quality
from confluxius.simulator.slave import ModbusSlave
from confluxius.simulator.tcp import serve_tcp


def put_number(registers, register, value, count=1):
    """At the protocol's register number (one above the address), low word first."""
    value &= 2 ** (16 * count) - 1
    words = [(value >> (16 * i)) & 0xFFFF for i in range(count)]
    put(registers, register - 1, b"".join(word.to_bytes(2, "big") for word in words))


def inverter(code=0x0E03):
    registers = {}
    put_text(registers, 4989, "A0000000001", 10)
    for register, value in ((5000, code), (5008, 425), (13000, 0x0040), (13001, 0b100)):
        put_number(registers, register, value)
    for register, value in ((13002, 153), (13023, 645), (13024, 990), (13025, 231)):
        put_number(registers, register, value)
    for register, value in ((5004, 87650), (5017, 5400), (5214, 800), (5601, -1200)):
        put_number(registers, register, value, 2)
    for register, value in ((13003, 98765), (13008, 640), (13027, 11000), (13034, 3300)):
        put_number(registers, register, value, 2)
    for register, value in ((13037, 76543), (13041, 12000), (13046, 12345)):
        put_number(registers, register, value, 2)
    return registers


def test_a_hybrid_is_read_through_the_platform(tmp_path):
    slave = RecordingSlave(1, inputs=inverter())
    platform = QuietPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        "plugins: {allow_unverified_profiles: true}\n"
        "resources:\n"
        f"  - {{id: sim, kind: tcp, host: 127.0.0.1, port: {port}, adapter: modbus_tcp,"
        " response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        "  - {id: dach, plugin: sungrow, profile: sh_hybrid, variant: modbus,"
        " connection: {resource: sim, address: 1}}\n",
        encoding="utf-8",
    )
    wanted = ("pv_power", "battery_power", "grid_power", "grid_export_energy", "model_name")
    found = {}

    async def scenario():
        server = await serve_tcp([slave], "127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            uids = {name: entity_uid("sungrow", "dach", name) for name in wanted}

            def good(name):
                state = app.states.get(uids[name])
                return state is not None and state.quality is Quality.VALID

            await wait_until(lambda: all(good(name) for name in wanted), 60)
            for name, uid in uids.items():
                found[name] = app.states.get(uid).value
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())
    assert found == {
        "pv_power": Decimal(5400),
        "battery_power": Decimal(-800),
        "grid_power": Decimal(-1200),
        "grid_export_energy": Decimal("1234.5"),
        "model_name": "SH10RT",
    }
    assert slave.refused == []


async def wizard_test(service, inputs):
    port = free_port()
    server = await serve_tcp([ModbusSlave(1, inputs=inputs)], "127.0.0.1", port)
    try:
        return await service.test(
            {
                "plugin": "sungrow",
                "resource": {
                    "kind": "tcp",
                    "host": "127.0.0.1",
                    "port": port,
                    "mode": "modbus_tcp",
                },
                "settings": {},
                "profile": "sh_hybrid",
                "variant": "modbus",
                "address": 1,
            }
        )
    finally:
        server.close()
        await server.wait_closed()


def test_the_wizard_test_reads_the_device(tmp_path):
    answer = asyncio.run(wizard_test(service_of(tmp_path), inverter()))
    assert answer["ok"] is True
    assert answer["identity"]["checks"] == []
    assert answer["profile_check"]["problem"] is None


def test_the_wizard_warns_about_a_commercial_model(tmp_path):
    answer = asyncio.run(wizard_test(service_of(tmp_path), inverter(0x0E51)))
    assert answer["identity"]["checks"] == ["model_mismatch"]
