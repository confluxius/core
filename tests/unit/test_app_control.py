"""The control path wired into the app: three protection layers from the configuration to a
plugin that can write."""

import asyncio
import json
import shutil
import sys
from datetime import UTC, datetime
from decimal import Decimal

import pytest
import yaml
from test_app import RecordingPlatform, example_plugins, run_app

from confluxius.app import App, Mode
from confluxius.core.commands import CommandState as S
from confluxius.core.commands import Origin
from confluxius.core.registry import device_uid
from confluxius.plugin_api import EntityType
from confluxius.status import AppStatus
from confluxius.storage import config_versions as store
from confluxius.storage.config_versions import CONFIG_DB, CONFIG_MIGRATIONS
from confluxius.storage.database import Database

STAMP = "2026-11-29T12:00:00Z"
UID = device_uid("writer_device", "sn1")
ALLOWED = "{sn1: {outputs: {charge_limit: {allowed: true, attached: other}}}}"
OPEN = "{enabled: true, active: true, device_min_interval_seconds: 0}"
WRITER = """

    async def write(self, point, value):
        from decimal import Decimal

        from confluxius.plugin_api import WriteResult

        WRITES.append((point, value))
        return WriteResult(Decimal(value))
"""


def plugins_with_writer(tmp_path):
    """A copy of the example plugins whose device plugin can write, plus a list of its writes."""
    target = tmp_path / "plugins"
    shutil.copytree(example_plugins(), target, ignore=shutil.ignore_patterns("__pycache__"))
    (target / "example_device").rename(target / "writer_device")  # its own module name
    manifest = target / "writer_device" / "manifest.yaml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace("id: example_device", "id: writer_device"),
        encoding="utf-8",
    )
    source = target / "writer_device" / "plugin.py"
    source.write_text(
        source.read_text(encoding="utf-8") + WRITER.replace("WRITES", "_WRITES"),
        encoding="utf-8",
    )
    source.write_text(
        source.read_text(encoding="utf-8") + "\n\n_WRITES: list = []\n", encoding="utf-8"
    )
    return target


def configure(platform, plugins, control, devices=ALLOWED, stored=False):
    """`control` None: no section in the file; `devices` None: nothing is released.
    `stored`: the instance is not in the file but in the active configuration version."""
    instance = (
        "{id: dev, plugin: writer_device, settings: {serial: sn1},"
        " connection: {resource: bus1, address: 1}, profile: ex_1000, variant: modbus"
        + ("" if devices is None else f", devices: {devices}")
        + "}"
    )
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{plugins.as_posix()}']}}\n"
        + ("" if control is None else f"control: {control}\n")
        + "resources:\n"
        "  - {id: bus1, kind: tcp, host: 127.0.0.1, port: 59999, adapter: modbus_tcp}\n"
        + ("" if stored else f"integrations:\n  - {instance}\n"),
        encoding="utf-8",
    )
    if stored:
        write_active_version(platform.data_dir, {"integrations": [yaml.safe_load(instance)]})


def write_active_version(data_dir, content):
    """A config.db whose only version is active."""
    data_dir.mkdir(exist_ok=True)

    def work(conn):
        revision = store.insert_version(
            conn,
            base_revision=None,
            created_at=STAMP,
            origin="test",
            comment="",
            content=json.dumps(content),
            findings="{}",
        )
        store.make_active(conn, revision, STAMP)

    async def scenario():
        db = Database(data_dir / CONFIG_DB, migrations=CONFIG_MIGRATIONS)
        await db.open(datetime(2026, 11, 29, 12, 0, tzinfo=UTC))
        try:
            await db.call(work)
        finally:
            await db.close()

    asyncio.run(scenario())


async def charge_limit(app):
    for _ in range(400):
        for record in app.registry.entities(UID):
            # registered during the setup; written to only once the instance runs
            if record.description.point == "charge_limit" and app.plugins.facts.writer(UID):
                return record.entity_id
        await asyncio.sleep(0.01)
    raise AssertionError("the device never registered")


def forget_writer_modules():
    """`writes_of` takes the first writer module in sys.modules: leave none behind."""
    for name in [n for n in sys.modules if n.endswith("writer_device.plugin")]:
        del sys.modules[name]


def writes_of(app):
    module = next(m for n, m in sys.modules.items() if n.endswith("writer_device.plugin"))
    return module._WRITES


