import errno
import json
import os
import shutil
import sqlite3
import stat
import sys
import threading
from pathlib import Path

import pytest
import test_backup
from test_restore import NOW, fill, rows

from confluxius.core.credentials import hash_password
from confluxius.storage import auth as auth_store
from confluxius.storage import backup_package, restore, restore_pending
from confluxius.storage.backup import BackupError
from confluxius.storage.backup_key import load_device_key, new_device_key
from confluxius.storage.backup_package import create_package, open_key
from confluxius.storage.restore import KNOWN_SCHEMAS
from confluxius.storage.restore_pending import (
    PENDING_DIR,
    UPLOAD_NAME,
    Outcome,
    apply_pending,
    check_upload,
    confirm_pending,
    pending_dir,
    read_outcome,
    read_pending,
)

dirs = test_backup.dirs
PASSWORD = "ein langes Passwort"
HASH = hash_password(PASSWORD)
KEY = new_device_key(PASSWORD, 1, HASH, NOW)
STAMP = "2026-01-01T00:00:00.000000Z"


def with_a_user(data, name="admin"):
    conn = sqlite3.connect(data / "auth.db", isolation_level=None)
    user = auth_store.insert_user(conn, name, "operator", HASH, STAMP)
    conn.execute(
        "INSERT INTO tokens (user_id, role, hash, label, created_at)"
        " VALUES (?, 'operator', 'h-session', 'session', ?)",
        (user, STAMP),
    )
    conn.close()


@pytest.fixture
def package(dirs):
    data, config, target = dirs
    fill(data)
    with_a_user(data)
    return create_package(data, config, target, key=KEY, now=NOW, version="0.1.0").path


def device(tmp_path):
    """A device that is not set up yet."""
    data, config = tmp_path / "new" / "data", tmp_path / "new" / "config"
    data.mkdir(parents=True)
    config.mkdir(parents=True)
    (config / "confluxius.yaml").write_text("language: en\n", encoding="utf-8")
    return data, config


def uploaded(tmp_path, package):
    data, config = device(tmp_path)
    shutil.copyfile(package, pending_dir(data) / UPLOAD_NAME)
    return data, config


def check(data, password=PASSWORD, **kwargs):
    return check_upload(
        data,
        password,
        program_version="0.1.0",
        known_schemas=KNOWN_SCHEMAS,
        **kwargs,
    )


def apply(data, config):
    return apply_pending(data, config, now=NOW, known_schemas=KNOWN_SCHEMAS)


def staged(tmp_path, package):
    data, config = uploaded(tmp_path, package)
    check(data)
    confirm_pending(data)
    return data, config


def outside(data):
    return sorted(p.name for p in data.iterdir() if p.name != PENDING_DIR)


def test_a_checked_upload_is_described_and_the_password_is_not_kept(tmp_path, package):
    data, _ = uploaded(tmp_path, package)

    info = check(data)

    assert info.operators == ["admin"]
    assert (info.version, info.created) == ("0.1.0", "2026-11-22T04:00:00Z")
    assert info.configuration and info.secrets and info.missing == []
    assert "auth.db" in info.databases
    assert not (data / PENDING_DIR / UPLOAD_NAME).exists()
    assert read_pending(data) == (info, False)
    for path in (data / PENDING_DIR).rglob("*"):
        if path.is_file():
            assert PASSWORD.encode() not in path.read_bytes(), path.name
    assert outside(data) == []


def test_a_wrong_password_keeps_the_upload_and_stages_nothing(tmp_path, package):
    data, _ = uploaded(tmp_path, package)

    with pytest.raises(BackupError, match="password_wrong"):
        check(data, "ganz falsches Passwort")

    assert [p.name for p in (data / PENDING_DIR).iterdir()] == [UPLOAD_NAME]
    assert read_pending(data) is None


def test_a_file_of_a_newer_program_is_refused(tmp_path, dirs):
    source, config, target = dirs
    with_a_user(source)
    newer = create_package(source, config, target, key=KEY, now=NOW, version="999.0.0").path
    data, _ = uploaded(tmp_path, newer)

    with pytest.raises(BackupError, match="version_too_new"):
        check(data)

    assert read_pending(data) is None


