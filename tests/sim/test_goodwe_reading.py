"""The GoodWe plugin reads both kinds of inverter through the platform. The simulated device
knows only the registers the profiles name, so a request across a gap would be refused."""

import asyncio
from decimal import Decimal

import pytest
from test_growatt_setup import service_of
from test_kostal_reading import RecordingSlave, put, put_text
from test_reading_end_to_end import QuietPlatform, free_port, wait_until

from confluxius.app import App
from confluxius.core.registry import entity_uid
from confluxius.plugin_api.vocabulary import Quality
from confluxius.simulator.slave import ModbusSlave
from confluxius.simulator.tcp import serve_tcp


def number(holding, address, value, registers=1):
    put(holding, address, (value & (2 ** (16 * registers) - 1)).to_bytes(2 * registers, "big"))


def string_inverter():
    holding = {}
    put_text(holding, 512, "53000XSU000W0001", 8)
    put_text(holding, 528, "GW3000-XS", 5)
    number(holding, 546, 123456, 2)
    for address, value in ((563, 2870), (564, 1), (565, 412), (566, 123)):
        number(holding, address, value)
    return holding


def hybrid():
    holding = {}
    put_text(holding, 35003, "9010KETU000W0001", 8)
    put_text(holding, 35011, "GW10K-ET", 5)
    for address, value in ((35105, 2000), (35109, 1500), (35113, -1), (35117, -1)):
        number(holding, address, value, 2)
    for address, value in ((35139, 3300), (35171, 640), (35182, 800), (35191, 98765)):
        number(holding, address, value, 2)
    for address, value in ((35193, 153), (35206, 12000), (35209, 11000), (36025, -1200)):
        number(holding, address, value, 2)
    for address, value in ((35174, 381), (35184, 2), (35187, 1), (37007, 64)):
        number(holding, address, value)
    number(holding, 36104, 1234567, 4)
    number(holding, 36120, 7654321, 4)
    return holding


def read_through_the_platform(tmp_path, slave, profile, wanted):
    platform = QuietPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        "plugins: {allow_unverified_profiles: true}\n"
        "resources:\n"
        f"  - {{id: sim, kind: tcp, host: 127.0.0.1, port: {port}, adapter: modbus_tcp,"
        " response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        f"  - {{id: dach, plugin: goodwe, profile: {profile}, variant: modbus,"
        f" connection: {{resource: sim, address: {slave.unit}}}}}\n",
        encoding="utf-8",
    )
    found = {}

    async def scenario():
        server = await serve_tcp([slave], "127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            uids = {name: entity_uid("goodwe", "dach", name) for name in wanted}

            def good(name):
                state = app.states.get(uids[name])
                return state is not None and state.quality is Quality.VALID

            await wait_until(lambda: all(good(name) for name in wanted), 30)
            for name, uid in uids.items():
                found[name] = app.states.get(uid).value
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())
    return found


def test_an_inverter_without_battery_is_read(tmp_path):
    slave = RecordingSlave(247, holding=string_inverter())
    wanted = ("ac_power", "energy_total", "status", "model_name")
    found = read_through_the_platform(tmp_path, slave, "xs_ms_sdt", wanted)
    assert found == {
        "ac_power": Decimal(2870),
        "energy_total": Decimal("12345.6"),
        "status": "feed_in",
        "model_name": "GW3000-XS",
    }
    assert slave.refused == []


def test_a_hybrid_with_two_pv_inputs_is_read(tmp_path):
    slave = RecordingSlave(247, holding=hybrid())
    wanted = ("pv_power", "battery_power", "grid_import_energy", "grid_export_energy")
    found = read_through_the_platform(tmp_path, slave, "hybrid_et_eh", wanted)
    assert found == {
        "pv_power": Decimal(3500),
        "battery_power": Decimal(-800),
        "grid_import_energy": Decimal("76543.21"),
        "grid_export_energy": Decimal("12345.67"),
    }
    assert slave.refused == []


async def wizard_test(service, profile, holding):
    """The wizard's test of `profile` against a simulated inverter."""
    port = free_port()
    server = await serve_tcp([ModbusSlave(247, holding=holding)], "127.0.0.1", port)
    try:
        return await service.test(
            {
                "plugin": "goodwe",
                "resource": {
                    "kind": "tcp",
                    "host": "127.0.0.1",
                    "port": port,
                    "mode": "modbus_tcp",
                },
                "settings": {},
                "profile": profile,
                "variant": "modbus",
                "address": 247,
            }
        )
    finally:
        server.close()
        await server.wait_closed()


@pytest.mark.parametrize(
    ("profile", "device"), [("xs_ms_sdt", string_inverter), ("hybrid_et_eh", hybrid)]
)
def test_the_wizard_test_reads_the_device(tmp_path, profile, device):
    answer = asyncio.run(wizard_test(service_of(tmp_path), profile, device()))
    assert answer["ok"] is True
    assert answer["identity"]["checks"] == []
    assert answer["profile_check"]["problem"] is None


@pytest.mark.parametrize(
    ("profile", "device"), [("hybrid_et_eh", string_inverter), ("xs_ms_sdt", hybrid)]
)
def test_the_wizard_shows_no_value_with_the_wrong_profile(tmp_path, profile, device):
    answer = asyncio.run(wizard_test(service_of(tmp_path), profile, device()))
    check = answer["profile_check"]
    assert check["problem"] == "address_rejected"
    assert {point["verdict"] for point in check["points"]} == {"not_read"}