def run(tmp_path, control, scenario, devices=ALLOWED, stored=False):
    forget_writer_modules()
    platform = RecordingPlatform(tmp_path)
    configure(platform, plugins_with_writer(tmp_path), control, devices, stored)
    out = {}

    async def during(app):
        entity = await charge_limit(app)
        out["result"] = await scenario(app, entity)
        out["writes"] = list(writes_of(app))
        out["health"] = AppStatus(app).health().commands

    try:
        _app, code, _events, logs = run_app(platform, during)
    finally:
        forget_writer_modules()
    assert code == 0
    out["logs"] = logs
    return out


async def send(app, entity, value=1000):
    sub = await app.commands.submit(entity_id=entity, setpoint=Decimal(value), origin=Origin.USER)
    return sub


@pytest.mark.parametrize(
    ("control", "devices", "reason"),
    [
        ("{enabled: true}", ALLOWED, "control_off"),
        (None, ALLOWED, "control_off"),
        (OPEN, None, "output_not_released"),
        (OPEN, "{sn1: {outputs: {charge_limit: {attached: other}}}}", "output_not_released"),
        (OPEN, "{sn1: {outputs: {charge_limit: {allowed: true}}}}", "output_not_released"),
        (OPEN, ALLOWED.replace("other", "othr"), "output_not_released"),
        (OPEN, ALLOWED.replace("sn1", "sn2"), "output_not_released"),
    ],
)
def test_a_closed_layer_blocks_and_nothing_reaches_the_plugin(tmp_path, control, devices, reason):
    out = run(tmp_path, control, send, devices)

    assert (out["result"].state, out["result"].reason) == (S.REJECTED, reason)
    assert out["writes"] == []


def test_all_layers_open_writes_through_to_the_plugin_and_confirms(tmp_path):
    async def scenario(app, entity):
        sub = await send(app, entity)
        return await app.commands.wait(sub.id, 5)

    out = run(tmp_path, OPEN, scenario)

    assert out["result"].state is S.CONFIRMED
    assert out["writes"] == [("charge_limit", Decimal(1000))]
    assert out["health"]["control"] == {
        "active": True,
        "allowed_outputs": 1,
        "locked_outputs": 0,
        "legacy_devices": 0,
        "executor": True,
    }
    assert not [r for r in out["logs"] if "control_devices_obsolete" in r["message"]]


STORED = ALLOWED.replace("allowed: true", "allowed: true, layout: 2")


def test_a_release_stored_with_the_layout_writes_through(tmp_path):
    async def scenario(app, entity):
        sub = await send(app, entity)
        return await app.commands.wait(sub.id, 5)

    out = run(tmp_path, OPEN, scenario, STORED, stored=True)

    assert out["result"].state is S.CONFIRMED
    assert not [r for r in out["logs"] if "output_release_outdated" in r["message"]]


def test_a_release_stored_before_the_regrouping_blocks_a_command(tmp_path):
    out = run(tmp_path, OPEN, send, ALLOWED, stored=True)

    assert (out["result"].state, out["result"].reason) == (S.REJECTED, "output_not_released")
    assert out["writes"] == []
    warnings = [r for r in out["logs"] if "output_release_outdated" in r["message"]]
    assert [r["level"] for r in warnings] == ["WARNING"]
    assert "instance dev device sn1 output charge_limit" in warnings[0]["message"]


def test_a_yaml_release_needs_no_layout(tmp_path):
    async def scenario(app, entity):
        sub = await send(app, entity)
        return await app.commands.wait(sub.id, 5)

    out = run(tmp_path, OPEN, scenario, ALLOWED)

    assert out["result"].state is S.CONFIRMED
    assert not [r for r in out["logs"] if "output_release_outdated" in r["message"]]


def test_a_legacy_device_list_releases_nothing(tmp_path):
    control = f"{{enabled: true, active: true, devices: ['{UID}']}}"

    out = run(tmp_path, control, send, devices=None)

    assert (out["result"].state, out["result"].reason) == (S.REJECTED, "output_not_released")
    assert out["writes"] == []
    assert out["health"]["control"]["legacy_devices"] == 1
    assert out["health"]["control"]["allowed_outputs"] == 0
    warnings = [r for r in out["logs"] if "control_devices_obsolete" in r["message"]]
    assert [r["level"] for r in warnings] == ["WARNING"]
    assert UID not in warnings[0]["message"]


def test_the_default_configuration_is_off_but_ready_to_be_switched_on(tmp_path):
    async def scenario(app, entity):
        return app._control_bridge

    out = run(tmp_path, None, scenario, devices=None)

    assert out["result"] is not None
    assert out["health"]["control"] == {
        "active": False,
        "allowed_outputs": 0,
        "locked_outputs": 0,
        "legacy_devices": 0,
        "executor": True,
    }


