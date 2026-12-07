import hashlib
import json
import sqlite3
import threading
import time
from datetime import UTC, datetime

import pytest

from confluxius.storage.auth import AUTH_MIGRATIONS
from confluxius.storage.backup import (
    BACKUP_PREFIX,
    FORMAT_VERSION,
    MANIFEST,
    BackupError,
    create_backup,
    list_backups,
    prune_backups,
    read_manifest,
)
from confluxius.storage.closings import CLOSINGS_MIGRATIONS
from confluxius.storage.commands import COMMANDS_MIGRATIONS
from confluxius.storage.config_versions import CONFIG_MIGRATIONS
from confluxius.storage.migrations import MIGRATIONS
from confluxius.storage.series import SERIES_MIGRATIONS

NOW = datetime(2026, 11, 22, 3, 30, tzinfo=UTC)


def make_db(path, migrations):
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("PRAGMA journal_mode = WAL")
    for number, script in enumerate(migrations, start=1):
        conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {number};\nCOMMIT;")
    return conn


@pytest.fixture
def dirs(tmp_path):
    data, config, target = tmp_path / "data", tmp_path / "config", tmp_path / "target"
    for folder in (data, config, target):
        folder.mkdir()
    make_db(data / "confluxius.db", MIGRATIONS).close()
    make_db(data / "closings.db", CLOSINGS_MIGRATIONS).close()
    make_db(data / "commands.db", COMMANDS_MIGRATIONS).close()
    make_db(data / "auth.db", AUTH_MIGRATIONS).close()
    make_db(data / "series.db", SERIES_MIGRATIONS).close()
    make_db(data / "config.db", CONFIG_MIGRATIONS).close()
    (config / "confluxius.yaml").write_text("language: de\n", encoding="utf-8")
    (config / "secrets.yaml").write_text("password: geheim\n", encoding="utf-8")
    (data / "config-backup").mkdir()
    (data / "config-backup" / "rev-000001.json").write_text("{}", encoding="utf-8")
    return data, config, target


def backup(dirs, **kwargs):
    data, config, target = dirs
    kwargs.setdefault("now", NOW)
    return create_backup(data, config, target, version="0.1.0", **kwargs)


def test_a_backup_holds_the_databases_the_config_and_a_manifest(dirs):
    result = backup(dirs)

    assert result.path.name == f"{BACKUP_PREFIX}20261122T033000Z"
    names = sorted(p.name for p in result.path.iterdir())
    assert names == [
        "auth.db",
        "closings.db",
        "commands.db",
        "config-backup",
        "config.db",
        "confluxius.db",
        "confluxius.yaml",
        MANIFEST,
        "series.db",
    ]
    manifest = json.loads((result.path / MANIFEST).read_text(encoding="utf-8"))
    assert manifest["format"] == FORMAT_VERSION and manifest["version"] == "0.1.0"
    entry = manifest["files"]["confluxius.db"]
    assert (
        entry["sha256"] == hashlib.sha256((result.path / "confluxius.db").read_bytes()).hexdigest()
    )
    assert entry["size"] == (result.path / "confluxius.db").stat().st_size
    assert entry["user_version"] == len(MIGRATIONS)
    assert manifest["files"]["closings.db"]["user_version"] == len(CLOSINGS_MIGRATIONS)
    assert manifest["files"]["commands.db"]["user_version"] == len(COMMANDS_MIGRATIONS)
    assert manifest["files"]["series.db"]["user_version"] == len(SERIES_MIGRATIONS)
    assert manifest["excluded"] == ["secrets.yaml"]
    assert result.excluded == ["secrets.yaml"]


def test_secrets_only_with_the_flag(dirs):
    result = backup(dirs, include_secrets=True)

    assert (result.path / "secrets.yaml").read_text(encoding="utf-8") == "password: geheim\n"
    assert result.excluded == []


def test_missing_databases_are_skipped_and_listed(dirs):
    data, _, _ = dirs
    for suffix in ("", "-wal", "-shm"):
        (data / f"closings.db{suffix}").unlink(missing_ok=True)

    result = backup(dirs)

    assert not (result.path / "closings.db").exists()
    assert "closings.db" in result.excluded
    assert "closings.db" not in {f.name for f in result.files}


def test_the_copy_is_consistent_while_the_source_is_written(dirs):
    data, _, _ = dirs
    stop = threading.Event()
    written = []

    def writer():
        conn = sqlite3.connect(data / "confluxius.db", isolation_level=None)
        conn.execute("PRAGMA journal_mode = WAL")
        number = 0
        while not stop.is_set():
            conn.execute(
                "INSERT INTO statistics (entity_uid, period_seconds, period_start,"
                " utc_offset_seconds) VALUES (?, 3600, ?, 0)",
                (f"e{number}", number),
            )
            number += 1
            written.append(number)
        conn.close()

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        result = backup(dirs)  # a stepwise copy would restart against this writer, see below
    finally:
        stop.set()
        thread.join()

    copy = sqlite3.connect(result.path / "confluxius.db")
    try:
        assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        rows = copy.execute("SELECT COUNT(*) FROM statistics").fetchone()[0]
    finally:
        copy.close()
    assert 0 <= rows <= len(written)


def test_an_abort_leaves_no_backup_directory_and_says_io_failed(dirs, monkeypatch):
    _, _, target = dirs

    def broken(*args, **kwargs):
        raise PermissionError("denied")

    monkeypatch.setattr("confluxius.storage.backup.shutil.copy2", broken)

    with pytest.raises(BackupError) as caught:
        backup(dirs)

    assert str(caught.value).startswith("io_failed")
    assert list(target.iterdir()) == []


