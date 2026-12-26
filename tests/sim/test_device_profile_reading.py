"""The platform reads a device by the profile file of that device: it creates the file, reads
what the user added to it, and leaves a broken file alone. The Eastron simulator stands in for
the meter."""

import asyncio
from datetime import UTC, datetime
from decimal import Decimal

from test_eastron_reading import SINGLE, EastronSlave, input_reads, meter, registers
from test_reading_end_to_end import QuietPlatform, free_port, wait_until

from confluxius.__main__ import main
from confluxius.app import App
from confluxius.core.catalog import default_catalog
from confluxius.core.registry import entity_uid
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.profile_check import record_entry, record_for
from confluxius.plugins.profiles import load_profile
from confluxius.simulator.tcp import serve_tcp
from confluxius.status import AppStatus
from confluxius.web.serialize import integration_json

ADDED_POINT = """  reactive_total:
    entity: {name: Blindenergie gesamt, entity_type: sensor, measurement_class: other, unit: var}
    stages: {decode: {type: f32}}
"""
PLUGIN_FILE = BUILTIN_ROOT / "eastron" / "profiles" / "sdm120.yaml"


def confirmation():
    """The record of a person who compared the voltage with the display, as the wizard makes it."""
    profile, problems = load_profile(PLUGIN_FILE, default_catalog(), allow_unverified=True)
    assert not problems
    record = record_for(
        profile,
        profile.variants["modbus"],
        compared=("voltage",),
        model="32",
        firmware="",
        now=datetime(2026, 12, 4, tzinfo=UTC),
    )
    entry = record_entry(record)
    return (
        f"{{profile: {entry['profile']}, variant: {entry['variant']},"
        f" content_hash: '{entry['content_hash']}', confirmed_at: '{entry['confirmed_at']}',"
        " compared: [voltage]}"
    )


class Site:
    """One installation: its configuration with Eastron meters on one simulated bus."""

    def __init__(self, tmp_path, names=("zaehler",), *, confirmed=True):
        self.platform = QuietPlatform(tmp_path)
        self.port = free_port()
        self.names = names
        check = f", profile_check: {confirmation()}" if confirmed else ""
        entries = "".join(
            f"  - {{id: {name}, plugin: eastron, profile: sdm120, variant: modbus,"
            f" connection: {{resource: sim, address: {address}}}{check}}}\n"
            for address, name in enumerate(names, 1)
        )
        self.config_file = self.platform.config_dir / "confluxius.yaml"
        self.config_file.write_text(
            "resources:\n"
            f"  - {{id: sim, kind: tcp, host: 127.0.0.1, port: {self.port},"
            " adapter: modbus_rtu, serial_bus: true, response_timeout_seconds: 1.0}\n"
            "integrations:\n" + entries,
            encoding="utf-8",
        )

    def file(self, name="zaehler"):
        return self.platform.config_dir / "device-profiles" / f"device-{name}.yaml"

    def add_point(self, name="zaehler"):
        text = self.file(name).read_text(encoding="utf-8")
        text = text.replace("\nvariants:\n", "\n" + ADDED_POINT + "variants:\n", 1)
        line = "      energy_total: {address: 342, table: input}\n"
        text = text.replace(line, line + "      reactive_total: {address: 344, table: input}\n", 1)
        self.file(name).write_text(text, encoding="utf-8")

    def run(self, until, look):
        """Start the platform with a meter at every address, wait for `until`, return `look`."""
        inputs, holding = meter()
        inputs.update(registers({344: 123.5}))
        slaves = [
            EastronSlave(address, inputs=dict(inputs), holding=holding)
            for address in range(1, len(self.names) + 1)
        ]
        found = {}

        async def scenario():
            server = await serve_tcp(slaves, "127.0.0.1", self.port, rtu=True)
            app = App(self.platform, start_web=False)
            task = asyncio.create_task(app.run())
            try:
                await wait_until(lambda: app.plugins is not None and until(app), 20)
                found.update(look(app))
            finally:
                app.request_stop()
                await asyncio.wait_for(task, 60)
                server.close()
                await server.wait_closed()

        asyncio.run(scenario())
        return found, slaves


def uid(name, point):
    return entity_uid("eastron", name, point)


def reads(name, point="voltage"):
    return lambda app: app.states.get(uid(name, point)) is not None


def status(app, name):
    return next(s for s in app.plugins.facts.status() if s.instance_id == name)


def settled(name, state):
    return lambda app: any(
        s.instance_id == name and s.state.value == state for s in app.plugins.facts.status()
    )


def test_the_first_start_creates_the_file_and_the_confirmation_holds(tmp_path):
    site = Site(tmp_path)
    found, _ = site.run(
        reads("zaehler"),
        lambda app: {"check": app.plugins.facts.profile_check_state("zaehler")},
    )
    assert site.file().is_file()
    assert found["check"] == "confirmed"


def test_an_unchanged_unverified_profile_reads_and_is_unconfirmed(tmp_path):
    site = Site(tmp_path, confirmed=False)
    found, slaves = site.run(
        reads("zaehler"),
        lambda app: {"check": app.plugins.facts.profile_check_state("zaehler")},
    )
    assert found["check"] == "unconfirmed"
    assert site.file().is_file() and input_reads(slaves[0])


def test_an_added_register_is_read_without_a_new_confirmation(tmp_path):
    site = Site(tmp_path)
    site.run(reads("zaehler"), lambda app: {})
    site.add_point()
    found, _ = site.run(
        reads("zaehler", "reactive_total"),
        lambda app: {
            "value": app.states.get(uid("zaehler", "reactive_total")).value,
            "name": app.registry.entity(uid("zaehler", "reactive_total")).display_name,
            "check": app.plugins.facts.profile_check_state("zaehler"),
        },
    )
    assert found["value"] == Decimal("123.5")
    assert found["name"] == "Blindenergie gesamt"
    assert found["check"] == "modified"


