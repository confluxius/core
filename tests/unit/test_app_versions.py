import asyncio
import json
import logging
from datetime import UTC, datetime

import pytest

from confluxius.__main__ import main
from confluxius.app import App, Mode
from confluxius.config.versions import ActiveSource, active_version
from confluxius.core.draftload import SchedulerLoadEstimator
from confluxius.storage import config_versions as store
from confluxius.storage.config_backup import Backup, write_backup
from confluxius.storage.config_versions import CONFIG_DB, CONFIG_MIGRATIONS, read_active
from confluxius.storage.database import Database
from tests.unit.test_app import RecordingPlatform, run_app

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
T = "2026-11-21T12:00:00Z"
YAML_A = "integrations:\n  - {id: a, plugin: x}\n"


def content(identifier):
    return {"integrations": [{"id": identifier, "plugin": "y"}]}


@pytest.fixture(autouse=True)
def restore_logging():
    yield
    from confluxius.logsetup import reset_logging

    reset_logging()


def platform_with(tmp_path, yaml=YAML_A):
    platform = RecordingPlatform(tmp_path)
    platform.data_dir.mkdir()
    (platform.config_dir / "confluxius.yaml").write_text(yaml, encoding="utf-8")
    return platform


def write_versions(data_dir, active, *, filler=0, backup=True):
    """A config.db whose last revision `active` is active; with `filler` large drafts before."""
    text = json.dumps(content("b"))

    def work(conn):
        for _ in range(filler):
            store.insert_version(
                conn,
                base_revision=None,
                created_at=T,
                origin="test",
                comment="",
                content=json.dumps({"x": "y" * 20000}),
                findings="{}",
            )
        revision = None
        while revision is None or revision < active:
            revision = store.insert_version(
                conn,
                base_revision=None,
                created_at=T,
                origin="test",
                comment="",
                content=text,
                findings="{}",
            )
        store.make_active(conn, active, T)

    async def scenario():
        db = Database(data_dir / CONFIG_DB, migrations=CONFIG_MIGRATIONS)
        await db.open(NOW)
        try:
            await db.call(work)
        finally:
            await db.close()

    asyncio.run(scenario())
    if backup:
        write_backup(data_dir, Backup(active, T, text))


def opened(app, body=None):
    """read_config, open the storage, run body, close the storage."""

    async def scenario():
        app.read_config()
        app.mode = Mode.NORMAL
        await app._open_storage()
        try:
            if body is not None:
                return await body(app)
        finally:
            await app._close_storage(app.clock.monotonic() + 5)

    return asyncio.run(scenario())


def ids(app):
    return [entry["id"] for entry in app.settings["integrations"]]


def test_start_with_an_active_version_uses_both_sources(tmp_path):
    platform = platform_with(tmp_path)
    write_versions(platform.data_dir, 1)
    app = App(platform, start_web=False)
    assert app.read_config().ok
    assert ids(app) == ["a", "b"]
    assert app.loaded_revision == 1


def test_start_without_config_db_is_unchanged(tmp_path, caplog):
    platform = platform_with(tmp_path)
    app = App(platform, start_web=False)
    assert app.read_config().ok
    assert app.loaded_revision is None
    assert "config_versions" not in caplog.text
    assert list(platform.data_dir.iterdir()) == []
    assert active_version(platform.data_dir) == ActiveSource(None, "none", None)


def test_same_id_in_yaml_starts_diagnose(tmp_path):
    platform = platform_with(tmp_path, yaml="integrations:\n  - {id: b, plugin: x}\n")
    write_versions(platform.data_dir, 1)
    app, code, _, records = run_app(platform)
    assert code == 0
    assert app.mode is Mode.DIAGNOSE
    text = json.dumps(records, default=str)
    assert "version 1" in text
    assert app.issues[0].code == "id_in_yaml_and_version"
    assert app.config_versions is None
    assert read_active(platform.data_dir / CONFIG_DB).revision == 1


def test_damaged_config_db_starts_from_the_backup(tmp_path, caplog):
    platform = platform_with(tmp_path)
    write_versions(platform.data_dir, 3)
    (platform.data_dir / CONFIG_DB).write_bytes(bytes(range(256)) * 64)
    app = App(platform, start_web=False)

    async def body(app):
        return app.config_versions.active_revision

    assert opened(app, body) == 3
    assert app.loaded_revision == 3
    assert ids(app) == ["a", "b"]
    assert "config_versions_from_backup" in caplog.text
    assert "config_versions_restored" in caplog.text
    assert any(p.name.startswith(CONFIG_DB + ".") for p in platform.data_dir.iterdir())


def test_damaged_config_db_without_backup(tmp_path, caplog):
    platform = platform_with(tmp_path)
    (platform.data_dir / CONFIG_DB).write_bytes(bytes(range(256)) * 64)
    app = App(platform, start_web=False)
    assert app.read_config().ok
    assert ids(app) == ["a"]
    assert app.loaded_revision is None
    assert "config_versions_lost" in caplog.text


def test_missing_config_db_with_backup(tmp_path, caplog):
    platform = platform_with(tmp_path)
    write_versions(platform.data_dir, 3)
    (platform.data_dir / CONFIG_DB).unlink()
    app = App(platform, start_web=False)

    async def body(app):
        return app.config_versions.active_revision, app.config_versions.restart_required

    assert opened(app, body) == (3, False)
    assert app.loaded_revision == 3
    assert "config_versions_from_backup" in caplog.text


