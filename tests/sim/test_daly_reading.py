"""A Daly Smart BMS through the whole platform: app, adapter `daly`, profile and a simulated BMS."""

import asyncio
from decimal import Decimal

from test_reading_end_to_end import QuietPlatform, wait_until

from confluxius.app import App
from confluxius.core.registry import entity_uid
from confluxius.plugin_api.vocabulary import Quality
from confluxius.simulator.daly import DalyBms, serve_daly_tcp
from tests.ports import free_port

# values of the check, in the layout of the document
DATA = {
    # total voltage 52.8 V, 0 V gathered, current 30100 = +10.0 A, SOC 87.5 %
    0x90: bytes.fromhex("021002107594036B"),
    # highest cell 3.380 V (cell 3), lowest 3.300 V (cell 7)
    0x91: bytes.fromhex("0D34030CE407") + bytes(2),
    # highest 31 °C (sensor 1), lowest 20 °C (sensor 2), both with the offset 40
    0x92: bytes((71, 1, 60, 2)) + bytes(4),
    # state charging (the current is +10 A), charge MOS on, discharge MOS on, 12 cycles, 80000 mAh
    0x93: bytes((1, 1, 1, 12)) + (80000).to_bytes(4, "big"),
    # 8 cells, 2 sensors, charger not connected, load connected
    0x94: bytes((8, 2, 0, 1)) + bytes(4),
    # no fault
    0x98: bytes(8),
}
CELLS_MV = [3300, 3310, 3380, 3320, 3330, 3340, 3300, 3350]