def test_the_command_core_learns_entity_types_from_the_registry(tmp_path):
    """Also while control is off: buttons of unknown outcome are closed by their type."""

    async def scenario(app, entity):
        lookup = app.commands._entity_type
        assert lookup is not None
        return lookup(entity), lookup("button.nothing")

    out = run(tmp_path, None, scenario, devices=None)

    assert out["result"] == (EntityType.NUMBER, None)


def test_switching_on_in_the_running_app_needs_no_restart(tmp_path):
    """The state the app built before the start is the one the source and executor read."""

    async def scenario(app, entity):
        closed = await send(app, entity)
        before = list(writes_of(app))
        app.control.apply_version({"control": {"active": True}})
        opened = await send(app, entity)
        return closed, before, await app.commands.wait(opened.id, 5)

    out = run(tmp_path, None, scenario)

    closed, before, record = out["result"]
    assert (closed.reason, before) == ("control_off", [])
    assert record.state is S.CONFIRMED
    assert out["writes"] == [("charge_limit", Decimal(1000))]


def test_the_control_state_exists_as_soon_as_the_configuration_was_read(tmp_path):
    platform = RecordingPlatform(tmp_path)
    configure(platform, plugins_with_writer(tmp_path), OPEN)
    app = App(platform)
    assert (app.control.active, app.control.summary()["allowed_outputs"]) == (False, 0)

    assert app.read_config().ok

    assert app.control.active
    assert app.control.yaml_owns_switch and app.control.from_yaml("dev")
    assert app.control.summary()["allowed_outputs"] == 1


def test_a_configuration_with_findings_switches_nothing_on(tmp_path):
    platform = RecordingPlatform(tmp_path)
    configure(platform, plugins_with_writer(tmp_path), OPEN)
    path = platform.config_dir / "confluxius.yaml"
    path.write_text(path.read_text(encoding="utf-8") + "lifecycle: klingon\n", encoding="utf-8")
    app = App(platform)

    assert not app.read_config().ok

    assert app.control.summary() == {"active": False, "allowed_outputs": 0, "locked_outputs": 0}


def test_diagnose_mode_connects_nothing(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text("lifecycle: klingon\n", encoding="utf-8")

    app, code, _events, _logs = run_app(platform)

    assert code == 0 and app.mode is Mode.DIAGNOSE
    assert app._control_bridge is None


def unreadable_lines(caplog):
    messages = [r.getMessage() for r in caplog.records]
    return [line for line in messages if "control_unreadable_at_start" in line]


def test_a_huge_integer_key_in_the_outputs_switches_everything_off_with_a_code(tmp_path, caplog):
    platform = RecordingPlatform(tmp_path)
    configure(
        platform,
        plugins_with_writer(tmp_path),
        OPEN,
        # an explicit key: a plain one may not be longer than 1024 characters; hex: no limit
        "{? 0x" + "f" * 5000 + " : {outputs: {charge_limit: {allowed: true, attached: other}}}}",
    )
    app = App(platform)

    app.read_config()

    assert app.control.summary() == {"active": False, "allowed_outputs": 0, "locked_outputs": 0}
    lines = unreadable_lines(caplog)
    assert len(lines) == 1 and "ffff" not in lines[0]
    assert lines[0].endswith("ValueError")


def test_an_unreadable_second_read_of_the_yaml_is_logged_with_its_type_only(
    tmp_path, caplog, monkeypatch
):
    platform = RecordingPlatform(tmp_path)
    configure(platform, plugins_with_writer(tmp_path), OPEN)
    app = App(platform)
    monkeypatch.setattr(
        "confluxius.app.load_yaml", lambda path: (_ for _ in ()).throw(OSError("secret path"))
    )

    app.read_config()

    assert not app.control.active
    lines = unreadable_lines(caplog)
    assert len(lines) == 1 and lines[0].endswith("OSError") and "secret" not in lines[0]


def test_read_config_with_log_source_warns_about_the_releases_it_just_found(tmp_path, caplog):
    """The probe path reads the configuration with `log_source=True`: the warning comes from
    the list computed by that very read, not from the one of an earlier read."""
    platform = RecordingPlatform(tmp_path)
    configure(platform, plugins_with_writer(tmp_path), OPEN, ALLOWED, stored=True)

    async def scenario():
        app = App(platform, start_web=False)
        assert app.outdated_releases == []
        with caplog.at_level("WARNING"):
            app.read_config(log_source=True)
        return app

    app = asyncio.run(scenario())

    assert app.outdated_releases == [("dev", "sn1", "charge_limit")]
    warnings = [r for r in caplog.records if "output_release_outdated" in r.getMessage()]
    assert len(warnings) == 1
    assert "instance dev device sn1 output charge_limit" in warnings[0].getMessage()
