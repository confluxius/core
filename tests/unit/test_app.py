import asyncio
import copy
import json
import logging
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from net import free_port, raw_get, wait_until

from confluxius.__main__ import main
from confluxius.app import App, Mode
from confluxius.config import default_settings
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.events import Event, PlatformStarted, PlatformStopping
from confluxius.core.registry import Registry, RegistryError, device_uid, entity_uid
from confluxius.core.state import State, StateManager
from confluxius.core.supervisor import GroupState, SupervisedGroup
from confluxius.core.watchdog import RestartGuard
from confluxius.platform import GenericPlatform
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType, Flag, Quality
from confluxius.plugins.host import InstanceState
from confluxius.simulator.slave import Faults, ModbusSlave
from confluxius.simulator.tcp import serve_tcp
from confluxius.storage.database import Database
from confluxius.storage.metadata import MetadataStore
from confluxius.storage.states import StateStore


class RecordingPlatform(GenericPlatform):
    """Generic platform that records notifications and installs no signal handlers."""

    def __init__(self, root):
        super().__init__(root / "config", root / "data")
        self.calls = []
        self.config_dir.mkdir()

    def install_stop_handler(self, loop, callback):
        self.calls.append("stop_handler")

    def notify_ready(self):
        self.calls.append("ready")

    def notify_stopping(self):
        self.calls.append("stopping")


def run_app(platform, during=None, clock=None, start_web=False):
    """Start the app, wait until it is ready, run `during`, stop it."""

    # the limits of start and stop only keep a hanging test from hanging for ever: a slow CI disk
    # takes more than 5 s to migrate the databases of a start

    async def scenario():
        app = App(platform, clock=clock, start_web=start_web)
        events = app.bus.subscribe(Event, name="test")
        task = asyncio.create_task(app.run())
        started = await asyncio.wait_for(events.get(), 60)
        log_records = app.log_ring.records
        if during is not None:
            await during(app)
        app.request_stop()
        code = await asyncio.wait_for(task, 60)
        return app, code, [started, await events.get()], log_records()

    return asyncio.run(scenario())