def read(tmp_path, bms, cells, wanted, also=(), variant="tcp", settled=None):
    """(quality, value) of the wanted points once they are valid, and of the also-points a while
    after, or once `settled` holds."""
    platform = QuietPlatform(tmp_path)
    port = free_port()
    typed = "" if cells is None else f", cells: {cells}"
    (platform.config_dir / "confluxius.yaml").write_text(
        "plugins: {allow_unverified_profiles: true}\n"
        "resources:\n"
        f"  - {{id: uart, kind: tcp, serial_bus: true, host: 127.0.0.1, port: {port},"
        " adapter: daly, response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        f"  - {{id: akku, plugin: daly_bms, profile: bms, variant: {variant},"
        f" settings: {{interval_seconds: 2{typed}}}, connection: {{resource: uart}}}}\n",
        encoding="utf-8",
    )
    found = {}

    async def scenario():
        server = await serve_daly_tcp(bms, "127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            uids = {name: entity_uid("daly_bms", "akku", name) for name in (*wanted, *also)}

            def good(name):
                state = app.states.get(uids[name])
                return state is not None and state.quality is Quality.VALID

            await wait_until(lambda: all(good(name) for name in wanted), 60)
            if settled is not None:
                await wait_until(settled, 60)
            elif also:
                await asyncio.sleep(4)  # the cycles have asked for these too
            for name, uid in uids.items():
                state = app.states.get(uid)
                found[name] = (state.quality, state.value) if state else (None, None)
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())
    return found


def values_of(found):
    return {name: value for name, (_, value) in found.items()}


def test_a_bms_is_read_with_its_values_and_every_cell(tmp_path):
    names = (
        "voltage", "current", "soc", "power", "cell_voltage_max", "cell_voltage_max_no",
        "cell_voltage_min_no", "temperature_max", "temperature_min", "state", "charge_mos",
        "cycles", "capacity_remaining", "charger_connected", "load_connected", "fault_code",
        "alarms_voltage", "faults_protection",
        "cell_1", "cell_3", "cell_8",
    )  # fmt: skip
    found = read(tmp_path, DalyBms(DATA, CELLS_MV), 8, names)
    assert values_of(found) == {
        "voltage": Decimal("52.8"),
        "current": Decimal(10),
        "soc": Decimal("87.5"),
        "power": Decimal(528),  # 52.8 V times 10 A
        "cell_voltage_max": Decimal("3.38"),
        "cell_voltage_max_no": Decimal(3),
        "cell_voltage_min_no": Decimal(7),
        "temperature_max": Decimal(31),
        "temperature_min": Decimal(20),
        "state": "charging",
        "charge_mos": "on",
        "cycles": Decimal(12),
        "capacity_remaining": Decimal(80),
        "charger_connected": "disconnected",
        "load_connected": "connected",
        "fault_code": Decimal(0),
        "alarms_voltage": Decimal(0),
        "faults_protection": Decimal(0),
        "cell_1": Decimal("3.3"),
        "cell_3": Decimal("3.38"),
        "cell_8": Decimal("3.35"),
    }


def test_a_pack_of_ten_cells_needs_four_frames_and_gets_all_ten_cells(tmp_path):
    cells = [3200 + 10 * n for n in range(10)]
    bms = DalyBms(DATA, cells)
    found = read(tmp_path, bms, 10, ("cell_1", "cell_4", "cell_10"))
    assert values_of(found) == {
        "cell_1": Decimal("3.2"),
        "cell_4": Decimal("3.23"),
        "cell_10": Decimal("3.29"),
    }


def test_a_pack_of_32_cells_needs_eleven_frames_and_gets_all_32_cells(tmp_path):
    cells = [3000 + 10 * n for n in range(32)]
    found = read(tmp_path, DalyBms(DATA, cells), 32, ("cell_1", "cell_25", "cell_32"))
    assert values_of(found) == {
        "cell_1": Decimal(3),
        "cell_25": Decimal("3.24"),
        "cell_32": Decimal("3.31"),
    }


def test_a_charging_current_below_the_offset_is_negative_and_the_power_follows(tmp_path):
    data = {**DATA, 0x90: bytes.fromhex("0210021074CC036B")}  # 29900: -10.0 A
    found = read(tmp_path, DalyBms(data, CELLS_MV), 8, ("current", "power"))
    assert values_of(found) == {"current": Decimal(-10), "power": Decimal(-528)}


def test_only_the_typed_in_cells_exist_even_if_the_pack_sends_more(tmp_path):
    # 4 typed in, 8 cells sent: the cells 5 to 8 are neither read nor shown
    found = read(tmp_path, DalyBms(DATA, CELLS_MV), 4, ("cell_1", "cell_4"), also=("cell_5",))
    assert values_of(found)["cell_4"] == Decimal("3.32")
    assert found["cell_5"] == (None, None)


def test_more_cells_typed_in_than_the_pack_has_still_gives_the_cells_it_has(tmp_path):
    # 8 typed in at a pack of 4: two frames come, not three; the rest is read as well
    bms = DalyBms(DATA, CELLS_MV[:4])
    found = read(tmp_path, bms, 8, ("voltage", "cell_1", "cell_4"), also=("cell_8",))
    assert values_of(found)["cell_4"] == Decimal("3.32")
    assert found["cell_8"][0] is not Quality.VALID


def test_without_a_typed_number_the_cells_the_bms_reports_are_read(tmp_path):
    # the BMS says 8 cells (data ID 94): cell 8 is there, cell 9 is not
    found = read(tmp_path, DalyBms(DATA, CELLS_MV), None, ("cell_1", "cell_8"), also=("cell_9",))
    assert (found["cell_1"][1], found["cell_8"][1]) == (Decimal("3.3"), Decimal("3.35"))
    assert found["cell_9"] == (None, None)


def test_a_silent_bms_gives_no_value(tmp_path):
    bms = DalyBms(DATA, CELLS_MV)
    bms.silent = True
    # waited for by the request, not by a time: under load the first cycle comes late
    found = read(tmp_path, bms, 8, (), also=("voltage",), settled=lambda: 0x90 in bms.requests)
    assert found["voltage"][0] is not Quality.VALID
    assert 0x90 in bms.requests  # it was asked


def test_an_alarm_in_the_bytes_before_the_fault_code_is_shown(tmp_path):
    # cell voltage high level 2 (byte 0, bit 1) and short circuit protection (byte 6, bit 2);
    # the fault code in byte 7 stays 0
    data = {**DATA, 0x98: bytes((0b10, 0, 0, 0, 0, 0, 0b100, 0))}
    found = read(
        tmp_path, DalyBms(data, CELLS_MV), 8, ("alarms_voltage", "faults_protection", "fault_code")
    )
    assert values_of(found) == {
        "alarms_voltage": Decimal(2),
        "faults_protection": Decimal(4),
        "fault_code": Decimal(0),
    }
