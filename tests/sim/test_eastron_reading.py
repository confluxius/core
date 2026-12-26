"""The Eastron plugin reads a meter through the platform: in both ways over the network, with the
32-bit floats decoded, and only with requests a real SDM would answer. The simulator stands in for
the meter."""

import asyncio
import struct
from decimal import Decimal

import pytest
from test_growatt_reading import CountingSlave
from test_reading_end_to_end import QuietPlatform, free_port, wait_until

from confluxius.app import App
from confluxius.core.registry import entity_uid
from confluxius.plugin_api.vocabulary import Quality
from confluxius.simulator.tcp import serve_tcp

# address of the input register -> value, for the ten measurements of a single-phase meter
SINGLE = {
    0: 230.5,
    6: 5.25,
    12: -1200.0,
    18: 1250.0,
    24: 350.0,
    30: -0.5,
    70: 50.0,
    72: 1234.5,
    74: 42.25,
    342: -7.5,
}
SINGLE_NAMES = (
    "voltage",
    "current",
    "active_power",
    "apparent_power",
    "reactive_power",
    "power_factor",
    "frequency",
    "energy_import",
    "energy_export",
    "energy_total",
)
# the same for the three-phase SDM630
THREE = {
    **{address: 230.5 + i for i, address in enumerate((0, 2, 4))},
    **{address: 5.25 for address in (6, 8, 10)},
    **{address: -15000.0 for address in (12, 14, 16)},
    **{address: 15250.0 for address in (18, 20, 22)},
    **{address: 350.0 for address in (24, 26, 28)},
    **{address: -0.5 for address in (30, 32, 34)},
    48: 15.75,
    52: -45000.0,
    56: 45750.0,
    60: 1050.0,
    62: -0.25,
    70: 50.0,
    72: 1234.5,
    74: 42.25,
    200: 400.5,
    202: 401.5,
    204: 399.5,
    224: 1.5,
    342: -7.5,
}
THREE_NAMES = (
    *(f"{q}_l{n}" for q in ("voltage", "current", "active_power") for n in (1, 2, 3)),
    *(f"{q}_l{n}" for q in ("apparent_power", "reactive_power", "power_factor") for n in (1, 2, 3)),
    "current_sum",
    "active_power",
    "apparent_power",
    "reactive_power",
    "power_factor",
    "frequency",
    "energy_import",
    "energy_export",
    "voltage_l1_l2",
    "voltage_l2_l3",
    "voltage_l3_l1",
    "current_neutral",
    "energy_total",
)
SERIAL = 12345678


def f32(value):
    """The two registers of a float, the high one first."""
    return list(struct.unpack(">HH", struct.pack(">f", value)))


def registers(values):
    return {
        address + i: word for address, value in values.items() for i, word in enumerate(f32(value))
    }


def meter(profile="sdm120", meter_code=32):
    """The registers of a meter: input and holding registers, only those the profile names."""
    high, low = divmod(SERIAL, 1 << 16)
    serial = {64512: high, 64513: low}
    holding = {
        "sdm120": {**serial, 64514: meter_code, 64515: 0x0201},
        "sdm320c": serial,
        "sdm630": serial,
    }.get(profile, {})
    return registers(THREE if profile == "sdm630" else SINGLE), holding