def test_start_and_stop_in_normal_mode(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text("name: Haus\n", encoding="utf-8")

    app, code, events, _ = run_app(platform)

    assert code == 0
    assert app.mode is Mode.NORMAL
    assert app.settings["name"] == "Haus"
    assert events == [PlatformStarted(mode="normal"), PlatformStopping()]
    assert platform.calls == ["stop_handler", "ready", "stopping"]


def test_readiness_is_visible_in_the_metrics_file(tmp_path):
    platform = RecordingPlatform(tmp_path)

    async def during(app):
        await asyncio.sleep(0.05)
        metrics = json.loads((platform.data_dir / "metrics.json").read_text(encoding="utf-8"))
        assert metrics["mode"] == "normal"
        assert {"uptime_seconds", "lag_p99_ms", "lag_max_ms", "lag_samples"} <= set(metrics)

    run_app(platform, during)


def test_unwritable_metrics_do_not_stop_the_loop_monitor(tmp_path):
    platform = RecordingPlatform(tmp_path)
    platform.data_dir.mkdir()
    (platform.data_dir / "metrics.json").mkdir()  # os.replace onto a directory fails everywhere
    beats = []

    async def during(app):
        beats.append(app.lag.last_beat)
        await asyncio.sleep(0.4)
        beats.append(app.lag.last_beat)

    app, code, _, log_records = run_app(platform, during)

    assert code == 0
    assert app.mode is Mode.NORMAL
    assert beats[1] > beats[0]
    warnings = [record for record in log_records if record["level"] == "WARNING"]
    assert len(warnings) == 1
    assert "metrics" in warnings[0]["message"]


def test_invalid_configuration_starts_diagnose_mode_and_logs_the_issue(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text("lifecycle: klingon\n", encoding="utf-8")

    app, code, events, log_records = run_app(platform)

    assert code == 0
    assert app.mode is Mode.DIAGNOSE
    assert events[0] == PlatformStarted(mode="diagnose")
    assert [issue.code for issue in app.issues] == ["wrong_type"]
    messages = [record["message"] for record in log_records]
    assert any("confluxius.yaml:1 [lifecycle]" in message for message in messages)


def test_unreadable_configuration_starts_diagnose_mode(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").mkdir()

    app, code, events, _ = run_app(platform)

    assert code == 0
    assert app.mode is Mode.DIAGNOSE
    assert [issue.code for issue in app.issues] == ["unreadable_file"]
    assert events[0] == PlatformStarted(mode="diagnose")


def test_secrets_file_that_cannot_be_protected_does_not_stop_the_start(tmp_path):
    class Foreign(RecordingPlatform):
        def protect_secret_file(self, path):
            raise PermissionError(13, "not yours")

    platform = Foreign(tmp_path)
    (platform.config_dir / "secrets.yaml").write_text("token: hidden-value\n", encoding="utf-8")

    app, code, _, log_records = run_app(platform)

    assert code == 0
    assert app.mode is Mode.NORMAL
    warnings = [record["message"] for record in log_records if record["level"] == "WARNING"]
    assert len(warnings) == 1
    assert "secrets.yaml" in warnings[0]
    assert "hidden-value" not in warnings[0]


def test_three_recent_stalls_start_diagnose_mode(tmp_path):
    platform = RecordingPlatform(tmp_path)
    platform.data_dir.mkdir()
    guard = RestartGuard(platform.data_dir / "watchdog.json")
    clock = FakeClock()
    now = clock.utc_now().timestamp()
    for offset in (30, 20, 10):
        guard.record_stall(now - offset)

    app, _, _, _ = run_app(platform, clock=clock)

    assert app.mode is Mode.DIAGNOSE
    assert app.issues == []


def test_registered_groups_are_stopped_on_shutdown(tmp_path):
    platform = RecordingPlatform(tmp_path)
    group_holder = {}

    async def during(app):
        async def work():
            await asyncio.Event().wait()

        group = SupervisedGroup("integration", app.bus)
        group.start(work)
        app.groups["integration"] = group
        group_holder["group"] = group
        await asyncio.sleep(0)

    run_app(platform, during)
    assert group_holder["group"].state is GroupState.STOPPED


def test_check_config_prints_issues_and_returns_one(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CONFLUXIUS_CONFIG_DIR", str(tmp_path))
    monkeypatch.delenv("NOTIFY_SOCKET", raising=False)
    config = tmp_path / "confluxius.yaml"
    config.write_text("logging:\n  ring_buffer_size: 5\n", encoding="utf-8")

    assert main(["--check-config"]) == 1
    assert capsys.readouterr().out.strip() == (
        "confluxius.yaml:2 [logging.ring_buffer_size] The value must be at least 100. "
        "Use a larger value."
    )

    config.write_text("language: en\n", encoding="utf-8")
    assert main(["--check-config"]) == 0


@pytest.fixture(autouse=True)
def restore_logging():
    yield
    from confluxius.logsetup import reset_logging

    reset_logging()


def test_stop_shares_one_deadline_and_continues_after_a_failing_group(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        "lifecycle:\n  stop_timeout_seconds: 1\n", encoding="utf-8"
    )
    stopped = []

    class Broken(SupervisedGroup):
        async def stop(self, timeout):
            raise RuntimeError("boom")

    class Slow(SupervisedGroup):
        async def stop(self, timeout):
            stopped.append((self.name, timeout))
            return True

    async def during(app):
        app.groups["a"] = Slow("a", app.bus)
        app.groups["b"] = Broken("b", app.bus)

    run_app(platform, during)
    assert [name for name, _ in stopped] == ["a"]
    assert stopped[0][1] <= 1


def test_one_deadline_covers_the_whole_stop_sequence(tmp_path, monkeypatch):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        "lifecycle:\n  stop_timeout_seconds: 10\n", encoding="utf-8"
    )
    clock = FakeClock(T0)
    timeouts = {}
    original = SupervisedGroup.stop

    async def recording(self, timeout):
        timeouts[self.name] = timeout
        if self.name == "slow":
            await clock.advance(7)
        return await original(self, timeout)

    monkeypatch.setattr(SupervisedGroup, "stop", recording)

    async def during(app):
        app.groups["slow"] = SupervisedGroup("slow", app.bus)

    run_app(platform, during, clock=clock)
    assert timeouts["slow"] <= 10
    assert timeouts["system"] <= 3.001 and timeouts["loop-monitor"] <= 3.001


def test_secrets_are_read_next_to_the_given_config_file(tmp_path):
    platform = RecordingPlatform(tmp_path)
    other = tmp_path / "elsewhere"
    other.mkdir()
    (other / "confluxius.yaml").write_text("language: en\n", encoding="utf-8")
    (other / "secrets.yaml").write_text("- not a mapping\n", encoding="utf-8")

    async def scenario():
        app = App(platform, config_file=other / "confluxius.yaml", start_web=False)
        events = app.bus.subscribe(Event, name="t")
        task = asyncio.create_task(app.run())
        await asyncio.wait_for(events.get(), 60)
        app.request_stop()
        await asyncio.wait_for(task, 60)
        return app

    app = asyncio.run(scenario())
    assert app.mode is Mode.DIAGNOSE
    assert [i.code for i in app.issues] == ["secrets_not_mapping"]


T0 = datetime(2026, 1, 1, tzinfo=UTC)


def seed(platform):
    """Create a database with one entity and one saved state, as a previous run would."""

    async def scenario():
        db = Database(platform.data_dir / "confluxius.db")
        await db.open(T0)
        try:
            registry = Registry(default_catalog(), MetadataStore(db))
            registry.add_device("sim", "1", name="Sim")
            uid = registry.add_entity(
                device_uid("sim", "1"),
                EntityDescription(
                    point="p",
                    name="P",
                    entity_type=EntityType.SENSOR,
                    measurement_class="power",
                    unit="W",
                ),
            ).uid
            StateStore(db).save(
                [
                    State(
                        entity_uid=uid,
                        value=Decimal("5.0"),
                        measured_at=T0,
                        received_at=T0,
                        quality=Quality.VALID,
                    )
                ]
            )
            return uid
        finally:
            await db.close()

    platform.data_dir.mkdir(parents=True, exist_ok=True)
    return asyncio.run(scenario())


def saved_states(platform):
    conn = sqlite3.connect(platform.data_dir / "confluxius.db")
    try:
        return conn.execute("SELECT entity_uid, value FROM last_states").fetchall()
    finally:
        conn.close()


def test_start_loads_registry_and_restores_states_as_stale(tmp_path):
    platform = RecordingPlatform(tmp_path)
    uid = seed(platform)
    app, code, _, _ = run_app(platform)
    assert code == 0 and app.mode is Mode.NORMAL
    assert app.registry.entity(uid).description.point == "p"
    state = app.states.get(uid)
    assert state.quality is Quality.STALE and Flag.RESTORED in state.flags


def test_stop_saves_the_current_states(tmp_path):
    platform = RecordingPlatform(tmp_path)
    uid = seed(platform)

    async def during(app):
        app.states.update(uid, Decimal("42.5"))

    run_app(platform, during)
    assert saved_states(platform) == [(uid, "42.5")]


def test_states_are_saved_periodically(tmp_path):
    platform = RecordingPlatform(tmp_path)
    uid = seed(platform)
    clock = FakeClock(T0)
    (platform.config_dir / "confluxius.yaml").write_text(
        "storage:\n  state_save_minutes: 1\n", encoding="utf-8"
    )

    async def during(app):
        app.states.update(uid, Decimal("7.25"))
        await clock.advance(61)
        rows = await app.database.call(
            lambda c: c.execute("SELECT value FROM last_states").fetchall()
        )
        assert rows == [("7.25",)]

    run_app(platform, during, clock=clock)


def test_newer_schema_starts_diagnose_mode_and_keeps_the_file(tmp_path):
    platform = RecordingPlatform(tmp_path)
    platform.data_dir.mkdir()
    path = platform.data_dir / "confluxius.db"
    conn = sqlite3.connect(path)
    conn.execute("PRAGMA user_version = 99")
    conn.close()
    before = path.read_bytes()
    app, _, events, _ = run_app(platform)
    assert app.mode is Mode.DIAGNOSE
    assert events[0] == PlatformStarted(mode="diagnose")
    assert path.read_bytes() == before


def test_damaged_database_is_moved_aside_and_the_platform_runs(tmp_path):
    platform = RecordingPlatform(tmp_path)
    platform.data_dir.mkdir()
    (platform.data_dir / "confluxius.db").write_bytes(b"garbage" * 1000)
    app, _, _, logs = run_app(platform)
    assert app.mode is Mode.NORMAL
    assert any(p.name.startswith("confluxius.db.damaged-") for p in platform.data_dir.iterdir())
    assert any("damaged" in r["message"] for r in logs)


def test_configuration_errors_do_not_open_the_database(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text("lifecycle: klingon\n", encoding="utf-8")
    app, _, _, _ = run_app(platform)
    assert app.mode is Mode.DIAGNOSE and app.database is None
    assert not (platform.data_dir / "confluxius.db").exists()


def test_a_failing_save_does_not_stop_the_periodic_saving(tmp_path, monkeypatch):
    platform = RecordingPlatform(tmp_path)
    uid = seed(platform)
    clock = FakeClock(T0)
    (platform.config_dir / "confluxius.yaml").write_text(
        "storage:\n  state_save_minutes: 1\n", encoding="utf-8"
    )
    real_save = StateStore.save
    calls = []

    def flaky(self, states):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")
        real_save(self, states)

    monkeypatch.setattr(StateStore, "save", flaky)

    async def during(app):
        app.states.update(uid, Decimal("1.5"))
        await clock.advance(61)
        await clock.advance(60)
        rows = await app.database.call(
            lambda c: c.execute("SELECT value FROM last_states").fetchall()
        )
        assert rows == [("1.5",)]

    _, _, _, logs = run_app(platform, during, clock=clock)
    assert any("cannot save states: RuntimeError" in r["message"] for r in logs)


def test_a_registry_error_at_load_starts_diagnose_mode_and_closes_the_database(
    tmp_path, monkeypatch
):
    platform = RecordingPlatform(tmp_path)
    seed(platform)

    def broken(self, devices, entities):
        raise RegistryError("duplicate_entity_id")

    monkeypatch.setattr(Registry, "load", broken)
    app, code, events, logs = run_app(platform)
    assert code == 0 and app.mode is Mode.DIAGNOSE and app.database is None
    assert events[0] == PlatformStarted(mode="diagnose")
    assert any("duplicate_entity_id" in r["message"] for r in logs)
    (platform.data_dir / "confluxius.db").unlink()  # fails on Windows while the file is open


def test_a_database_error_at_load_starts_diagnose_mode_and_closes_the_database(
    tmp_path, monkeypatch
):
    platform = RecordingPlatform(tmp_path)
    seed(platform)

    async def broken(self):
        raise sqlite3.DatabaseError("secret-detail")

    monkeypatch.setattr(MetadataStore, "load", broken)
    app, code, events, logs = run_app(platform)
    assert code == 0 and app.mode is Mode.DIAGNOSE and app.database is None
    assert events[0] == PlatformStarted(mode="diagnose")
    messages = " ".join(r["message"] for r in logs)
    assert "DatabaseError" in messages and "secret-detail" not in messages
    (platform.data_dir / "confluxius.db").unlink()


def test_cancellation_while_opening_storage_closes_the_database_and_resets_logging(
    tmp_path, monkeypatch
):
    platform = RecordingPlatform(tmp_path)
    seed(platform)
    closed = []
    real_close = Database.close

    async def close(self, timeout=None):
        closed.append(1)
        return await real_close(self, timeout)

    async def hanging(self):
        await asyncio.Event().wait()

    monkeypatch.setattr(Database, "close", close)
    monkeypatch.setattr(MetadataStore, "load", hanging)

    async def scenario():
        app = App(platform, start_web=False)
        task = asyncio.create_task(app.run())
        await asyncio.sleep(0.3)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(scenario())
    assert closed == [1]
    assert not [h for h in logging.getLogger().handlers if getattr(h, "_confluxius", False)]


def test_restart_restores_the_state_as_stale_and_a_fresh_value_is_valid(tmp_path):
    platform = RecordingPlatform(tmp_path)
    uid = seed(platform)

    async def update(app):
        app.states.update(uid, Decimal("42.5"))

    run_app(platform, update)

    async def check(app):
        state = app.states.get(uid)
        assert state.quality is Quality.STALE and Flag.RESTORED in state.flags
        assert state.value == Decimal("42.5")
        app.states.update(uid, Decimal(43))
        assert app.states.get(uid).quality is Quality.VALID

    run_app(platform, check)


def test_metrics_report_database_size_and_failed_writes(tmp_path):
    platform = RecordingPlatform(tmp_path)

    async def during(app):
        await asyncio.sleep(0.05)

    run_app(platform, during)
    metrics = json.loads((platform.data_dir / "metrics.json").read_text(encoding="utf-8"))
    assert metrics["db_bytes"] > 0
    assert metrics["db_failed_writes"] == 0


def example_plugins():
    return Path(__file__).resolve().parents[2] / "examples" / "plugins"


def test_app_runs_configured_example_plugin(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{example_plugins().as_posix()}']}}\n"
        "integrations:\n  - {id: demo, plugin: example_service, settings: {interval_seconds: 1}}\n",
        encoding="utf-8",
    )
    seen = []

    async def during(app):
        for _ in range(100):
            if any(s.state is InstanceState.RUNNING for s in app.plugins.status()):
                seen.append(True)
                break
            await asyncio.sleep(0.05)

    app, code, _, _ = run_app(platform, during)
    assert code == 0 and app.mode is Mode.NORMAL
    assert seen == [True]
    assert [s.state for s in app.plugins.status()] == [InstanceState.STOPPED]


def test_relative_search_path_resolves_against_the_config_directory(tmp_path):
    platform = RecordingPlatform(tmp_path)
    shutil.copytree(example_plugins(), platform.config_dir / "plugins")
    (platform.config_dir / "confluxius.yaml").write_text(
        "plugins: {search_paths: [plugins]}\n"
        "integrations:\n  - {id: demo, plugin: example_service}\n",
        encoding="utf-8",
    )
    app, _, _, _ = run_app(platform)
    assert "example_service" in [c.manifest.id for c in app.plugins.candidates() if c.accepted]


def test_bad_plugin_settings_keep_normal_mode(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{example_plugins().as_posix()}']}}\n"
        "integrations:\n"
        "  - id: demo\n"
        "    plugin: example_service\n"
        "    settings:\n"
        "      interval_seconds: fast\n",
        encoding="utf-8",
    )
    app, code, _, logs = run_app(platform)
    assert code == 0 and app.mode is Mode.NORMAL
    assert [s.state for s in app.plugins.status()] == [InstanceState.CONFIG_INVALID]
    messages = [r["message"] for r in logs if r["level"] == "ERROR"]
    assert any("confluxius.yaml:6" in m and "interval_seconds" in m for m in messages)
    assert all("fast" not in m for m in messages)


def test_unknown_plugin_makes_a_rejected_instance(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        "integrations:\n  - {id: demo, plugin: nothing_like_it}\n", encoding="utf-8"
    )
    app, _, _, _ = run_app(platform)
    assert app.mode is Mode.NORMAL
    assert [s.state for s in app.plugins.status()] == [InstanceState.REJECTED]


def test_rejected_plugin_problem_is_logged(tmp_path):
    platform = RecordingPlatform(tmp_path)
    broken = platform.config_dir / "plugins" / "broken"
    broken.mkdir(parents=True)
    (broken / "manifest.yaml").write_text("id: [not, text]\n", encoding="utf-8")
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{broken.parent.as_posix()}']}}\n", encoding="utf-8"
    )
    _, _, _, logs = run_app(platform)
    assert any(r["level"] == "ERROR" and r["message"].startswith("plugin:") for r in logs)


def test_duplicate_integration_ids_start_diagnose_mode(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        "integrations:\n  - {id: a, plugin: x}\n  - {id: a, plugin: y}\n", encoding="utf-8"
    )
    app, _, _, logs = run_app(platform)
    assert app.mode is Mode.DIAGNOSE and app.plugins is None
    assert [i.code for i in app.issues] == ["duplicate_id"]
    assert any("confluxius.yaml:3" in r["message"] for r in logs)


def test_diagnose_mode_loads_no_plugins(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text("lifecycle: klingon\n", encoding="utf-8")
    app, _, _, _ = run_app(platform)
    assert app.mode is Mode.DIAGNOSE and app.plugins is None
    assert "plugin-host" not in app.groups


def test_orphaned_plugin_task_exception_text_is_not_logged(tmp_path):
    platform = RecordingPlatform(tmp_path)

    async def during(app):
        async def orphan():
            raise ValueError("password=hunter2")

        asyncio.create_task(orphan())  # nobody keeps or awaits it, like a plugin's own task
        await asyncio.sleep(0.05)
        import gc

        gc.collect()
        await asyncio.sleep(0.05)

    _, code, _, logs = run_app(platform, during)
    assert code == 0
    assert any("never retrieved" in r["message"] for r in logs)
    assert "hunter2" not in repr(logs)


def test_plugins_are_stopped_by_a_deadline_that_reserves_time_for_the_rest(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        "lifecycle: {stop_timeout_seconds: 8}\n", encoding="utf-8"
    )
    seen = []

    async def during(app):
        original = app.plugins.stop

        async def recording(deadline):
            seen.append(deadline - app.clock.monotonic())
            await original(deadline)

        app.plugins.stop = recording

    run_app(platform, during)
    assert len(seen) == 1
    assert 5.5 < seen[0] <= 6.0  # window 8 s, reserve min(5, 8 / 4) = 2 s


def test_unexpected_error_while_preparing_plugins_falls_back_to_diagnose(tmp_path, monkeypatch):
    platform = RecordingPlatform(tmp_path)

    def explode(*args, **kwargs):
        raise RecursionError

    monkeypatch.setattr("confluxius.app.load_plugins", explode)
    app, code, _, logs = run_app(platform)
    assert code == 0
    assert app.mode is Mode.DIAGNOSE and app.plugins is None and app.database is None
    assert any("RecursionError" in r["message"] for r in logs)


def test_deeply_nested_profile_does_not_stop_the_platform(tmp_path):
    from plugin_factory import make_plugin

    platform = RecordingPlatform(tmp_path)
    root = platform.config_dir / "plugins"
    make_plugin(
        root,
        "example_protocol",
        kind="protocol",
        manifest_changes={"provides_adapters": ["loopback"]},
    )
    make_plugin(root, "dev", kind="device")
    (root / "dev" / "profiles").mkdir()
    (root / "dev" / "profiles" / "deep.yaml").write_text(
        "points: " + "[" * 5000 + "]" * 5000 + "\n", encoding="utf-8"
    )
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{root.as_posix()}']}}\n", encoding="utf-8"
    )
    app, code, _, logs = run_app(platform)
    assert code == 0 and app.mode is Mode.NORMAL
    assert any("deep.yaml" in r["message"] for r in logs)


# --- status API wiring ---------------------------------------------------------------------


def web_config(platform, port, extra=""):
    (platform.config_dir / "confluxius.yaml").write_text(
        f"web:\n  port: {port}\n{extra}", encoding="utf-8"
    )


def test_status_api_runs_in_normal_mode(tmp_path):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    web_config(platform, port)

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        status, body = await raw_get(port, "/api/v1/health")
        assert status == 200
        data = json.loads(body)
        assert data["mode"] == "normal" and data["status"] == "ok"
        assert data["groups"]["web"] == "running"
        assert {"loop-monitor", "system", "state"} <= set(data["groups"])

    _, code, _, _ = run_app(platform, during, start_web=True)
    assert code == 0


def test_status_api_runs_in_diagnose_mode_and_shows_the_issue(tmp_path, monkeypatch):
    # An invalid file falls back to the defaults (D9), so the test moves the default port.
    port = free_port()
    defaults = default_settings()
    defaults["web"]["port"] = port
    monkeypatch.setattr("confluxius.app.default_settings", lambda: copy.deepcopy(defaults))
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text("lifecycle: klingon\n", encoding="utf-8")

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        status, body = await raw_get(port, "/api/v1/health")
        assert status == 200
        data = json.loads(body)
        assert data["mode"] == "diagnose" and data["status"] == "diagnose"
        assert data["groups"]["state"] == "idle"
        problem = data["config_problems"][0]
        assert problem["code"] == "wrong_type"
        assert problem["path"] == ["lifecycle"]
        assert problem["line"] == 1

    _, code, _, _ = run_app(platform, during, start_web=True)
    assert code == 0


def test_port_in_use_fails_only_the_web_group(tmp_path):
    platform = RecordingPlatform(tmp_path)
    with socket.socket() as blocker:
        blocker.bind(("127.0.0.1", 0))
        blocker.listen()
        web_config(platform, blocker.getsockname()[1])

        async def during(app):
            await wait_until(lambda: app.groups["web"].state is GroupState.FAILED)
            assert app.mode is Mode.NORMAL

        _, code, _, log_records = run_app(platform, during, start_web=True)
    assert code == 0
    assert any("web server cannot listen" in r["message"] for r in log_records)
    # uvicorn logs the OS error text of the bind failure; none of it may reach our handlers
    assert not any(str(r.get("logger", "")).startswith("uvicorn") for r in log_records)
    assert not any("Errno" in r["message"] for r in log_records)


def test_open_stream_does_not_delay_stop(tmp_path):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    web_config(platform, port, "lifecycle:\n  stop_timeout_seconds: 5\n")

    async def read_until(reader, marker):
        data = b""
        while marker not in data:
            chunk = await asyncio.wait_for(reader.read(4096), 5)
            assert chunk, data
            data += chunk

    async def scenario():
        app = App(platform, start_web=True)
        events = app.bus.subscribe(Event, name="test")
        task = asyncio.create_task(app.run())
        writer = None
        try:
            await asyncio.wait_for(events.get(), 60)
            await wait_until(lambda: app.web is not None and app.web.started)
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(f"GET /api/v1/events HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode())
            await writer.drain()
            await read_until(reader, b"event: snapshot")
            begin = time.monotonic()
            app.request_stop()
            await read_until(reader, b"event: stopping")
            assert await asyncio.wait_for(task, 60) == 0
            assert time.monotonic() - begin < 4
            assert not any(
                "web server did not stop" in r["message"] for r in app.log_ring.records()
            )
        finally:
            if writer is not None:
                writer.close()
            if not task.done():
                app.request_stop()
                await asyncio.wait_for(task, 60)

    asyncio.run(scenario())
    # the server shut down instead of being cancelled: nobody listens any more
    with socket.socket() as probe:
        probe.settimeout(5)  # Windows retries a refused connect for about 2 s
        with pytest.raises(ConnectionRefusedError):
            probe.connect(("127.0.0.1", port))


def test_web_server_that_ignores_the_exit_request_is_cancelled(tmp_path, monkeypatch):
    from confluxius.web.server import WebServer

    monkeypatch.setattr(WebServer, "request_exit", lambda self: None)
    platform = RecordingPlatform(tmp_path)
    web_config(platform, free_port(), "lifecycle:\n  stop_timeout_seconds: 5\n")
    begin = []

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        begin.append(time.monotonic())

    app, code, _, log_records = run_app(platform, during, start_web=True)

    assert code == 0
    assert time.monotonic() - begin[0] < 4  # budget 0.5 s, then cancel, then the rest
    assert app.groups["web"].state is GroupState.STOPPED
    assert any("web server did not stop" in r["message"] for r in log_records)
    # the rest of the stop sequence ran
    assert platform.calls[-1] == "stopping"
    assert all(g.state is GroupState.STOPPED for g in app.core_groups.values())


def test_web_setup_failure_is_logged_and_the_app_keeps_running(tmp_path, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("hidden-value")

    monkeypatch.setattr("confluxius.web.api.create_app", broken)
    platform = RecordingPlatform(tmp_path)
    web_config(platform, free_port())

    async def during(app):
        assert app.mode is Mode.NORMAL

    app, code, _, log_records = run_app(platform, during, start_web=True)

    assert code == 0
    assert app.web is None and "web" not in app.groups
    messages = [r["message"] for r in log_records]
    assert "cannot set up the status API: RuntimeError" in messages
    assert not any("hidden-value" in m for m in messages)


def test_max_streams_reaches_the_stream_limiter(tmp_path):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    web_config(platform, port, "  max_streams: 1\n")

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        request = f"GET /api/v1/events HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode()
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        try:
            writer.write(request)
            await writer.drain()
            first = b""
            while b"event: snapshot" not in first:
                chunk = await asyncio.wait_for(reader.read(4096), 5)
                assert chunk
                first += chunk
            status, body = await raw_get(port, "/api/v1/events")
            assert status == 503
            assert json.loads(body)["error"]["code"] == "too_many_streams"
        finally:
            writer.close()

    _, code, _, _ = run_app(platform, during, start_web=True)
    assert code == 0


def test_core_group_failure_degrades_health(tmp_path, monkeypatch):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    web_config(platform, port)
    fail = asyncio.Event()

    async def breaking(self):
        await fail.wait()
        raise RuntimeError("hidden-value")

    monkeypatch.setattr(StateManager, "run", breaking)

    async def during(app):
        await wait_until(lambda: app.web is not None and app.web.started)
        fail.set()
        await wait_until(lambda: app.core_groups["state"].state is GroupState.FAILED)
        status, body = await raw_get(port, "/api/v1/health")
        data = json.loads(body)
        assert status == 200
        assert data["status"] == "degraded" and data["groups"]["state"] == "failed"
        assert "state" not in app.groups

    _, code, _, _ = run_app(platform, during, start_web=True)
    assert code == 0


def test_importing_the_app_does_not_load_the_web_stack():
    code = (
        "import sys, confluxius.app, confluxius.status, confluxius.web, "
        "confluxius.web.serialize, confluxius.web.provider; "
        "print(any(m in sys.modules for m in ('starlette', 'uvicorn')))"
    )
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert out.stdout.strip() == "False"


def test_web_disabled_starts_no_server(tmp_path):
    platform = RecordingPlatform(tmp_path)
    web_config(platform, free_port(), "  enabled: false\n")
    app, code, _, _ = run_app(platform, start_web=True)
    assert code == 0 and app.web is None and "web" not in app.groups


def test_web_stop_budget_has_a_floor_a_cap_and_stays_below_half_the_window():
    from confluxius.app import web_stop_budget

    assert [web_stop_budget(w) for w in (1, 5, 10, 30)] == [0.5, 0.5, 1.0, 2.0]


def bus_config(
    platform,
    port,
    *,
    adapter="modbus_rtu",
    plugins_extra="",
    settings="start: 10, count: 10, blocks: 2, interval_seconds: 0.2",
):
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{example_plugins().as_posix()}']{plugins_extra}}}\n"
        "resources:\n"
        f"  - {{id: gw, kind: tcp, host: 127.0.0.1, port: {port}, adapter: {adapter},"
        " response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        f"  - {{id: load, plugin: bus_load, settings: {{{settings}}},"
        " connection: {resource: gw, address: 1}}\n",
        encoding="utf-8",
    )


def run_bus_app(platform, port, slaves, during, stop_wait=10.0):
    """Start a TCP simulator and the app, run `during`, stop; return (app, code, stop seconds)."""

    async def scenario():
        server = await serve_tcp(slaves, "127.0.0.1", port, rtu=True)
        # no web interface: its fixed port is taken when another test or an instance runs, and
        # the failure names the address in the log
        app = App(platform, start_web=False)
        events = app.bus.subscribe(Event, name="test")
        task = asyncio.create_task(app.run())
        try:
            await asyncio.wait_for(events.get(), 60)
            await during(app)
            begin = time.monotonic()
            app.request_stop()
            code = await asyncio.wait_for(task, stop_wait)  # the stop wait of the test
            return app, code, time.monotonic() - begin
        finally:
            if not task.done():
                app.request_stop()
                await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    return asyncio.run(scenario())


def block_value(app, point="block_1"):
    state = app.states.get(entity_uid("bus_load", "bus_load", point))
    return None if state is None else state.value


def test_bus_load_reads_from_a_tcp_simulator(tmp_path):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    bus_config(platform, port)
    slaves = [ModbusSlave(1, holding={i: i for i in range(200)})]

    async def during(app):
        # block 1 reads from register `start` = 10, where the value equals the address
        await wait_until(lambda: block_value(app) == Decimal(10))  # at most 5 s
        assert app.resources.info()[0].transactions > 0

    app, code, _ = run_bus_app(platform, port, slaves, during)
    assert code == 0 and app.mode is Mode.NORMAL


def test_stop_during_bus_traffic_returns_zero(tmp_path):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    bus_config(platform, port, settings="count: 10, blocks: 2, interval_seconds: 0.1")
    slaves = [ModbusSlave(1, holding={i: i for i in range(200)}, faults=Faults(delay=3.0))]

    async def during(app):
        await asyncio.sleep(0.5)  # a transaction is waiting for its (delayed) answer

    # stop_timeout_seconds defaults to 20; the test allows the stop 25 s
    _, code, seconds = run_bus_app(platform, port, slaves, during, stop_wait=25.0)
    assert code == 0 and seconds < 20


def test_resources_close_leaves_half_the_reserve_to_the_storage(tmp_path, monkeypatch):
    from confluxius.core.resources import ResourceManager

    platform = RecordingPlatform(tmp_path)
    port = free_port()
    bus_config(platform, port)
    seen = []
    original = ResourceManager.close

    async def spy(self, deadline):
        seen.append(deadline - time.monotonic())
        await original(self, deadline)

    monkeypatch.setattr(ResourceManager, "close", spy)
    run_bus_app(platform, port, [ModbusSlave(1, holding={i: i for i in range(200)})], _idle)
    # window 20 s, reserve min(5, 0.25 * 20) = 5 s: the manager must stop 2.5 s before the end
    assert len(seen) == 1 and seen[0] <= 17.5 + 0.2


async def _idle(app):
    await asyncio.sleep(0.2)


def test_unknown_adapter_leaves_the_integration_without_connection(tmp_path):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    bus_config(platform, port, adapter="nope", plugins_extra=", retry_attempts: 1")

    async def during(app):
        await wait_until(
            lambda: any(s.state is InstanceState.FAILED for s in app.plugins.status()),
            timeout=10.0,
        )

    app, code, _ = run_bus_app(platform, port, [ModbusSlave(1)], during)
    messages = " ".join(r["message"] for r in app.log_ring.records())
    assert "adapter nope is not available" in messages
    assert "no usable connection (adapter_unavailable)" in messages
    assert code == 0


def test_metrics_report_bus_transactions(tmp_path, monkeypatch):
    monkeypatch.setattr("confluxius.app.METRICS_INTERVAL", 0.2)  # the file is rewritten this often
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    bus_config(platform, port)
    seen = []

    def metrics():
        try:
            return json.loads((platform.data_dir / "metrics.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    async def during(app):
        await wait_until(lambda: metrics().get("bus_transactions", 0) > 0)
        seen.append(metrics())

    run_bus_app(platform, port, [ModbusSlave(1, holding={i: i for i in range(200)})], during)
    assert seen[0]["bus_transactions"] > 0
    assert seen[0]["resources"][0]["id"] == "gw" and seen[0]["resources"][0]["status"] == "open"


def test_adapter_not_named_in_the_manifest_leaves_the_integration_without_connection(tmp_path):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    bus_config(platform, port)
    config = platform.config_dir / "confluxius.yaml"
    config.write_text(
        config.read_text(encoding="utf-8").replace("plugin: bus_load", "plugin: example_service"),
        encoding="utf-8",
    )

    async def during(app):
        await wait_until(lambda: any(s.instance_id == "load" for s in app.plugins.status()))

    app, code, _ = run_bus_app(platform, port, [ModbusSlave(1)], during)
    messages = " ".join(r["message"] for r in app.log_ring.records())
    assert "no usable connection (adapter_mismatch)" in messages
    assert code == 0


def test_unreachable_gateway_fails_the_resource_and_the_stop_stays_prompt(tmp_path):
    platform = RecordingPlatform(tmp_path)
    bus_config(platform, free_port())  # nothing listens there

    async def during(app):
        await wait_until(lambda: app.resources.info()[0].status == "failed")
        await asyncio.sleep(0.3)  # the plugin meets resource_unavailable

    app, code, seconds = run_bus_app(platform, free_port(), [ModbusSlave(1)], during)
    messages = " ".join(r["message"] for r in app.log_ring.records())
    assert "resource gw cannot be opened" in messages
    assert "127.0.0.1" not in messages
    assert code == 0 and seconds < 10


def test_mqtt_resource_without_broker_adapter_is_rejected(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        "resources:\n  - {id: mq, kind: mqtt, host: 127.0.0.1, adapter: modbus_rtu}\n",
        encoding="utf-8",
    )
    _app, code, _, records = run_app(platform)
    messages = " ".join(r["message"] for r in records)
    assert "resource mq rejected: adapter_unavailable" in messages
    assert "127.0.0.1" not in messages
    assert code == 0


def test_generated_client_id_has_23_lowercase_alphanumerics_and_stays():
    import dataclasses
    import re

    from confluxius.app import broker_factory
    from confluxius.core.resources import ResourceKind, ResourceSpec
    from confluxius.core.session import SessionLimits
    from confluxius.plugin_api import BrokerSettings

    seen: list[BrokerSettings] = []

    class Adapter:
        def broker(self, name, settings):
            seen.append(settings)

    limits = SessionLimits(
        response_timeout=1.0, frame_gap=0.0, max_requests=1, contiguous_max_requests=1
    )
    spec = ResourceSpec(id="m", kind=ResourceKind.MQTT, adapter="mqtt", limits=limits, keepalive=30)
    factory = broker_factory(Adapter(), "mqtt", spec)
    factory()
    factory()
    assert seen[0].client_id == seen[1].client_id
    assert re.fullmatch("confluxius[0-9a-z]{13}", seen[0].client_id)
    assert seen[0].keepalive == 30
    other = broker_factory(Adapter(), "mqtt", spec)
    other()
    assert seen[2].client_id != seen[0].client_id
    named = broker_factory(Adapter(), "mqtt", dataclasses.replace(spec, client_id="me"))
    named()
    assert seen[3].client_id == "me"


def _profile_config(platform, integration):
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{example_plugins().as_posix()}']}}\n"
        "resources:\n"
        "  - {id: bus1, kind: tcp, host: 127.0.0.1, port: 59999, adapter: modbus_tcp}\n"
        "integrations:\n"
        "  - {id: demo, plugin: example_service, settings: {interval_seconds: 1}}\n"
        "  - {id: dev, plugin: example_device, settings: {serial: sn1},"
        f" connection: {{resource: bus1, address: 1}}, "
        f"{integration}}}\n",
        encoding="utf-8",
    )


@pytest.mark.parametrize(
    ("integration", "code"),
    [
        ("profile: nope", "profile_unknown"),
        ("profile: ex_1000, variant: http", "variant_needs_reader"),
        ("profile: ex_1000", "profile_without_variant"),
    ],
)
def test_profile_findings_invalidate_only_that_instance(tmp_path, integration, code):
    platform = RecordingPlatform(tmp_path)
    _profile_config(platform, integration)
    app, _, _, logs = run_app(platform)
    assert app.mode is Mode.NORMAL
    states = {s.instance_id: s for s in app.plugins.status()}
    assert states["dev"].state is InstanceState.CONFIG_INVALID
    assert [i.code for i in states["dev"].entry_issues] == [code]
    assert states["demo"].state is not InstanceState.CONFIG_INVALID
    messages = [r["message"] for r in logs if r["level"] == "ERROR"]
    assert any("integration dev:" in m and "confluxius.yaml" in m for m in messages)


def test_a_variant_the_adapter_can_read_is_accepted(tmp_path):
    platform = RecordingPlatform(tmp_path)
    _profile_config(platform, "profile: ex_1000, variant: modbus")
    app, _, _, _ = run_app(platform)
    states = {s.instance_id: s for s in app.plugins.status()}
    assert states["dev"].entry_issues == ()
    assert states["dev"].state is not InstanceState.CONFIG_INVALID


def test_broker_factory_sets_the_will_from_the_status():
    import dataclasses

    from confluxius.app import broker_factory
    from confluxius.core.resources import ResourceKind, ResourceSpec
    from confluxius.core.session import SessionLimits
    from confluxius.plugin_api import Message

    seen = []

    class Adapter:
        def broker(self, name, settings):
            seen.append(settings)

    limits = SessionLimits(
        response_timeout=1.0, frame_gap=0.0, max_requests=1, contiguous_max_requests=1
    )
    spec = ResourceSpec(id="m", kind=ResourceKind.MQTT, adapter="mqtt", limits=limits)
    broker_factory(Adapter(), "mqtt", spec)()
    with_status = dataclasses.replace(spec, status=("x/status", "on", "off"))
    broker_factory(Adapter(), "mqtt", with_status)()
    assert seen[0].will is None
    assert seen[1].will == Message("x/status", b"off", 1, True)


def test_stopping_while_an_instance_sets_up_is_no_unexpected_error(tmp_path, caplog):
    platform = RecordingPlatform(tmp_path)
    _profile_config(platform, "profile: ex_1000, variant: modbus")
    with caplog.at_level(logging.WARNING):
        run_app(platform)
    assert "unexpected" not in caplog.text


def test_a_configured_role_reaches_the_registry_and_the_status(tmp_path):
    from confluxius.status import AppStatus

    platform = RecordingPlatform(tmp_path)
    _profile_config(
        platform, "profile: ex_1000, variant: modbus, entities: {ac_power: {role: none}}"
    )
    seen = {}

    async def during(app):
        for _ in range(100):
            found = [e for e in app.registry.entities() if e.description.point == "ac_power"]
            if found:
                break
            await asyncio.sleep(0.01)
        (record,) = found
        seen["role"] = record.description.role
        seen["source"] = AppStatus(app).role_source(record)

    run_app(platform, during)
    assert seen == {"role": "none", "source": "config"}