def test_healthy_config_db_without_active_row_ignores_backups(tmp_path):
    platform = platform_with(tmp_path)
    write_backup(platform.data_dir, Backup(5, T, json.dumps(content("b"))))

    async def scenario():
        db = Database(platform.data_dir / CONFIG_DB, migrations=CONFIG_MIGRATIONS)
        await db.open(NOW)
        await db.call(
            lambda conn: store.insert_version(
                conn,
                base_revision=None,
                created_at=T,
                origin="test",
                comment="",
                content="{}",
                findings="{}",
            )
        )
        await db.close()

    asyncio.run(scenario())
    assert active_version(platform.data_dir).source == "none"


def test_damage_found_only_when_opening(tmp_path, caplog):
    caplog.set_level(logging.INFO)
    platform = platform_with(tmp_path)
    write_versions(platform.data_dir, 3, filler=2)
    app = App(platform, start_web=False)
    assert app.read_config().ok
    assert app.loaded_revision == 3
    path = platform.data_dir / CONFIG_DB
    data = bytearray(path.read_bytes())
    data[4096 * 4 : 4096 * 8] = b"\xa5" * (4096 * 4)
    path.write_bytes(bytes(data))
    assert read_active(path).revision == 3  # the read-only query still gets through

    async def body(app):
        app.loaded_revision = 3
        return app.config_versions.active_revision

    async def scenario():
        app.mode = Mode.NORMAL
        await app._open_storage()
        try:
            return await body(app)
        finally:
            await app._close_storage(app.clock.monotonic() + 5)

    assert asyncio.run(scenario()) == 3
    assert "config_versions_restored" in caplog.text
    assert ids(app) == ["a", "b"]


def test_damaged_history_db_leaves_the_configuration(tmp_path, caplog):
    platform = platform_with(tmp_path)
    write_versions(platform.data_dir, 2)
    (platform.data_dir / "confluxius.db").write_bytes(bytes(range(256)) * 64)
    app = App(platform, start_web=False)

    async def body(app):
        return app.config_versions.active_revision

    assert opened(app, body) == 2
    assert app.loaded_revision == 2
    assert "config_versions_" not in caplog.text


def test_config_db_is_closed_with_the_storage(tmp_path):
    platform = platform_with(tmp_path)
    write_versions(platform.data_dir, 1)
    app = App(platform, start_web=False)
    opened(app)
    (platform.data_dir / CONFIG_DB).rename(platform.data_dir / "moved.db")  # not held open


def test_check_config_reads_the_active_version(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CONFLUXIUS_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("CONFLUXIUS_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.delenv("NOTIFY_SOCKET", raising=False)
    platform = platform_with(tmp_path, yaml="integrations:\n  - {id: b, plugin: x}\n")
    write_versions(platform.data_dir, 1)
    assert main(["--check-config"]) == 1
    out = capsys.readouterr().out
    assert out.splitlines()[0] == "version 1 active"
    assert "version 1" in out.splitlines()[1]

    (platform.config_dir / "confluxius.yaml").write_text(YAML_A, encoding="utf-8")
    (platform.data_dir / CONFIG_DB).unlink()
    assert main(["--check-config"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "version 1 from backup"


def test_estimator_is_wired(tmp_path):
    platform = platform_with(tmp_path)

    async def during(app):
        versions = app.config_versions
        assert versions is not None
        assert isinstance(versions._estimator, SchedulerLoadEstimator)
        saved = await versions.save_draft(content("neu"), None, origin="test")
        result = await versions.activate(saved.revision, None)
        # judged by the scheduler's estimator: an integration without devices is unknown
        assert result.load_unknown == ("a", "neu")

    _, code, _, _ = run_app(platform, during=during)
    assert code == 0


def test_zero_byte_config_db_starts_from_the_backup(tmp_path, caplog):
    platform = platform_with(tmp_path)
    write_versions(platform.data_dir, 7)
    (platform.data_dir / CONFIG_DB).write_bytes(b"")
    assert active_version(platform.data_dir).source == "backup"
    app = App(platform, start_web=False)

    async def body(app):
        return app.config_versions.active_revision

    assert opened(app, body) == 7
    assert app.loaded_revision == 7
    assert "config_versions_restored" in caplog.text


def test_backup_message_reaches_the_configured_log(tmp_path):
    platform = platform_with(tmp_path)
    write_versions(platform.data_dir, 3)
    (platform.data_dir / CONFIG_DB).unlink()
    _, code, _, records = run_app(platform)
    assert code == 0
    assert "config_versions_from_backup" in json.dumps(records, default=str)


def test_a_start_from_the_backup_starts_with_control_off(tmp_path, caplog):
    platform = platform_with(tmp_path)
    body = {
        "control": {"enabled": True, "active": True},
        "integrations": [
            {
                "id": "b",
                "plugin": "y",
                "devices": {"d": {"outputs": {"relay_0": {"allowed": True, "attached": "other"}}}},
            }
        ],
    }
    write_backup(platform.data_dir, Backup(4, T, json.dumps(body)))
    app = App(platform, start_web=False)

    assert app.read_config().ok

    assert app.loaded_revision == 4
    assert app.control.summary() == {"active": False, "allowed_outputs": 0, "locked_outputs": 0}
    assert "control_off_from_backup" in caplog.text