class EastronSlave(CountingSlave):
    """Refuses what the meter refuses: odd start or count, more than 80 registers. Registers
    it does not know are refused by the base class."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.reads = []

    def handle(self, pdu):
        if pdu[0] in (3, 4):
            start, count = struct.unpack(">HH", pdu[1:5])
            self.reads.append((pdu[0], start, count))
            if start % 2 or count % 2 or count > 80:
                return bytes((pdu[0] | 0x80, 3))
        return super().handle(pdu)


def names_of(profile):
    return THREE_NAMES if profile == "sdm630" else SINGLE_NAMES


def input_reads(slave):
    return [(start, count) for function, start, count in slave.reads if function == 4]


SINGLE_REQUESTS = [(0, 2), (6, 2), (12, 2), (18, 2), (24, 2), (30, 2), (70, 6), (342, 2)]


def run(tmp_path, profile="sdm120", *, serial_bus=False, inputs=None, holding=None):
    platform = QuietPlatform(tmp_path)
    port = free_port()
    adapter = "modbus_rtu, serial_bus: true" if serial_bus else "modbus_tcp"
    (platform.config_dir / "confluxius.yaml").write_text(
        "plugins: {allow_unverified_profiles: true}\n"
        "resources:\n"
        f"  - {{id: sim, kind: tcp, host: 127.0.0.1, port: {port}, adapter: {adapter},"
        " response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        f"  - {{id: zaehler, plugin: eastron, profile: {profile}, variant: modbus,"
        " connection: {resource: sim, address: 1}}\n",
        encoding="utf-8",
    )
    default_inputs, default_holding = meter(profile)
    slave = EastronSlave(
        1,
        inputs=default_inputs if inputs is None else inputs,
        holding=default_holding if holding is None else holding,
    )
    found = {}

    async def scenario():
        server = await serve_tcp([slave], "127.0.0.1", port, rtu=serial_bus)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            uids = {name: entity_uid("eastron", "zaehler", name) for name in names_of(profile)}
            await wait_until(lambda: all(app.states.get(uid) for uid in uids.values()), 20)
            for name, uid in uids.items():
                state = app.states.get(uid)
                found[name] = state.value if state.quality is Quality.VALID else None
            found["identity"] = app.plugins.facts.identity("zaehler")
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())
    return found, slave


@pytest.mark.parametrize("serial_bus", [False, True], ids=["modbus_tcp", "rtu_over_tcp"])
def test_the_sdm120_is_read_in_both_modes(tmp_path, serial_bus):
    found, _ = run(tmp_path, serial_bus=serial_bus)
    assert found["voltage"] == Decimal("230.5")
    assert found["current"] == Decimal("5.25")
    assert found["active_power"] == Decimal(-1200)
    assert found["apparent_power"] == Decimal(1250)
    assert found["reactive_power"] == Decimal(350)
    assert found["power_factor"] == Decimal("-0.5")
    assert found["frequency"] == Decimal(50)
    assert found["energy_import"] == Decimal("1234.5")
    assert found["energy_export"] == Decimal("42.25")
    assert found["energy_total"] == Decimal("-7.5")


def test_a_cycle_is_eight_requests_without_a_split(tmp_path):
    _, slave = run(tmp_path)
    assert input_reads(slave)[:8] == SINGLE_REQUESTS


def test_the_identity_is_one_request_and_fits(tmp_path):
    found, slave = run(tmp_path)
    assert (3, 64512, 4) in slave.reads
    report = found["identity"]
    assert report.identity.model == "32"
    assert report.identity.serial == str(SERIAL)
    assert report.checks == ()


def test_nonsense_is_no_value(tmp_path):
    """NaN and numbers beyond any limit are never a value."""
    inputs, holding = meter()
    inputs.update(registers({0: float("nan"), 70: 1e30}))
    found, _ = run(tmp_path, inputs=inputs, holding=holding)
    assert found["voltage"] is None
    assert found["frequency"] is None
    assert found["current"] == Decimal("5.25")


@pytest.mark.parametrize("profile", ["sdm220", "sdm230", "sdm320c"])
def test_each_single_phase_model_reads_all_values(tmp_path, profile):
    found, slave = run(tmp_path, profile)
    assert [found[name] for name in SINGLE_NAMES] == [Decimal(str(v)) for v in SINGLE.values()]
    assert input_reads(slave) == SINGLE_REQUESTS


def test_the_sdm630_reads_in_nine_requests(tmp_path):
    found, slave = run(tmp_path, "sdm630")
    assert input_reads(slave) == [
        (0, 36),
        (48, 2),
        (52, 2),
        (56, 2),
        (60, 4),
        (70, 6),
        (200, 6),
        (224, 2),
        (342, 2),
    ]
    assert found["voltage_l3"] == Decimal("232.5")
    assert found["active_power"] == Decimal(-45000)  # exporting on all three phases
    assert found["voltage_l1_l2"] == Decimal("400.5")
    assert found["current_neutral"] == Decimal("1.5")
    assert all(found[name] is not None for name in THREE_NAMES)


def test_a_single_phase_connected_sdm630_reports_zero_phases(tmp_path):
    inputs, holding = meter("sdm630")
    inputs.update(registers({2: 0.0, 4: 0.0, 8: 0.0, 10: 0.0}))
    found, _ = run(tmp_path, "sdm630", inputs=inputs, holding=holding)
    assert found["voltage_l2"] == 0
    assert found["current_l3"] == 0
    assert found["voltage_l1"] == Decimal("230.5")
    assert found["frequency"] == Decimal(50)


def test_two_meters_on_one_bus(tmp_path):
    platform = QuietPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        "plugins: {allow_unverified_profiles: true}\n"
        "resources:\n"
        f"  - {{id: sim, kind: tcp, host: 127.0.0.1, port: {port},"
        " adapter: modbus_rtu, serial_bus: true, response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        "  - {id: haus, plugin: eastron, profile: sdm120, variant: modbus,"
        " connection: {resource: sim, address: 1}}\n"
        "  - {id: wallbox, plugin: eastron, profile: sdm230, variant: modbus,"
        " connection: {resource: sim, address: 2}}\n",
        encoding="utf-8",
    )
    inputs, holding = meter("sdm120")
    other = {**inputs, **registers({0: 224.5})}
    slaves = [EastronSlave(1, inputs=inputs, holding=holding), EastronSlave(2, inputs=other)]
    uids = [entity_uid("eastron", name, "voltage") for name in ("haus", "wallbox")]
    found = []

    async def scenario():
        server = await serve_tcp(slaves, "127.0.0.1", port, rtu=True)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            await wait_until(lambda: all(app.states.get(uid) for uid in uids), 20)
            found.extend(app.states.get(uid).value for uid in uids)
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())
    assert found == [Decimal("230.5"), Decimal("224.5")]


def test_the_other_word_order_shows_in_the_frequency_and_never_as_the_true_values(tmp_path):
    """A meter set to "low word first". Many swapped numbers are tiny and pass the limits, so the
    profile cannot reject them all: the frequency cannot pass, and what does pass is nowhere near
    the display, which is what the confirmation compares."""
    inputs, holding = meter()
    swapped = {a + i: inputs[a + 1 - i] for a in SINGLE for i in (0, 1)}
    found, _ = run(tmp_path, inputs=swapped, holding=holding)
    assert found["frequency"] is None
    assert found["voltage"] is None or abs(found["voltage"]) < 1
    for name, true in zip(SINGLE_NAMES, SINGLE.values(), strict=True):
        assert found[name] != Decimal(str(true))
