"""Three services of one Victron GX (system, MPPT solar charger, battery monitor) on one shared
Modbus TCP connection, each under its own unit ID, against the simulator."""

import asyncio
from decimal import Decimal
from pathlib import Path

import yaml
from test_reading_end_to_end import QuietPlatform, wait_until

from confluxius.app import App
from confluxius.core.registry import entity_uid
from confluxius.plugin_api import Quality
from confluxius.simulator.__main__ import _slaves, parse_args
from confluxius.simulator.slave import ModbusSlave
from confluxius.simulator.tcp import serve_tcp
from tests.ports import free_port

ROOT = Path(__file__).resolve().parents[2]
PROFILES = ROOT / "src" / "confluxius" / "integrations" / "victron" / "profiles"
EXAMPLE = ROOT / "examples" / "simulator" / "victron_gx.yaml"

SYSTEM, MPPT, SHUNT = 100, 226, 225


class CountingSlave(ModbusSlave):
    """A unit that remembers every read (first address, count) and refuses reads that touch given
    registers, as a GX refuses a register the device behind it has no value for."""

    def __init__(self, *args, refuse=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.reads: list[range] = []
        self.refuse = set(refuse)

    def handle(self, pdu):
        if pdu and pdu[0] == 3 and len(pdu) >= 5:
            address = int.from_bytes(pdu[1:3], "big")
            asked = range(address, address + int.from_bytes(pdu[3:5], "big"))
            self.reads.append(asked)
            if self.refuse & set(asked):
                return bytes((0x83, 2))  # illegal data address
        return super().handle(pdu)


def gx(refuse_shunt=()):
    """The raw values of a user's Cerbo GX (feedback 15.12.2026) and of a charger and a shunt."""
    system = dict.fromkeys(range(800, 851), 0)
    system.update(
        dict(zip(range(800, 806), (0x6330, 0x3361, 0x6236, 0x3031, 0x3233, 0x3435), strict=True))
    )
    system.update({840: 522, 841: 0, 842: 0, 843: 35, 844: 0, 845: 0, 846: 0, 850: 420})
    mppt = dict.fromkeys(range(771, 794), 0)
    mppt.update({771: 5240, 772: 125, 775: 3, 776: 9050, 777: 46, 784: 12, 793: 8211})
    shunt = dict.fromkeys(range(259, 304), 0)
    shunt.update({259: 5185, 261: 65526, 262: 215, 265: 1342, 266: 350, 303: 36})
    return [
        CountingSlave(SYSTEM, holding=system),
        CountingSlave(MPPT, holding=mppt),
        CountingSlave(SHUNT, holding=shunt, refuse=refuse_shunt),
    ]


def run(tmp_path, slaves, wanted, missing=()):
    """Run the app against the GX until every entity of `wanted` (instance, point) has a state;
    return the states of `wanted` and `missing` (which may never get one) by (instance, point)."""
    platform = QuietPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        "resources:\n"
        f"  - {{id: gx, kind: tcp, host: 127.0.0.1, port: {port}, adapter: modbus_tcp,"
        " response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        "  - {id: system, plugin: victron, profile: system, variant: modbus,"
        f" settings: {{interval_seconds: 1}}, connection: {{resource: gx, address: {SYSTEM}}}}}\n"
        "  - {id: mppt, plugin: victron, profile: solarcharger, variant: modbus,"
        f" settings: {{interval_seconds: 1}}, connection: {{resource: gx, address: {MPPT}}}}}\n"
        "  - {id: shunt, plugin: victron, profile: battery, variant: modbus,"
        f" settings: {{interval_seconds: 1}}, connection: {{resource: gx, address: {SHUNT}}}}}\n",
        encoding="utf-8",
    )
    out = {}

    def state(instance, point):
        return app.states.get(entity_uid("victron", instance, point))

    async def main():
        nonlocal app
        server = await serve_tcp(slaves, "127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            await wait_until(lambda: all(state(*key) is not None for key in wanted), 30)
            await asyncio.sleep(2.5)  # a few more cycles, so a refused read has happened
            out["states"] = {key: state(*key) for key in (*wanted, *missing)}
        finally:
            app.request_stop()
            out["code"] = await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    app = None
    asyncio.run(main())
    assert out["code"] == 0
    return out["states"]


def valid(states, key):
    s = states[key]
    assert s is not None and s.quality is Quality.VALID, (key, s)
    return s.value


def test_each_service_reads_its_own_unit(tmp_path):
    wanted = [
        ("system", "battery_voltage"),
        ("system", "battery_soc"),
        ("system", "battery_state"),
        ("mppt", "battery_voltage"),
        ("mppt", "pv_power"),
        ("mppt", "charge_state"),
        ("shunt", "voltage"),
        ("shunt", "current"),
        ("shunt", "soc"),
        ("shunt", "consumed_ah"),
        ("shunt", "temperature"),
    ]
    states = run(tmp_path, gx(), wanted)
    assert valid(states, ("system", "battery_voltage")) == Decimal("52.2")
    assert valid(states, ("system", "battery_soc")) == Decimal(35)
    assert valid(states, ("system", "battery_state")) == "idle"
    assert valid(states, ("mppt", "battery_voltage")) == Decimal("52.4")
    assert valid(states, ("mppt", "pv_power")) == Decimal(8211)
    assert valid(states, ("mppt", "charge_state")) == "bulk"
    assert valid(states, ("shunt", "voltage")) == Decimal("51.85")
    assert valid(states, ("shunt", "current")) == Decimal(-1)
    assert valid(states, ("shunt", "soc")) == Decimal(35)
    assert valid(states, ("shunt", "consumed_ah")) == Decimal("-134.2")
    assert valid(states, ("shunt", "temperature")) == Decimal("21.5")


def test_a_refused_temperature_keeps_the_rest(tmp_path):
    wanted = [("shunt", "voltage"), ("shunt", "current"), ("shunt", "soc")]
    slaves = gx(refuse_shunt={262})
    states = run(tmp_path, slaves, wanted, missing=[("shunt", "temperature")])
    assert valid(states, ("shunt", "voltage")) == Decimal("51.85")
    assert valid(states, ("shunt", "current")) == Decimal(-1)
    assert valid(states, ("shunt", "soc")) == Decimal(35)
    temperature = states[("shunt", "temperature")]
    assert temperature is None or temperature.quality is not Quality.VALID
    # the temperature is asked alone: the GX never refuses the current with it
    assert not any(261 in asked and 262 in asked for asked in slaves[2].reads)


def test_no_request_touches_a_reserved_register(tmp_path):
    slaves = gx()
    run(tmp_path, slaves, [("system", "pv_dc_power"), ("mppt", "pv_power"), ("shunt", "soc")])
    system, mppt, _ = slaves
    touched = {a for asked in mppt.reads for a in asked}
    assert not touched & {773, 774, 778, 779, 780, 781, 782, 783}
    assert not {a for asked in system.reads for a in asked} & {847, 848, 849}


def test_the_shipped_simulator_file_gives_every_point_a_valid_value(tmp_path):
    # examples/simulator/victron_gx.yaml must follow the profiles: a point added or moved there
    # without the file would show up as missing here
    slaves = _slaves(parse_args(["tcp", "--registers", "0", "--values", str(EXAMPLE)]))
    assert sorted(s.unit for s in slaves) == sorted((SYSTEM, MPPT, SHUNT))
    slaves.sort(key=lambda s: (SYSTEM, MPPT, SHUNT).index(s.unit))
    wanted = [
        (instance, name)
        for instance, profile in (
            ("system", "system"),
            ("mppt", "solarcharger"),
            ("shunt", "battery"),
        )
        for name, point in yaml.safe_load((PROFILES / f"{profile}.yaml").read_text("utf-8"))[
            "points"
        ].items()
        if not point.get("helper")
    ]
    states = run(tmp_path, slaves, wanted)
    for key in wanted:
        valid(states, key)
    assert valid(states, ("system", "battery_state")) == "discharging"
    assert valid(states, ("system", "grid_l1")) == Decimal(150)
    assert valid(states, ("system", "battery_power")) == Decimal(-444)
    assert valid(states, ("mppt", "pv_power")) == Decimal(180)
    assert valid(states, ("shunt", "time_to_go")) == Decimal("12.5")
