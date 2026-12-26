"""The SMA plugin reads a hybrid inverter through the platform: unit id 3, holding registers,
the device's markers for "no value", and the direct current sum over two requests. The simulator
stands in for the inverter."""

import asyncio
import struct
from decimal import Decimal

from test_growatt_setup import service_of
from test_reading_end_to_end import QuietPlatform, free_port, wait_until

from confluxius.app import App
from confluxius.core.registry import entity_uid
from confluxius.plugin_api.vocabulary import Quality
from confluxius.simulator.slave import ModbusSlave
from confluxius.simulator.tcp import serve_tcp

NAMES = (
    "status",
    "ac_power",
    "ac_frequency",
    "energy_total",
    "pv1_power",
    "pv2_power",
    "pv_power",
    "battery_soc",
    "battery_current",
    "battery_temperature",
)


def put(registers, address, value, count=2):
    raw = (value % (1 << (16 * count))).to_bytes(2 * count, "big")
    for i in range(count):
        registers[address + i] = int.from_bytes(raw[2 * i : 2 * i + 2], "big")


def inverter():
    """An STP 8.0 SE: everything not named here answers "no value" as a signed number."""
    holding = {}
    for first, end in ((30053, 30059), (30201, 30203), (30500, 31410)):
        for address in range(first, end):
            holding[address] = 0x8000 if address % 2 else 0
    put(holding, 30053, 19050)
    put(holding, 30057, 3001234567)
    put(holding, 30201, 307)
    put(holding, 30513, 12345678, 4)
    put(holding, 30773, 2000)
    put(holding, 30961, 1500)
    put(holding, 30775, -250)
    put(holding, 30803, 5001)
    put(holding, 30843, -12500)
    put(holding, 30845, 64)
    return holding


class RecordingSlave(ModbusSlave):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.reads = []

    def handle(self, pdu):
        if pdu[0] in (3, 4):
            self.reads.append((pdu[0], *struct.unpack(">HH", pdu[1:5])))
        return super().handle(pdu)


def test_a_hybrid_inverter_is_read_with_unit_3(tmp_path):
    platform = QuietPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        "plugins: {allow_unverified_profiles: true}\n"
        "resources:\n"
        f"  - {{id: sim, kind: tcp, host: 127.0.0.1, port: {port}, adapter: modbus_tcp,"
        " response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        "  - {id: dach, plugin: sma, profile: tripower_se, variant: modbus,"
        " connection: {resource: sim, address: 3}}\n",
        encoding="utf-8",
    )
    slave = RecordingSlave(3, holding=inverter())
    found = {}

    async def scenario():
        server = await serve_tcp([slave], "127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            uids = {name: entity_uid("sma", "dach", name) for name in NAMES}
            await wait_until(lambda: all(app.states.get(uid) for uid in uids.values()), 30)
            for name, uid in uids.items():
                state = app.states.get(uid)
                found[name] = state.value if state.quality is Quality.VALID else None
            found["identity"] = app.plugins.facts.identity("dach")
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())

    assert found["status"] == "ok"
    assert found["ac_power"] == Decimal(-250)
    assert found["ac_frequency"] == Decimal("50.01")
    assert found["energy_total"] == Decimal("12345.678")
    assert (found["pv1_power"], found["pv2_power"], found["pv_power"]) == (
        Decimal(2000),
        Decimal(1500),
        Decimal(3500),
    )
    assert found["battery_current"] == Decimal("-12.5")
    assert found["battery_soc"] == Decimal(64)
    assert found["battery_temperature"] is None  # the marker of the device, not -214748364.8
    assert (found["identity"].identity.model, found["identity"].identity.serial) == (
        "19050",
        "3001234567",
    )
    assert {function for function, _, _ in slave.reads} == {3}
    assert any(start <= 30775 < start + count for _, start, count in slave.reads)


async def wizard_test(service, profile):
    """The wizard's test of `profile` against the simulated STP 8.0 SE."""
    port = free_port()
    server = await serve_tcp([ModbusSlave(3, holding=inverter())], "127.0.0.1", port)
    try:
        return await service.test(
            {
                "plugin": "sma",
                "resource": {
                    "kind": "tcp",
                    "host": "127.0.0.1",
                    "port": port,
                    "mode": "modbus_tcp",
                },
                "settings": {},
                "profile": profile,
                "variant": "modbus",
                "address": 3,
            }
        )
    finally:
        server.close()
        await server.wait_closed()


def test_the_wizard_test_gets_through_all_reads_with_the_pause(tmp_path):
    answer = asyncio.run(wizard_test(service_of(tmp_path), "tripower_se"))
    values = {row["point"]: row["value"] for row in answer["entities"]}
    assert answer["ok"] is True
    assert answer["profile_check"]["required"] is True
    assert answer["identity"]["checks"] == []
    assert Decimal(values["pv_power"]) == Decimal(3500)
    assert values["battery_temperature"] is None


def test_the_wrong_family_is_warned_about_and_the_right_one_suggested(tmp_path):
    answer = asyncio.run(wizard_test(service_of(tmp_path), "sunny_boy"))
    assert "model_mismatch" in answer["identity"]["checks"]
    assert answer["identity"]["suggestions"] == ["tripower_se"]
