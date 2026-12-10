"""The Emlog plugin through the whole chain: app, HTTP adapter and a simulated data logger."""

import asyncio
import json
from decimal import Decimal

from test_reading_end_to_end import QuietPlatform, free_port, wait_until

from confluxius.app import App
from confluxius.core.registry import entity_uid
from confluxius.plugin_api.vocabulary import Quality
from confluxius.simulator.http import HttpDevice

PAGE = "/pages/getinformation.php"
EXPORT = PAGE + "?export&meterindex={}"


class RecordingLogger(HttpDevice):
    """Remembers the whole target of every request: the simulator keeps only the path."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.targets = []

    async def _serve_request(self, connection, writer, request):
        self.targets.append(request.target.decode("latin-1"))
        return await super()._serve_request(connection, writer, request)


def answer(**parts):
    body = {
        "product": "Emlog - Electronic Meter Log",
        "version": 1.08,
        "Zaehlerstand_Bezug": {"Stand180": 8206.0674551, "Stand181": 8198.35, "Stand182": 1.11},
        "Zaehlerstand_Lieferung": {"Stand280": 12.5, "Stand281": 0, "Stand282": 0},
        "Wirkleistung_Bezug": {
            "Leistung170": 1204.52,
            "Leistung171": 168.01,
            "Leistung172": 991.56,
            "Leistung173": 44.95,
        },
        "Wirkleistung_Lieferung": {
            "Leistung270": 0,
            "Leistung271": 0,
            "Leistung272": 0,
            "Leistung273": 0,
        },
    }
    body.update(parts)
    return json.dumps(body).encode()


def read(tmp_path, routes, number, wanted, auth="none", also=()):
    platform = QuietPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        "plugins: {allow_unverified_profiles: true}\n"
        "resources:\n"
        f"  - {{id: sim, kind: http, host: 127.0.0.1, port: {port}, adapter: http}}\n"
        "integrations:\n"
        f"  - {{id: dach, plugin: emlog, profile: zaehler_{number}, variant: http,"
        " connection: {resource: sim}, settings: {interval_seconds: 5}}\n",
        encoding="utf-8",
    )
    device = RecordingLogger(routes={PAGE: routes}, auth=auth)
    found = {}

    async def scenario():
        server = await device.serve("127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            uids = {name: entity_uid("emlog", "dach", name) for name in (*wanted, *also)}

            def good(name):
                state = app.states.get(uids[name])
                return state is not None and state.quality is Quality.VALID

            await wait_until(lambda: all(good(name) for name in wanted), 60)
            await asyncio.sleep(1)
            for name, uid in uids.items():
                state = app.states.get(uid)
                found[name] = (state.quality, state.value) if state else (None, None)
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())
    return device, found


def test_a_meter_is_read_with_its_totals_phases_and_the_net_power(tmp_path):
    device, found = read(
        tmp_path,
        answer(),
        1,
        ("energy_import", "energy_export", "power_import", "power_import_l2", "grid_power"),
    )
    values = {name: value for name, (_, value) in found.items()}
    assert values["energy_import"] == Decimal("8206.0674551")
    assert values["power_import_l2"] == Decimal("991.56")
    assert values["grid_power"] == Decimal("1204.52")  # import 1204.52 W minus export 0 W
    assert set(device.targets) == {EXPORT.format(1)}


def test_the_second_and_third_meter_ask_their_own_number(tmp_path):
    for number in (2, 3):
        (tmp_path / str(number)).mkdir()
        device, _ = read(tmp_path / str(number), answer(), number, ("power_import",))
        assert set(device.targets) == {EXPORT.format(number)}


def test_a_value_that_arrives_as_text_is_no_value_and_the_others_are_read(tmp_path):
    # the document shows numbers in the export (text only in the other query `?heute`): a text is
    # refused by the platform for one point, the rest of the export is read as usual
    text = answer(
        Wirkleistung_Bezug={
            "Leistung170": "419.9999",
            "Leistung171": 1,
            "Leistung172": 2,
            "Leistung173": 3,
        }
    )
    _, found = read(tmp_path, text, 1, ("energy_import", "power_import_l1"), also=("power_import",))
    assert found["power_import_l1"] == (Quality.VALID, Decimal(1))
    assert found["power_import"][0] is not Quality.VALID


def test_a_meter_at_rest_gives_zeros_that_are_values_not_gaps(tmp_path):
    zeros = answer(
        Zaehlerstand_Bezug={"Stand180": 0, "Stand181": 0, "Stand182": 0},
        Wirkleistung_Bezug={"Leistung170": 0, "Leistung171": 0, "Leistung172": 0, "Leistung173": 0},
    )
    _, found = read(tmp_path, zeros, 1, ("energy_import", "power_import", "grid_power"))
    assert all(quality is Quality.VALID and value == 0 for quality, value in found.values())


def test_a_missing_field_leaves_that_value_out_and_the_rest_is_read(tmp_path):
    thin = answer(Zaehlerstand_Bezug={"Stand180": 5.5})  # no tariffs
    _, found = read(tmp_path, thin, 1, ("energy_import", "power_import"))
    assert found["energy_import"] == (Quality.VALID, Decimal("5.5"))


def test_a_negative_power_is_a_value_and_not_thrown_away(tmp_path):
    # the values go through as they are: a logger that reports the sign in the import total
    # (a meter that counts both ways) must not lose the value just when the plant feeds in
    signed = answer(
        Wirkleistung_Bezug={
            "Leistung170": -350.5,
            "Leistung171": -1,
            "Leistung172": -2,
            "Leistung173": -3,
        }
    )
    _, found = read(tmp_path, signed, 1, ("power_import", "grid_power"))
    assert found["power_import"] == (Quality.VALID, Decimal("-350.5"))
    assert found["grid_power"] == (Quality.VALID, Decimal("-350.5"))


def test_two_meters_of_one_logger_share_one_connection_and_are_both_read(tmp_path):
    platform = QuietPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        "plugins: {allow_unverified_profiles: true}\n"
        "resources:\n"
        f"  - {{id: logger, kind: http, host: 127.0.0.1, port: {port}, adapter: http}}\n"
        "integrations:\n"
        "  - {id: eins, plugin: emlog, profile: zaehler_1, variant: http,"
        " connection: {resource: logger, address: 1}, settings: {interval_seconds: 5}}\n"
        "  - {id: zwei, plugin: emlog, profile: zaehler_2, variant: http,"
        " connection: {resource: logger, address: 2}, settings: {interval_seconds: 5}}\n",
        encoding="utf-8",
    )
    device = RecordingLogger(routes={PAGE: answer()})
    found = {}

    async def scenario():
        server = await device.serve("127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            uids = {n: entity_uid("emlog", n, "power_import") for n in ("eins", "zwei")}
            await wait_until(lambda: all(app.states.get(u) for u in uids.values()), 60)
            found.update({n: app.states.get(u).value for n, u in uids.items()})
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    asyncio.run(scenario())
    assert found == {"eins": Decimal("1204.52"), "zwei": Decimal("1204.52")}
    assert {EXPORT.format(1), EXPORT.format(2)} <= set(device.targets)