def test_a_damaged_upload_changes_nothing(tmp_path, package):
    data, _ = uploaded(tmp_path, package)
    path = data / PENDING_DIR / UPLOAD_NAME
    raw = bytearray(path.read_bytes())
    raw[-20] ^= 1
    path.write_bytes(bytes(raw))

    with pytest.raises(BackupError, match="damaged"):
        check(data)

    assert [p.name for p in (data / PENDING_DIR).iterdir()] == [UPLOAD_NAME]
    assert outside(data) == []


def test_a_set_stop_ends_the_check(tmp_path, package):
    data, _ = uploaded(tmp_path, package)
    stop = threading.Event()
    stop.set()

    with pytest.raises(BackupError, match="cancelled"):
        check(data, cancelled=stop)

    assert read_pending(data) is None


def test_an_unconfirmed_stage_is_removed_at_the_start(tmp_path, package):
    data, config = uploaded(tmp_path, package)
    check(data)

    assert apply(data, config) is None

    assert not (data / PENDING_DIR).exists()
    assert outside(data) == []


def test_confirming_nothing_is_refused(tmp_path):
    data, _ = device(tmp_path)
    with pytest.raises(BackupError, match="nothing_pending"):
        confirm_pending(data)


def test_a_confirmed_stage_is_applied(tmp_path, dirs, package):
    source, source_config, target = dirs
    data, config = staged(tmp_path, package)

    assert apply(data, config) == Outcome(True, "")

    assert rows(data, "confluxius.db", "statistics") == rows(source, "confluxius.db", "statistics")
    for name in ("confluxius.yaml", "secrets.yaml"):
        assert (config / name).read_bytes() == (source_config / name).read_bytes()
    conn = sqlite3.connect(data / "auth.db")
    assert conn.execute("SELECT COUNT(*) FROM tokens WHERE revoked_at IS NULL").fetchone()[0] == 0
    conn.close()
    key = load_device_key(data)
    assert key is not None and key.fingerprint != ""
    again = create_package(data, config, target, key=key, now=NOW, version="0.1.0").path
    assert open_key(again, None, PASSWORD) == KEY.key
    assert not (data / PENDING_DIR).exists()
    assert read_outcome(data) == Outcome(True, "")


def test_it_is_not_applied_when_a_user_was_made_meanwhile(tmp_path, dirs, package):
    data, config = staged(tmp_path, package)
    shutil.copyfile(dirs[0] / "auth.db", data / "auth.db")
    conn = sqlite3.connect(data / "auth.db", isolation_level=None)
    conn.execute("UPDATE users SET name = 'neu'")
    conn.close()

    assert apply(data, config) == Outcome(False, "already_set_up")

    assert rows(data, "auth.db", "users")[0][1] == "neu"
    assert not (data / PENDING_DIR).exists()


def test_an_apply_that_was_killed_is_finished_at_the_next_start(tmp_path, package, monkeypatch):
    data, config = staged(tmp_path, package)
    real = restore_pending.restore_backup

    def killed(*args, **kwargs):
        real(*args, **kwargs)  # auth.db is in place, then the power goes
        raise KeyboardInterrupt

    monkeypatch.setattr(restore_pending, "restore_backup", killed)
    with pytest.raises(KeyboardInterrupt):
        apply(data, config)
    monkeypatch.setattr(restore_pending, "restore_backup", real)

    assert apply(data, config) == Outcome(True, "")

    assert load_device_key(data) is not None
    assert not (data / PENDING_DIR).exists()


def test_three_killed_attempts_give_up(tmp_path, package, monkeypatch):
    data, config = staged(tmp_path, package)

    def killed(*args, **kwargs):
        raise KeyboardInterrupt

    monkeypatch.setattr(restore_pending, "restore_backup", killed)
    for _ in range(3):
        with pytest.raises(KeyboardInterrupt):
            apply(data, config)

    assert apply(data, config) == Outcome(False, "restore_failed")

    assert not (data / PENDING_DIR).exists()


def test_a_failed_apply_leaves_the_old_state_and_says_why(tmp_path, package):
    data, config = staged(tmp_path, package)
    manifest = data / PENDING_DIR / "unpacked" / "manifest.json"
    body = json.loads(manifest.read_text(encoding="utf-8"))
    body["files"]["confluxius.db"]["sha256"] = "0" * 64
    manifest.write_text(json.dumps(body), encoding="utf-8")

    assert apply(data, config) == Outcome(False, "checksum_mismatch")

    assert (config / "confluxius.yaml").read_text(encoding="utf-8") == "language: en\n"
    assert not (data / "auth.db").exists() and not (data / PENDING_DIR).exists()
    assert read_outcome(data) == Outcome(False, "checksum_mismatch")


