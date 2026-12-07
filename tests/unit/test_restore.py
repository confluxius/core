import errno
import hashlib
import json
import os
import sqlite3
from datetime import UTC, datetime
from pathlib import Path

import pytest
import test_backup
from test_app import T0, RecordingPlatform, run_app
from test_app_closings import LATER, first_check, seed_day
from test_app_statistics import seed_balance

from confluxius.core.clock import FakeClock
from confluxius.status import AppStatus
from confluxius.storage import restore as storage_restore
from confluxius.storage.backup import MANIFEST, BackupError, create_backup
from confluxius.storage.restore import (
    KNOWN_SCHEMAS,
    platform_running,
    restore_backup,
    verify_backup,
)

dirs = test_backup.dirs
NOW = datetime(2026, 11, 22, 4, 0, tzinfo=UTC)


def fill(data):
    conn = sqlite3.connect(data / "confluxius.db", isolation_level=None)
    conn.execute(
        "INSERT INTO statistics (entity_uid, period_seconds, period_start, utc_offset_seconds)"
        " VALUES ('e1', 3600, 0, 0), ('e2', 3600, 3600, 0)"
    )
    conn.close()
    conn = sqlite3.connect(data / "closings.db", isolation_level=None)
    conn.execute(
        "INSERT INTO closings VALUES ('2026-11-20', 1, 't', 'closed', 'UTC', 0, 1, '{}', 'c')"
    )
    conn.close()
    conn = sqlite3.connect(data / "series.db", isolation_level=None)
    conn.execute("INSERT INTO series_versions VALUES ('a/x', 1, 't', 900, 'ct', 0, NULL, NULL)")
    conn.close()
    conn = sqlite3.connect(data / "commands.db", isolation_level=None)
    conn.execute(
        "INSERT INTO commands (id, entity_id, setpoint, origin, state, reason, created_at,"
        " updated_at) VALUES (1, 'number.x', '5', 'user', 'rejected', 'out_of_range', 't', 't')"
    )
    conn.close()


def rows(data, db, table):
    conn = sqlite3.connect(data / db)
    try:
        return conn.execute(f"SELECT * FROM {table} ORDER BY 1, 2").fetchall()
    finally:
        conn.close()


def make_backup(dirs):
    data, config, target = dirs
    fill(data)
    return create_backup(data, config, target, now=NOW, version="0.1.0")


def restore(source, tmp_path, *, name="restored", **kwargs):
    data, config = tmp_path / name / "data", tmp_path / name / "config"
    data.mkdir(parents=True, exist_ok=True)
    config.mkdir(parents=True, exist_ok=True)
    kwargs.setdefault("now", NOW)
    kwargs.setdefault("known_schemas", KNOWN_SCHEMAS)
    return data, config, restore_backup(source, data, config, **kwargs)


def test_a_restore_round_trips_all_rows(dirs, tmp_path):
    result = make_backup(dirs)

    data, _, done = restore(result.path, tmp_path)

    assert sorted(done.restored) == [
        "auth.db",
        "closings.db",
        "commands.db",
        "config.db",
        "confluxius.db",
        "series.db",
    ]
    assert rows(data, "series.db", "series_versions") == rows(
        dirs[0], "series.db", "series_versions"
    )
    assert rows(data, "confluxius.db", "statistics") == rows(dirs[0], "confluxius.db", "statistics")
    assert rows(data, "closings.db", "closings") == rows(dirs[0], "closings.db", "closings")
    assert rows(data, "config.db", "config_versions") == []
    assert (data / "config-backup" / "rev-000001.json").exists()


def test_a_restore_round_trips_the_command_log(dirs, tmp_path):
    result = make_backup(dirs)

    data, _, _ = restore(result.path, tmp_path)

    assert rows(data, "commands.db", "commands") == rows(dirs[0], "commands.db", "commands")
    assert len(rows(data, "commands.db", "commands")) == 1


