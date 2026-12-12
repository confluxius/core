"""A Voltronic PI30 inverter through the whole platform: app, adapter `pi30`, profile and a
simulated inverter."""

import asyncio
import logging
from decimal import Decimal
from pathlib import Path

from test_reading_end_to_end import QuietPlatform, wait_until

from confluxius.app import App
from confluxius.core.registry import entity_uid
from confluxius.integrations import mppsolar
from confluxius.plugin_api.vocabulary import Quality
from confluxius.simulator.pi30 import ANSWERS_PI30, Pi30Inverter, serve_pi30_tcp
from tests.ports import free_port

PROFILES = Path(mppsolar.__file__).parent / "profiles"


def read(tmp_path, inverter, wanted, also=(), interval=2, settle=4):
    """(quality, value) of the wanted points once they are valid, and of the also-points `settle`
    seconds after."""
    platform = QuietPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        "plugins: {allow_unverified_profiles: true}\n"
        "resources:\n"
        f"  - {{id: uart, kind: tcp, serial_bus: true, host: 127.0.0.1, port: {port},"
        " adapter: pi30, response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        "  - {id: wr, plugin: mppsolar, profile: pi30, variant: tcp,"
        f" settings: {{interval_seconds: {interval}}}, connection: {{resource: uart}}}}\n",
        encoding="utf-8",
    )
    found = {}

    async def scenario():
        server = await serve_pi30_tcp(inverter, "127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            uids = {name: entity_uid("mppsolar", "wr", name) for name in (*wanted, *also)}

            def good(name):
                state = app.states.get(uids[name])
                return state is not None and state.quality is Quality.VALID

            await wait_until(lambda: all(good(name) for name in wanted), 60)
            if also:
                await asyncio.sleep(settle)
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


def test_values_arrive_through_the_platform(tmp_path):
    names = ("grid_voltage", "battery_soc", "mode", "battery_power")
    found = read(tmp_path, Pi30Inverter(ANSWERS_PI30), names)
    assert found == {
        "grid_voltage": (Quality.VALID, Decimal(230)),
        "battery_soc": (Quality.VALID, Decimal(85)),
        "mode": (Quality.VALID, "battery"),
        "battery_power": (Quality.VALID, Decimal(521)),  # 52.10 V times 10 A
    }


def test_nak_for_optional_commands_leaves_only_those_out(tmp_path, caplog):
    inverter = Pi30Inverter(ANSWERS_PI30, nak={"QPIGS2", "QET"})
    with caplog.at_level(logging.INFO):
        found = read(
            tmp_path,
            inverter,
            ("grid_voltage", "battery_soc"),
            also=("pv2_voltage", "pv_energy_total"),
        )
    assert found["grid_voltage"][0] is Quality.VALID
    # no state at all for the points of a refused command; the names are real profile points
    assert found["pv2_voltage"] == (None, None)
    assert found["pv_energy_total"] == (None, None)
    profile = (PROFILES / "pi30.yaml").read_text(encoding="utf-8")
    assert "  pv2_voltage:" in profile and "  pv_energy_total:" in profile
    assert {"QPIGS2", "QET"} <= set(inverter.requests)  # they were asked
    # the scheduler reports a failed read or postprocess as a WARNING containing "failed"
    mine = ("confluxius.core.scheduler", "confluxius.integrations")
    failures = [
        r.getMessage()
        for r in caplog.records
        if r.levelno >= logging.WARNING and r.name.startswith(mine)
    ]
    assert not [m for m in failures if "failed" in m]


def test_groups_run_at_their_own_interval(tmp_path):
    # the app runs on the system clock: a short real interval instead of a FakeClock
    inverter = Pi30Inverter(ANSWERS_PI30)
    read(tmp_path, inverter, ("grid_voltage",), also=("grid_voltage",), interval=1, settle=3)
    assert inverter.requests.count("QPIGS") >= 2
    # the 3 s of run time leave a margin of one cycle; QPIRI is due once at the start and next
    # after an hour
    assert inverter.requests.count("QPIRI") == 1


def test_a_silent_optional_command_does_not_take_the_required_values_down(tmp_path):
    # QPIGS2 times out on every request: the run of its own group fails, the others go on
    inverter = Pi30Inverter(ANSWERS_PI30, silent={"QPIGS2"})
    names = ("grid_voltage", "mode", "fault_active")
    found = read(tmp_path, inverter, names, also=("pv2_voltage",))
    assert found["grid_voltage"] == (Quality.VALID, Decimal(230))
    assert found["mode"] == (Quality.VALID, "battery")
    assert found["fault_active"] == (Quality.VALID, False)  # a warning bit only, no fault
    assert "QPIGS2" in inverter.requests  # it was asked and stayed unanswered