def test_a_running_platform_keeps_the_stage(tmp_path, package, monkeypatch):
    data, config = staged(tmp_path, package)
    monkeypatch.setattr(restore_pending, "platform_running", lambda path: True)

    assert apply(data, config) == Outcome(False, "platform_running")

    assert read_pending(data) is not None


def test_a_stop_ends_the_integrity_check_of_a_database(tmp_path):
    path = tmp_path / "big.db"
    conn = sqlite3.connect(path, isolation_level=None)
    conn.execute("CREATE TABLE t (a INTEGER PRIMARY KEY, b TEXT)")
    conn.execute("CREATE INDEX t_b ON t (b)")
    conn.execute("BEGIN")
    conn.executemany("INSERT INTO t (b) VALUES (?)", ((f"word {n}",) for n in range(50_000)))
    conn.execute("COMMIT")
    conn.close()
    stop = threading.Event()
    stop.set()

    with pytest.raises(BackupError, match="cancelled"):
        restore._check_database(path, stop)

    assert restore._check_database(path, threading.Event()) == 0  # unset: runs to its end


def device_with_history(tmp_path, package):
    """A device that has already recorded something before its setup: what must not get lost."""
    data, config = staged(tmp_path, package)
    conn = sqlite3.connect(data / "confluxius.db", isolation_level=None)
    conn.execute("CREATE TABLE own (word TEXT, number INTEGER)")
    conn.execute("INSERT INTO own VALUES ('mine', 1)")
    conn.close()
    (config / "secrets.yaml").write_text("mine: 1\n", encoding="utf-8")
    return data, config


def assert_as_before(data, config):
    assert rows(data, "confluxius.db", "own") == [("mine", 1)]
    assert (config / "confluxius.yaml").read_text(encoding="utf-8") == "language: en\n"
    assert (config / "secrets.yaml").read_text(encoding="utf-8") == "mine: 1\n"
    assert not (data / "auth.db").exists() and not (data / "closings.db").exists()
    assert load_device_key(data) is None


def killed_while_placing(monkeypatch, at):
    """The power goes while the file `at` is about to take its place."""
    real = os.replace

    def replace(source, target):
        if Path(target).name == at and Path(source).parent.name == "restore.restore-part":
            raise KeyboardInterrupt
        real(source, target)

    monkeypatch.setattr(restore.os, "replace", replace)
    return lambda: monkeypatch.setattr(restore.os, "replace", real)


def test_a_second_attempt_that_fails_brings_back_the_state_before_the_first(
    tmp_path, package, monkeypatch
):
    data, config = device_with_history(tmp_path, package)
    heal = killed_while_placing(monkeypatch, "series.db")
    with pytest.raises(KeyboardInterrupt):
        apply(data, config)
    heal()
    assert (data / "auth.db").exists()  # half of the backup is in place
    manifest = data / PENDING_DIR / "unpacked" / "manifest.json"
    body = json.loads(manifest.read_text(encoding="utf-8"))
    body["files"]["confluxius.db"]["sha256"] = "0" * 64
    manifest.write_text(json.dumps(body), encoding="utf-8")

    assert apply(data, config) == Outcome(False, "checksum_mismatch")

    assert_as_before(data, config)


def test_giving_up_after_killed_attempts_brings_back_the_old_state(tmp_path, package, monkeypatch):
    data, config = device_with_history(tmp_path, package)
    killed_while_placing(monkeypatch, "series.db")
    for _ in range(3):
        with pytest.raises(KeyboardInterrupt):
            apply(data, config)

    assert apply(data, config) == Outcome(False, "restore_failed")

    assert_as_before(data, config)


def test_a_kill_while_putting_aside_loses_nothing(tmp_path, package, monkeypatch):
    data, config = device_with_history(tmp_path, package)
    real = restore._carry

    def move(source, target):
        if Path(source).name == "secrets.yaml":  # half a copy across file systems, then gone
            Path(target).parent.mkdir(parents=True, exist_ok=True)
            Path(target).write_text("mi", encoding="utf-8")
            raise KeyboardInterrupt
        return real(source, target)

    monkeypatch.setattr(restore, "_carry", move)
    for _ in range(3):
        with pytest.raises(KeyboardInterrupt):
            apply(data, config)
    monkeypatch.setattr(restore, "_carry", real)

    assert apply(data, config) == Outcome(False, "restore_failed")

    assert_as_before(data, config)