def test_an_older_backup_without_commands_db_moves_the_existing_one_aside(dirs, tmp_path):
    data, config, target = dirs
    for suffix in ("", "-wal", "-shm"):
        (data / f"commands.db{suffix}").unlink(missing_ok=True)
    result = create_backup(data, config, target, now=NOW, version="0.1.0")
    live = tmp_path / "older" / "data"
    live.mkdir(parents=True)
    (live / "commands.db").write_bytes(b"newer log")

    _, _, done = restore(result.path, tmp_path, name="older")

    assert not (live / "commands.db").exists()  # starts without a command history
    assert done.moved_to is not None
    assert (done.moved_to / "commands.db").read_bytes() == b"newer log"


def test_existing_files_are_moved_aside_not_deleted(dirs, tmp_path):
    result = make_backup(dirs)
    data = tmp_path / "second" / "data"
    data.mkdir(parents=True)
    (data / "confluxius.db").write_bytes(b"old")

    _, _, done = restore(result.path, tmp_path, name="second")

    assert done.moved_to is not None and done.moved_to.parent == data
    assert done.moved_to.name.startswith("before-restore-")
    assert (done.moved_to / "confluxius.db").read_bytes() == b"old"
    assert rows(data, "confluxius.db", "statistics")


def test_restore_into_an_empty_data_dir_moves_nothing(dirs, tmp_path):
    result = make_backup(dirs)

    _, _, done = restore(result.path, tmp_path)

    assert done.moved_to is None


def test_a_changed_file_is_refused_before_anything_is_touched(dirs, tmp_path):
    result = make_backup(dirs)
    path = result.path / "confluxius.db"
    content = bytearray(path.read_bytes())
    content[-1] ^= 0xFF
    path.write_bytes(bytes(content))
    data = tmp_path / "third" / "data"
    data.mkdir(parents=True)
    (data / "confluxius.db").write_bytes(b"keep me")

    with pytest.raises(BackupError) as caught:
        restore(result.path, tmp_path, name="third")

    assert str(caught.value).startswith("checksum_mismatch")
    assert [p.name for p in data.iterdir()] == ["confluxius.db"]
    assert (data / "confluxius.db").read_bytes() == b"keep me"


def test_a_missing_file_is_refused(dirs, tmp_path):
    result = make_backup(dirs)
    (result.path / "closings.db").unlink()

    with pytest.raises(BackupError) as caught:
        restore(result.path, tmp_path)

    assert str(caught.value).startswith("file_missing")