def test_only_the_changed_one_of_two_meters_is_read_differently(tmp_path):
    site = Site(tmp_path, ("haus", "keller"))
    site.run(reads("keller"), lambda app: {})
    site.add_point("keller")
    found, slaves = site.run(
        lambda app: reads("haus")(app) and reads("keller", "reactive_total")(app),
        lambda app: {
            "added": app.states.get(uid("haus", "reactive_total")),
            "haus": app.plugins.facts.profile_check_state("haus"),
            "keller": app.plugins.facts.profile_check_state("keller"),
        },
    )
    assert found == {"added": None, "haus": "confirmed", "keller": "modified"}
    assert (344, 2) not in input_reads(slaves[0])
    assert (344, 2) in input_reads(slaves[1]) or (342, 4) in input_reads(slaves[1])


def test_a_broken_file_stops_its_device_only_and_is_not_replaced(tmp_path):
    site = Site(tmp_path, ("haus", "keller"))
    site.run(reads("keller"), lambda app: {})
    site.file("haus").write_text("points: [\n", encoding="utf-8")
    found, slaves = site.run(
        reads("keller"),
        lambda app: {
            "state": status(app, "haus").state.value,
            "problem": status(app, "haus").problem,
        },
    )
    assert found["state"] == "config_invalid"
    assert found["problem"].code == "device_profile_invalid"
    assert found["problem"].params["file"] == "device-profiles/device-haus.yaml"
    assert found["problem"].params["line"] == 2
    assert found["problem"].params["reason"] == "yaml_syntax"
    assert not slaves[0].reads  # no fallback to the plugin's profile
    assert site.file("haus").read_text(encoding="utf-8") == "points: [\n"


def test_a_directory_that_cannot_be_written_stops_the_devices_not_the_platform(tmp_path):
    site = Site(tmp_path)
    (site.platform.config_dir / "device-profiles").write_text("in the way", encoding="utf-8")
    found, slaves = site.run(
        settled("zaehler", "config_invalid"),
        lambda app: {"code": status(app, "zaehler").problem.code},
    )
    assert found["code"] == "device_profile_unwritable"
    assert not slaves[0].reads


def test_check_config_creates_nothing_and_names_a_broken_file(tmp_path, capsys):
    site = Site(tmp_path)
    arguments = ["--check-config", "--config", str(site.config_file)]
    assert main(arguments) == 0
    assert not (site.platform.config_dir / "device-profiles").exists()
    site.file().parent.mkdir()
    site.file().write_text("points: [\n", encoding="utf-8")
    capsys.readouterr()
    assert main(arguments) == 1
    out = capsys.readouterr().out
    assert "device-profiles/device-zaehler.yaml" in out and "yaml_syntax" in out


def test_the_values_of_an_unchanged_copy_are_those_of_the_plugin(tmp_path):
    site = Site(tmp_path)
    found, _ = site.run(
        reads("zaehler", "energy_total"),
        lambda app: {"voltage": app.states.get(uid("zaehler", "voltage")).value},
    )
    assert found["voltage"] == Decimal(str(SINGLE[0]))


def test_the_status_names_the_file_and_the_hooks_put_it_aside(tmp_path):
    site = Site(tmp_path)

    def look(app):
        info = next(i for i in AppStatus(app).integrations() if i.id == "zaehler")
        sent = integration_json(info, app.translator, "en")
        app.live_hooks().forget_profile("zaehler")
        app.live_hooks().forget_profile("nothing")  # no file: nothing happens
        return {key: sent[key] for key in ("profile_file", "profile_newer")}

    found, _ = site.run(reads("zaehler"), look)
    assert found == {"profile_file": "device-profiles/device-zaehler.yaml", "profile_newer": False}
    names = [p.name for p in site.file().parent.iterdir()]
    assert len(names) == 1 and names[0].startswith("device-zaehler.yaml.removed-")


def test_a_file_that_no_longer_fits_its_entry_is_named_in_the_status(tmp_path):
    site = Site(tmp_path, ("haus", "keller"))
    site.run(reads("keller"), lambda app: {})
    text = site.file("haus").read_text(encoding="utf-8")
    # the variant gets another name, in the file and in the checksums of `origin`
    renamed = text.replace("\n  modbus:\n", "\n  rtu:\n", 1)
    renamed = renamed.replace("\n    modbus: ", "\n    rtu: ", 1)
    renamed = renamed.replace("variant: modbus, point", "variant: rtu, point")
    assert renamed != text
    site.file("haus").write_text(renamed, encoding="utf-8")
    found, _ = site.run(
        reads("keller"),
        lambda app: {"problem": status(app, "haus").problem},
    )
    assert found["problem"].code == "device_profile_invalid"
    assert found["problem"].params["file"] == "device-profiles/device-haus.yaml"
    assert found["problem"].params["reason"].startswith("variant_unknown")
    assert main(["--check-config", "--config", str(site.config_file)]) == 1


def test_the_status_says_how_the_device_is_attached(tmp_path):
    site = Site(tmp_path)

    def look(app):
        sent = {
            info.id: integration_json(info, app.translator, "en")
            for info in AppStatus(app).integrations()
        }
        return {key: sent["zaehler"][key] for key in ("attachment", "link")}

    found, _ = site.run(reads("zaehler"), look)
    assert found["attachment"] == "network"
    assert set(found["link"]) == {"adapter", "port", "address"}