def test_old_sign_ins_that_cannot_be_ended_undo_the_restore(tmp_path, package, monkeypatch):
    data, config = device_with_history(tmp_path, package)

    def stuck(*args):
        raise BackupError("sessions_not_revoked OperationalError")

    monkeypatch.setattr(restore_pending, "after_restore", stuck)

    assert apply(data, config) == Outcome(False, "sessions_not_revoked")

    assert_as_before(data, config)


def test_a_full_disk_while_unpacking_is_named(tmp_path, package, monkeypatch):
    data, _ = uploaded(tmp_path, package)

    def full(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(backup_package, "_extract_member", full)

    with pytest.raises(BackupError, match="no_space"):
        check(data)


def test_unpacking_leaves_room_for_the_running_platform(tmp_path, package, monkeypatch):
    data, _ = uploaded(tmp_path, package)
    usage = shutil.disk_usage(tmp_path)
    monkeypatch.setattr(
        backup_package.shutil, "disk_usage", lambda path: usage._replace(free=200 * 1024**2)
    )

    with pytest.raises(BackupError, match="no_space"):
        check(data)


@pytest.mark.skipif(sys.platform == "win32", reason="Windows knows no file modes")
def test_what_waits_in_the_stage_is_for_the_owner_only(tmp_path, package):
    data, _ = uploaded(tmp_path, package)

    check(data)

    for path in (data / PENDING_DIR).rglob("*"):
        wanted = 0o700 if path.is_dir() else 0o600
        assert stat.S_IMODE(path.stat().st_mode) == wanted, path.name


@pytest.mark.parametrize("where", ["copying", "noting"])
def test_a_full_disk_while_applying_is_named(tmp_path, package, monkeypatch, where):
    data, config = staged(tmp_path, package)

    def full(*args, **kwargs):
        raise OSError(errno.ENOSPC, "No space left on device")

    if where == "copying":
        monkeypatch.setattr(restore, "_stage", full)
    else:
        real = restore_pending._write_json

        def write(path, body):
            if path.name == "pending.json":
                full()
            real(path, body)

        monkeypatch.setattr(restore_pending, "_write_json", write)

    assert apply(data, config) == Outcome(False, "no_space")


def under_another_name(dirs, tmp_path):
    """A backup of an installation whose configuration file has a name of its own, and a new
    device that uses that name too, beside a `confluxius.yaml` it does not read."""
    data, config, target = dirs
    fill(data)
    with_a_user(data)
    (config / "anlage.yaml").write_text("language: de\n", encoding="utf-8")
    (config / "confluxius.yaml").write_text("not: ours\n", encoding="utf-8")
    path = create_package(
        data, config, target, key=KEY, now=NOW, version="0.1.0", config_name="anlage.yaml"
    ).path
    new_data, new_config = uploaded(tmp_path, path)
    (new_config / "anlage.yaml").write_text("language: nl\n", encoding="utf-8")
    check(new_data)
    confirm_pending(new_data)
    return new_data, new_config


def contents(folder):
    return {p.name: p.read_text(encoding="utf-8") for p in folder.glob("*.yaml")}


def test_a_configuration_under_another_name_is_saved_and_comes_back(dirs, tmp_path):
    data, config = under_another_name(dirs, tmp_path)

    done = apply_pending(
        data, config, now=NOW, known_schemas=KNOWN_SCHEMAS, config_name="anlage.yaml"
    )

    assert done == Outcome(True, "")
    assert contents(config)["anlage.yaml"] == "language: de\n"
    assert contents(config)["confluxius.yaml"] == "language: en\n"  # not touched


def test_a_failed_apply_brings_the_configuration_under_another_name_back(
    dirs, tmp_path, monkeypatch
):
    data, config = under_another_name(dirs, tmp_path)

    def fail(*args):
        raise BackupError("restore_failed late")

    monkeypatch.setattr(restore_pending, "after_restore", fail)

    done = apply_pending(
        data, config, now=NOW, known_schemas=KNOWN_SCHEMAS, config_name="anlage.yaml"
    )

    assert done == Outcome(False, "restore_failed")
    assert contents(config) == {
        "anlage.yaml": "language: nl\n",
        "confluxius.yaml": "language: en\n",
    }