def test_an_unknown_format_is_refused(dirs, tmp_path):
    result = make_backup(dirs)
    manifest = json.loads((result.path / MANIFEST).read_text(encoding="utf-8"))
    manifest["format"] = 2
    (result.path / MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(BackupError) as caught:
        restore(result.path, tmp_path)

    assert str(caught.value).startswith("manifest_invalid")


@pytest.mark.parametrize("name", ["closings.db", "commands.db"])
def test_a_newer_schema_is_refused(dirs, tmp_path, name):
    result = make_backup(dirs)
    copy = result.path / name
    conn = sqlite3.connect(copy, isolation_level=None)
    conn.execute(f"PRAGMA user_version = {KNOWN_SCHEMAS[name] + 1}")
    conn.close()
    manifest = json.loads((result.path / MANIFEST).read_text(encoding="utf-8"))
    manifest["files"][name]["sha256"] = hashlib.sha256(copy.read_bytes()).hexdigest()
    manifest["files"][name]["size"] = copy.stat().st_size
    manifest["files"][name]["user_version"] = KNOWN_SCHEMAS[name] + 1
    (result.path / MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(BackupError) as caught:
        restore(result.path, tmp_path)

    assert str(caught.value).startswith("schema_too_new")


def test_a_running_platform_is_refused(dirs, tmp_path):
    result = make_backup(dirs)
    data = tmp_path / "live" / "data"
    data.mkdir(parents=True)
    live = sqlite3.connect(data / "confluxius.db", isolation_level=None)
    live.execute("PRAGMA journal_mode = WAL")
    live.execute("CREATE TABLE t (x)")
    try:
        with pytest.raises(BackupError) as caught:
            restore(result.path, tmp_path, name="live")
        assert str(caught.value).startswith("platform_running")
        assert sorted(p.name for p in data.iterdir() if p.is_dir()) == []
    finally:
        live.close()


def test_platform_running_is_false_for_an_idle_or_missing_database(dirs):
    data, _, _ = dirs

    assert platform_running(data) is False
    assert platform_running(data / "nowhere") is False


def test_the_config_comes_back_only_with_the_flag(dirs, tmp_path):
    result = create_backup(*dirs[:2], dirs[2], now=NOW, version="0.1.0", include_secrets=True)

    data, config, _ = restore(result.path, tmp_path, name="plain")
    assert not (config / "confluxius.yaml").exists() and not (config / "secrets.yaml").exists()
    assert not (data / "secrets.yaml").exists()

    data, config, _ = restore(result.path, tmp_path, name="withconfig", with_config=True)
    assert (config / "confluxius.yaml").read_text(encoding="utf-8") == "language: de\n"
    assert (config / "secrets.yaml").read_text(encoding="utf-8") == "password: geheim\n"
    assert not (data / "secrets.yaml").exists()
    assert (data / "config-backup" / "rev-000001.json").exists()


def test_verify_backup_returns_the_manifest(dirs):
    result = make_backup(dirs)

    manifest = verify_backup(result.path, known_schemas=KNOWN_SCHEMAS)

    assert "confluxius.db" in manifest["files"]


def test_an_abort_during_the_copy_puts_the_old_data_back(dirs, tmp_path, monkeypatch):
    result = make_backup(dirs)
    data = tmp_path / "abort" / "data"
    data.mkdir(parents=True)
    (data / "confluxius.db").write_bytes(b"old main")
    (data / "closings.db").write_bytes(b"old closings")
    real = os.replace
    calls = []

    def flaky(src, dst):
        placing = str(dst).endswith("closings.db") and "before-restore" not in str(dst)
        if placing and not calls:
            calls.append(str(dst))
            raise OSError("disk full")  # once: the rollback must work
        return real(src, dst)

    monkeypatch.setattr("confluxius.storage.restore.os.replace", flaky)

    with pytest.raises(BackupError) as caught:
        restore(result.path, tmp_path, name="abort")

    assert str(caught.value).startswith("restore_failed")
    assert (data / "confluxius.db").read_bytes() == b"old main"
    assert (data / "closings.db").read_bytes() == b"old closings"
    assert [p.name for p in data.iterdir() if p.name.endswith(".restore-part")] == []


def test_the_restored_data_dir_starts_the_app_and_serves_balance_and_closings(tmp_path):
    (tmp_path / "source").mkdir()
    (tmp_path / "second").mkdir()
    source = RecordingPlatform(tmp_path / "source")
    seed_day(source, seed_balance(source))
    clock = FakeClock(LATER)
    first = {}

    async def during(app):
        await first_check(app, clock)
        first["rows"] = await app.closings.range("2025-12-01", "2025-12-31", all_versions=True)

    run_app(source, during, clock=clock)
    assert [r.day for r in first["rows"]] == ["2025-12-31"]

    backup = create_backup(
        source.data_dir,
        source.config_dir,
        tmp_path / "target",
        now=NOW,
        version="0.1.0",
        create_target=True,
    )
    second = RecordingPlatform(tmp_path / "second")
    restore_backup(
        backup.path, second.data_dir, second.config_dir, now=NOW, known_schemas=KNOWN_SCHEMAS
    )
    seen = {}

    async def read(app):
        status = AppStatus(app)
        seen["available"] = status.statistics_available()
        seen["rows"] = await app.closings.range("2025-12-01", "2025-12-31", all_versions=True)
        seen["balance"] = await status.balance(
            datetime(2025, 12, 31, tzinfo=UTC), datetime(2026, 1, 1, tzinfo=UTC), "day"
        )

    run_app(second, read, clock=FakeClock(T0))

    assert seen["available"] is True
    assert seen["rows"] == first["rows"]
    (day,) = seen["balance"]
    assert day.values["pv_production"].value_kwh == 24


def add_entry(result, name, *, content=b"payload"):
    """Add `name` to the manifest of the backup (with the file, where the name allows one)."""
    path = result.path / name
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists():
            path.write_bytes(content)
        data = path.read_bytes()
    except OSError:
        data = content
    manifest = json.loads((result.path / MANIFEST).read_text(encoding="utf-8"))
    manifest["files"][name] = {
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "user_version": None,
    }
    (result.path / MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")


@pytest.mark.parametrize(
    "name",
    [
        "./confluxius.db",
        "notes.txt",
        "confluxius.db-wal",
        "config-backup/sub/x.json",
        "config-backup/../notes.txt",
        "C:/Windows/x.txt",
        "../escape.txt",
        "/etc/passwd",
    ],
)
def test_names_outside_the_allowed_list_are_refused_before_anything_is_touched(
    dirs, tmp_path, name
):
    result = make_backup(dirs)
    add_entry(result, name)
    data = tmp_path / "guarded" / "data"
    data.mkdir(parents=True)
    (data / "confluxius.db").write_bytes(b"keep me")
    (data / "notes.txt").write_bytes(b"precious")

    with pytest.raises(BackupError) as caught:
        restore(result.path, tmp_path, name="guarded")

    assert str(caught.value).startswith("manifest_invalid")
    assert sorted(p.name for p in data.iterdir()) == ["confluxius.db", "notes.txt"]
    assert (data / "confluxius.db").read_bytes() == b"keep me"
    assert (data / "notes.txt").read_bytes() == b"precious"


def test_a_symlink_in_the_backup_is_refused(dirs, tmp_path):
    result = make_backup(dirs)
    outside = tmp_path / "outside.json"
    outside.write_text("{}", encoding="utf-8")
    link = result.path / "config-backup" / "rev-000001.json"
    link.unlink()
    try:
        link.symlink_to(outside)
    except (OSError, NotImplementedError):
        pytest.skip("symbolic links are not available here")

    with pytest.raises(BackupError) as caught:
        restore(result.path, tmp_path)

    assert str(caught.value).startswith("manifest_invalid")


def test_a_backup_without_closings_replaces_the_whole_state(dirs, tmp_path):
    result = make_backup(dirs)
    (result.path / "closings.db").unlink()
    manifest = json.loads((result.path / MANIFEST).read_text(encoding="utf-8"))
    del manifest["files"]["closings.db"]
    (result.path / MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")
    data = tmp_path / "other" / "data"
    (data / "config-backup").mkdir(parents=True)
    (data / "config-backup" / "rev-000009.json").write_text("{}", encoding="utf-8")
    (data / "closings.db").write_bytes(b"closings of another device")

    _, _, done = restore(result.path, tmp_path, name="other")

    assert not (data / "closings.db").exists()
    assert (done.moved_to / "closings.db").read_bytes() == b"closings of another device"
    assert (done.moved_to / "config-backup" / "rev-000009.json").exists()
    assert not (data / "config-backup" / "rev-000009.json").exists()


def test_an_unreadable_backup_file_is_reported_as_io_failed(dirs, tmp_path, monkeypatch):
    result = make_backup(dirs)

    def broken(path, cancelled=None):
        raise PermissionError("denied")

    monkeypatch.setattr("confluxius.storage.restore.sha256_of", broken)

    with pytest.raises(BackupError) as caught:
        restore(result.path, tmp_path)

    assert str(caught.value).startswith("io_failed")


def two_file_systems(monkeypatch, config, *, broken=None):
    """`config` behaves like a file system of its own: a rename across its border fails, as
    with /etc and /var on different partitions. `broken`: placing this file fails once."""
    real_replace, real_rename = os.replace, os.rename
    failed = []

    def border(src, dst):
        if Path(src).is_relative_to(config) != Path(dst).is_relative_to(config):
            raise OSError(errno.EXDEV, "cross-device link")

    def replace(src, dst):
        border(src, dst)
        placing = str(src).endswith(".restore-part")
        if broken and not failed and placing and Path(dst) == config / broken:
            failed.append(dst)
            raise OSError("disk full")
        return real_replace(src, dst)

    def rename(src, dst):
        border(src, dst)
        return real_rename(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    monkeypatch.setattr(os, "rename", rename)
    return failed


def old_installation(tmp_path):
    data, config = tmp_path / "split" / "data", tmp_path / "split" / "config"
    data.mkdir(parents=True)
    config.mkdir(parents=True)
    (data / "confluxius.db").write_bytes(b"old main")
    (config / "confluxius.yaml").write_text("language: en\n", encoding="utf-8")
    (config / "secrets.yaml").write_text("password: alt\n", encoding="utf-8")
    return data, config


def test_the_configuration_is_restored_across_file_systems(dirs, tmp_path, monkeypatch):
    result = create_backup(*dirs[:2], dirs[2], now=NOW, version="0.1.0", include_secrets=True)
    data, config = old_installation(tmp_path)
    two_file_systems(monkeypatch, config)

    done = restore_backup(
        result.path, data, config, now=NOW, known_schemas=KNOWN_SCHEMAS, with_config=True
    )

    assert (config / "confluxius.yaml").read_text(encoding="utf-8") == "language: de\n"
    assert (config / "secrets.yaml").read_text(encoding="utf-8") == "password: geheim\n"
    aside = done.moved_to / "config"
    assert (aside / "confluxius.yaml").read_text(encoding="utf-8") == "language: en\n"
    assert (aside / "secrets.yaml").read_text(encoding="utf-8") == "password: alt\n"
    assert sorted(p.name for p in config.iterdir()) == ["confluxius.yaml", "secrets.yaml"]


def test_a_failure_across_file_systems_puts_the_old_configuration_back(dirs, tmp_path, monkeypatch):
    result = create_backup(*dirs[:2], dirs[2], now=NOW, version="0.1.0", include_secrets=True)
    data, config = old_installation(tmp_path)
    failed = two_file_systems(monkeypatch, config, broken="secrets.yaml")

    with pytest.raises(BackupError, match="restore_failed"):
        restore_backup(
            result.path, data, config, now=NOW, known_schemas=KNOWN_SCHEMAS, with_config=True
        )

    assert failed, "the last file was never reached"
    assert (config / "confluxius.yaml").read_text(encoding="utf-8") == "language: en\n"
    assert (config / "secrets.yaml").read_text(encoding="utf-8") == "password: alt\n"
    assert (data / "confluxius.db").read_bytes() == b"old main"
    assert sorted(p.name for p in config.iterdir()) == ["confluxius.yaml", "secrets.yaml"]


def watched(monkeypatch):
    """What is forced onto the disk, and what is removed, in the order it happens."""
    events = []

    def note(word, real):
        def call(path, *args):
            events.append((word, Path(path)))
            return real(path, *args)

        return call

    for word, name in (("file", "sync_file"), ("folder", "sync_dir"), ("gone", "_remove")):
        monkeypatch.setattr(storage_restore, name, note(word, getattr(storage_restore, name)))
    real_journal = storage_restore._write_journal

    def journal(path, body):
        events.append(("phase", body["phase"]))
        real_journal(path, body)

    monkeypatch.setattr(storage_restore, "_write_journal", journal)
    return events


def test_across_file_systems_the_copy_is_on_disk_before_the_original_goes(
    dirs, tmp_path, monkeypatch
):
    result = create_backup(*dirs[:2], dirs[2], now=NOW, version="0.1.0", include_secrets=True)
    data, config = old_installation(tmp_path)
    two_file_systems(monkeypatch, config)
    events = watched(monkeypatch)

    done = restore_backup(
        result.path, data, config, now=NOW, known_schemas=KNOWN_SCHEMAS, with_config=True
    )

    for name in ("confluxius.yaml", "secrets.yaml"):
        copy = done.moved_to / "config" / name
        gone = events.index(("gone", config / name))
        assert events.index(("file", copy)) < gone, name
        assert events.index(("folder", copy.parent)) < gone, name
    assert events.index(("folder", done.moved_to)) < events.index(("gone", config / "secrets.yaml"))


def test_what_is_restored_is_on_disk_before_it_counts(dirs, tmp_path, monkeypatch):
    result = create_backup(*dirs[:2], dirs[2], now=NOW, version="0.1.0", include_secrets=True)
    data, config = old_installation(tmp_path)
    events = watched(monkeypatch)

    restore_backup(
        result.path,
        data,
        config,
        now=NOW,
        known_schemas=KNOWN_SCHEMAS,
        with_config=True,
        journal=tmp_path / "journal.json",
    )

    placing = events.index(("phase", "placing"))
    staged = [
        data / "restore.restore-part" / "confluxius.db",
        config / "confluxius.yaml.restore-part",
        config / "secrets.yaml.restore-part",
    ]
    for path in staged:
        assert events.index(("file", path)) < placing, path.name
    after = events[placing:]
    assert ("folder", data) in after and ("folder", config) in after


def test_the_journal_of_a_database_comes_back_before_the_database(dirs, tmp_path, monkeypatch):
    result = make_backup(dirs)
    data, config = old_installation(tmp_path)
    for suffix in ("-wal", "-shm"):
        (data / f"confluxius.db{suffix}").write_bytes(b"old")
    # the probe of SQLite would clear such made-up files away
    monkeypatch.setattr(storage_restore, "platform_running", lambda data_dir: False)
    journal = tmp_path / "journal.json"
    restore_backup(result.path, data, config, now=NOW, known_schemas=KNOWN_SCHEMAS, journal=journal)
    carried = []  # (name, whether a database stood in its place)
    real = storage_restore._carry

    def carry(source, target):
        carried.append((target.name, (data / "confluxius.db").exists()))
        real(source, target)

    monkeypatch.setattr(storage_restore, "_carry", carry)
    storage_restore.undo_restore(journal, data, config)

    names = [name for name, _ in carried]
    assert names.index("confluxius.db-wal") < names.index("confluxius.db")
    assert names.index("confluxius.db-shm") < names.index("confluxius.db")
    # never beside the database that came with the backup
    assert dict(carried)["confluxius.db-wal"] is False
    assert (data / "confluxius.db").read_bytes() == b"old main"
    assert (data / "confluxius.db-wal").read_bytes() == b"old"


def test_one_thing_that_cannot_be_put_back_does_not_keep_the_rest_aside(
    dirs, tmp_path, monkeypatch
):
    result = create_backup(*dirs[:2], dirs[2], now=NOW, version="0.1.0", include_secrets=True)
    data, config = old_installation(tmp_path)
    failed = two_file_systems(monkeypatch, config, broken="secrets.yaml")
    real = storage_restore._carry

    def carry(source, target):
        if failed and target == config / "confluxius.yaml":
            raise PermissionError("locked")
        real(source, target)

    monkeypatch.setattr(storage_restore, "_carry", carry)

    with pytest.raises(BackupError, match="restore_failed.*before-restore-"):
        restore_backup(
            result.path, data, config, now=NOW, known_schemas=KNOWN_SCHEMAS, with_config=True
        )

    assert (data / "confluxius.db").read_bytes() == b"old main"
    assert (config / "secrets.yaml").read_text(encoding="utf-8") == "password: alt\n"


@pytest.mark.skipif(os.name == "nt", reason="POSIX permissions")
def test_a_file_without_write_permission_can_be_forced_onto_the_disk(tmp_path):
    path = tmp_path / "confluxius.yaml"
    path.write_text("a: 1\n", encoding="utf-8")
    path.chmod(0o440)
    storage_restore.sync_file(path)
