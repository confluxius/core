"""An unverified profile reads only at a device whose record confirms its content, and it never
opens the write protection (phase: profile check at the device)."""

import asyncio
import shutil
from datetime import UTC, datetime
from decimal import Decimal

from test_reading_end_to_end import QuietPlatform, example_plugins, free_port, wait_until

from confluxius.app import App
from confluxius.core.catalog import default_catalog
from confluxius.core.registry import device_uid, entity_uid
from confluxius.plugins.host import InstanceState
from confluxius.plugins.profile_check import profile_content_hash, record_entry, record_for
from confluxius.plugins.profiles import load_profile
from confluxius.simulator.slave import ModbusSlave
from confluxius.simulator.tcp import serve_tcp

STATE = entity_uid("example_device", "sn1", "ac_power")
DEVICE = device_uid("example_device", "sn1")
REGISTERS = {30775: 500, 30776: 1, 40100: 1000}


def plugins_with_unverified_profile(tmp_path):
    """A copy of the example device plugin whose profile is `unverified`."""
    root = tmp_path / "plugins"
    shutil.copytree(example_plugins() / "example_device", root / "example_device")
    profile = root / "example_device" / "profiles" / "ex_1000.yaml"
    text = profile.read_text(encoding="utf-8")
    assert "verification: field_tested" in text
    profile.write_text(text.replace("verification: field_tested", "verification: unverified"))
    return root, profile


def confirmation(profile_file, **changes):
    profile, problems = load_profile(profile_file, default_catalog(), allow_unverified=True)
    assert problems == []
    variant = profile.variants["modbus"]
    record = record_for(
        profile,
        variant,
        compared=["ac_power"],
        model="EX-1000",
        firmware="1.0",
        now=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
    )
    assert record.content_hash == profile_content_hash(profile, variant)
    return {**record_entry(record), **changes}


def yaml_flow(mapping):
    items = ", ".join(f"{key}: {value!r}" for key, value in mapping.items())
    return "{" + items + "}"


def start(tmp_path, *, check=None, switch=False):
    platform = QuietPlatform(tmp_path)
    port = free_port()
    root, profile_file = plugins_with_unverified_profile(tmp_path)
    record = "" if check is None else f", profile_check: {yaml_flow(check(profile_file))}"
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{root.as_posix()}'], allow_unverified_profiles: "
        f"{str(switch).lower()}}}\n"
        "resources:\n"
        f"  - {{id: sim, kind: tcp, host: 127.0.0.1, port: {port}, adapter: modbus_tcp,"
        " response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        "  - {id: dev, plugin: example_device, settings: {serial: sn1},"
        f" profile: ex_1000, variant: modbus, connection: {{resource: sim, address: 1}}{record}}}\n",
        encoding="utf-8",
    )
    return platform, port


def run(platform, port, during):
    async def scenario():
        server = await serve_tcp([ModbusSlave(1, holding=dict(REGISTERS))], "127.0.0.1", port)
        app = App(platform)
        task = asyncio.create_task(app.run())
        try:
            return await during(app)
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    return asyncio.run(scenario())


def status(app):
    return next(s for s in app.plugins.status() if s.instance_id == "dev")


async def failed_with(app, code):
    await wait_until(lambda: app.plugins is not None, 15)
    await wait_until(lambda: status(app).state is InstanceState.FAILED, 15)
    assert status(app).problem.code == code
    assert app.states.get(STATE) is None


def test_unverified_profile_without_confirmation_does_not_start(tmp_path):
    platform, port = start(tmp_path)

    async def during(app):
        await failed_with(app, "profile_unconfirmed")

    run(platform, port, during)


def test_confirmed_unverified_profile_reads_but_has_no_write_points(tmp_path):
    platform, port = start(tmp_path, check=confirmation)

    async def during(app):
        await wait_until(lambda: app.states.get(STATE) is not None, 15)
        assert app.states.get(STATE).value == Decimal(5000)
        assert status(app).state is InstanceState.RUNNING
        assert dict(app.plugins.write_points(DEVICE)) == {}  # the profile has a write point

    run(platform, port, during)


def test_record_with_a_forged_hash_is_refused(tmp_path):
    platform, port = start(tmp_path, check=lambda f: confirmation(f, content_hash="0" * 64))

    async def during(app):
        await failed_with(app, "profile_unconfirmed")

    run(platform, port, during)


def test_record_of_another_variant_is_refused(tmp_path):
    platform, port = start(tmp_path, check=lambda f: confirmation(f, variant="http"))

    async def during(app):
        await failed_with(app, "profile_unconfirmed")

    run(platform, port, during)


def test_switch_lifts_the_duty_but_not_the_write_lock(tmp_path):
    platform, port = start(tmp_path, switch=True)

    async def during(app):
        await wait_until(lambda: app.states.get(STATE) is not None, 15)
        assert dict(app.plugins.write_points(DEVICE)) == {}

    run(platform, port, during)


def test_the_record_of_a_device_added_in_the_interface_can_be_changed(tmp_path):
    from confluxius.integration_service import IntegrationService

    platform = QuietPlatform(tmp_path)
    port = free_port()
    root, profile_file = plugins_with_unverified_profile(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{root.as_posix()}']}}\n"
        "resources:\n"
        f"  - {{id: sim, kind: tcp, host: 127.0.0.1, port: {port}, adapter: modbus_tcp,"
        " response_timeout_seconds: 1.0}\n",
        encoding="utf-8",
    )
    record = confirmation(profile_file)
    entry = {
        "id": "dev",
        "plugin": "example_device",
        "settings": {"serial": "sn1"},
        "profile": "ex_1000",
        "variant": "modbus",
        "connection": {"resource": "sim", "address": 1},
    }

    async def during(app):
        await wait_until(lambda: app.config_versions is not None, 15)
        service = IntegrationService(
            app.config_versions,
            hooks=app.live_hooks(),
            settings=lambda: app.settings,
            translator=app.translator,
        )
        added = await service.add(None, entry, None)  # no record: it is added, and it fails
        assert added.ok and added.state == "failed", added
        assert status(app).problem.code == "profile_unconfirmed"
        assert app.states.get(STATE) is None
        revision = app.config_versions.active_revision
        fixed = await service.update(revision, "dev", {"profile_check": record})
        assert fixed.ok, fixed
        await wait_until(lambda: app.states.get(STATE) is not None, 15)
        assert dict(app.plugins.write_points(DEVICE)) == {}
        forged = {**record, "content_hash": "0" * 64}
        bad = await service.update(
            app.config_versions.active_revision, "dev", {"profile_check": forged}
        )
        assert bad.ok and bad.state == "failed", bad  # a configuration code: failed, not undone
        assert status(app).problem.code == "profile_unconfirmed"

    run(platform, port, during)
