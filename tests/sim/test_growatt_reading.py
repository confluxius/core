"""The Growatt plugin reads an inverter through the platform: in both ways over the network, with
the 32-bit pairs decoded, in one request for the measurements, and with the pause the profile asks
for. The simulator stands in for the inverter."""

import asyncio
import time
from decimal import Decimal
from itertools import pairwise

import pytest
from test_reading_end_to_end import QuietPlatform, free_port, wait_until

from confluxius.app import App
from confluxius.core.registry import entity_uid
from confluxius.simulator.slave import Faults, ModbusSlave
from confluxius.simulator.tcp import serve_tcp

FIRMWARE = "AB1.23"  # three registers of two characters
NAMES = (
    "ac_power",
    "ac_frequency",
    "ac_voltage",
    "ac_current",
    "pv1_voltage",
    "pv1_current",
    "pv1_power",
    "pv_power",
    "energy_today",
    "energy_total",
    "inverter_temperature",
    "boost_temperature",
    "inverter_status",
)


def text_words(text):
    return [(ord(a) << 8) | ord(b) for a, b in zip(text[::2], text[1::2], strict=True)]


def inverter(dtc=5200, status=1):
    """The registers of an inverter at noon: the input registers 3000 to 3106 and the identity."""
    inputs = dict.fromkeys(range(3000, 3107), 0)
    inputs.update(
        {
            3000: status,  # 1 is on grid; the high byte is the mode
            3001: 0,
            3002: 17500,  # PV power 1750.0 W
            3003: 3500,  # PV1 350.0 V
            3004: 50,  # PV1 5.0 A
            3005: 0,
            3006: 17500,
            3023: 0,
            3024: 32140,  # AC power 3214.0 W
            3025: 5002,  # 50.02 Hz
            3026: 2314,  # 231.4 V
            3027: 139,  # 13.9 A
            3049: 0,
            3050: 142,  # 14.2 kWh today
            3051: 1,
            3052: 0,  # 6553.6 kWh: the high half counts
            3093: 456,  # 45.6 degrees
            3095: 65526,  # -1.0 degrees
        }
    )
    holding = dict.fromkeys(range(9, 44), 0)
    holding.update(dict(zip(range(9, 12), text_words(FIRMWARE), strict=True)))
    holding[43] = dtc
    return inputs, holding


class CountingSlave(ModbusSlave):
    """Remembers what it was asked for, and when."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.asked = []

    def handle(self, pdu):
        self.asked.append((time.monotonic(), pdu[0]))
        return super().handle(pdu)


def run(tmp_path, serial_bus, status=1):
    platform = QuietPlatform(tmp_path)
    port = free_port()
    adapter = "modbus_rtu, serial_bus: true" if serial_bus else "modbus_tcp"
    (platform.config_dir / "confluxius.yaml").write_text(
        "plugins: {allow_unverified_profiles: true}\n"
        "resources:\n"
        f"  - {{id: sim, kind: tcp, host: 127.0.0.1, port: {port}, adapter: {adapter},"
        " response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        "  - {id: dach, plugin: growatt, profile: mic_min_tl_x, variant: modbus,"
        " connection: {resource: sim, address: 1}}\n",
        encoding="utf-8",
    )
    inputs, holding = inverter(status=status)
    slave = CountingSlave(1, inputs=inputs, holding=holding)
    found = {}

    async def scenario():
        server = await serve_tcp([slave], "127.0.0.1", port, rtu=serial_bus)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            ac_power = entity_uid("growatt", "dach", "ac_power")
            await wait_until(lambda: app.states.get(ac_power) is not None, 20)
            for name in NAMES:
                found[name] = app.states.get(entity_uid("growatt", "dach", name)).value
            found["identity"] = app.plugins.facts.identity("dach")
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())
    return found, slave


@pytest.mark.parametrize("serial_bus", [False, True], ids=["modbus_tcp", "rtu_over_tcp"])
def test_the_core_set_is_read_in_both_modes(tmp_path, serial_bus):
    found, _ = run(tmp_path, serial_bus)
    assert found["ac_power"] == Decimal(3214)
    assert found["pv_power"] == Decimal(1750)
    assert found["pv1_voltage"] == Decimal(350)
    assert found["pv1_current"] == Decimal(5)
    assert found["ac_frequency"] == Decimal("50.02")
    assert found["ac_voltage"] == Decimal("231.4")
    assert found["ac_current"] == Decimal("13.9")
    assert found["energy_today"] == Decimal("14.2")
    assert found["inverter_temperature"] == Decimal("45.6")
    assert found["inverter_status"] == "on_grid"


def test_a_negative_temperature_and_a_value_above_65535_are_decoded(tmp_path):
    found, _ = run(tmp_path, False)
    assert found["boost_temperature"] == Decimal(-1)
    assert found["energy_total"] == Decimal("6553.6")  # the high half is 1: 65536 / 10


@pytest.mark.parametrize(
    "raw,state",
    [(0, "standby"), (3, "fault"), (0x0101, "on_grid"), (0x0303, "fault"), (0x0400, "standby")],
)
def test_the_state_is_the_low_byte_of_the_status_register(tmp_path, raw, state):
    """The high byte is a mode (self test, system fault, ...) and must not hide the state."""
    found, _ = run(tmp_path, False, status=raw)
    assert found["inverter_status"] == state


def test_the_measurements_are_one_input_request_per_cycle(tmp_path):
    _, slave = run(tmp_path, False)
    functions = [function for _, function in slave.asked]
    assert functions.count(4) == 1  # all of 3000 to 3106 in one block
    assert functions.count(3) >= 1  # the identity


def test_the_pause_of_the_profile_lies_between_two_requests(tmp_path):
    _, slave = run(tmp_path, False)
    times = [moment for moment, _ in slave.asked]
    assert len(times) >= 2
    gaps = [later - earlier for earlier, later in pairwise(times)]
    assert min(gaps) >= 0.8  # 0.85 s asked, with the jitter of the clock


def test_the_identity_fits_the_profile(tmp_path):
    found, _ = run(tmp_path, False)
    report = found["identity"]
    assert report.identity.model == "5200"
    assert report.checks == ()


def test_a_silent_inverter_at_night_keeps_the_instance_registered(tmp_path):
    """The inverter sleeps and does not answer: nothing is read, nothing crashes."""
    platform = QuietPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        "plugins: {allow_unverified_profiles: true}\n"
        "resources:\n"
        f"  - {{id: sim, kind: tcp, host: 127.0.0.1, port: {port}, adapter: modbus_tcp,"
        " response_timeout_seconds: 0.3}\n"
        "integrations:\n"
        "  - {id: dach, plugin: growatt, profile: mic_min_tl_x, variant: modbus,"
        " connection: {resource: sim, address: 1}}\n",
        encoding="utf-8",
    )
    inputs, holding = inverter()
    slave = CountingSlave(1, inputs=inputs, holding=holding, faults=Faults(silent=True))

    async def scenario():
        server = await serve_tcp([slave], "127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            await wait_until(lambda: app.plugins is not None and len(slave.asked) >= 2, 20)
            state = next(s for s in app.plugins.facts.status() if s.instance_id == "dach")
            assert state.state.value in ("running", "starting")
            assert app.states.get(entity_uid("growatt", "dach", "ac_power")) is None
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())