def test_a_damaged_database_is_left_out_and_listed_and_not_moved(dirs):
    data, _, target = dirs
    for suffix in ("-wal", "-shm"):
        (data / f"closings.db{suffix}").unlink(missing_ok=True)
    garbage = b"not a database" * 300
    (data / "closings.db").write_bytes(garbage)

    result = backup(dirs)

    assert result.damaged == ["closings.db"]
    assert not (result.path / "closings.db").exists()
    assert (result.path / "confluxius.db").exists()
    manifest = json.loads((result.path / MANIFEST).read_text(encoding="utf-8"))
    assert manifest["damaged"] == ["closings.db"]
    assert (data / "closings.db").read_bytes() == garbage
    assert [p.name for p in data.iterdir() if "damaged" in p.name] == []
    assert len(list_backups(target)) == 1


def test_nothing_to_back_up_is_refused(dirs):
    data, _, target = dirs
    for name in (
        "confluxius.db",
        "closings.db",
        "config.db",
        "commands.db",
        "auth.db",
        "series.db",
    ):
        for suffix in ("-wal", "-shm"):
            (data / f"{name}{suffix}").unlink(missing_ok=True)
        (data / name).write_bytes(b"garbage" * 500)

    with pytest.raises(BackupError) as caught:
        backup(dirs)

    assert str(caught.value).startswith("source_damaged")
    assert list(target.iterdir()) == []


def test_a_missing_target_is_not_created_by_default(dirs):
    data, config, target = dirs
    missing = target / "usb-stick-not-mounted"

    with pytest.raises(BackupError) as caught:
        create_backup(data, config, missing, now=NOW, version="0.1.0")

    assert str(caught.value).startswith("target_missing")
    assert not missing.exists()
    result = create_backup(data, config, missing, now=NOW, version="0.1.0", create_target=True)
    assert result.path.parent == missing


def test_the_target_must_not_lie_inside_the_data_dir(dirs):
    data, config, _ = dirs

    with pytest.raises(BackupError) as caught:
        create_backup(data, config, data / "backups", now=NOW, version="0.1.0")

    assert str(caught.value).startswith("target_inside_data_dir")


def test_two_backups_in_one_second_do_not_collide(dirs):
    first = backup(dirs)
    second = backup(dirs)

    assert first.path != second.path
    assert second.path.name == f"{first.path.name}-2"
    assert len(list_backups(dirs[2])) == 2


def test_prune_keeps_the_newest_and_never_touches_foreign_directories(dirs):
    _, _, target = dirs
    for minute in range(5):
        backup(dirs, now=datetime(2026, 11, 22, 3, minute, tzinfo=UTC))
    (target / "my-notes").mkdir()
    (target / f"{BACKUP_PREFIX}x").mkdir()  # no manifest: not ours

    removed = prune_backups(target, keep=2)

    assert len(removed) == 3
    left = sorted(p.name for p in target.iterdir())
    assert left == [
        f"{BACKUP_PREFIX}20261122T030300Z",
        f"{BACKUP_PREFIX}20261122T030400Z",
        f"{BACKUP_PREFIX}x",
        "my-notes",
    ]


def test_read_manifest_refuses_an_unknown_format(dirs):
    result = backup(dirs)
    manifest = json.loads((result.path / MANIFEST).read_text(encoding="utf-8"))
    manifest["format"] = 99
    (result.path / MANIFEST).write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(BackupError) as caught:
        read_manifest(result.path)

    assert str(caught.value).startswith("manifest_invalid")


def fill_statistics(data, count):
    conn = sqlite3.connect(data / "confluxius.db", isolation_level=None)
    conn.execute("BEGIN")
    conn.executemany(
        "INSERT INTO statistics (entity_uid, period_seconds, period_start, utc_offset_seconds)"
        " VALUES ('e', 3600, ?, 0)",
        ((n,) for n in range(count)),
    )
    conn.execute("COMMIT")
    pages = conn.execute("PRAGMA page_count").fetchone()[0]
    conn.close()
    return pages


def test_the_default_copies_in_one_step(dirs):
    """A stepwise copy restarts whenever another connection writes in between (measured: 1456
    restarts, 75 s for 16 MB against a writer every 50 ms); one step is not affected."""
    data, _, _ = dirs
    fill_statistics(data, 60_000)
    stop = threading.Event()

    def writer():
        other = sqlite3.connect(data / "confluxius.db", isolation_level=None)
        number = 100_000
        while not stop.is_set():
            other.execute(
                "INSERT INTO statistics (entity_uid, period_seconds, period_start,"
                " utc_offset_seconds) VALUES ('w', 3600, ?, 0)",
                (number,),
            )
            number += 1
            time.sleep(0.001)
        other.close()

    thread = threading.Thread(target=writer)
    thread.start()
    try:
        started = time.monotonic()
        result = backup(dirs, pages=0)
        seconds = time.monotonic() - started
    finally:
        stop.set()
        thread.join()

    copy = sqlite3.connect(result.path / "confluxius.db")
    try:
        assert copy.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert copy.execute("SELECT COUNT(*) FROM statistics").fetchone()[0] >= 60_000
    finally:
        copy.close()
    assert seconds < 10


def test_a_stepwise_copy_pauses_between_the_steps(dirs):
    data, _, _ = dirs
    steps = fill_statistics(data, 120_000) // 100 + 1
    assert steps >= 5

    started = time.monotonic()
    backup(dirs, pages=100, pause_ms=30)

    assert time.monotonic() - started >= 0.03 * (steps - 1) * 0.8
