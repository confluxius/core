import errno
import io
import json
import os
import shutil
import sqlite3
import tarfile
import threading
import time
from collections import namedtuple
from datetime import UTC, datetime

import pytest
import test_backup
from test_restore import NOW, fill, rows

from confluxius.core.credentials import hash_password
from confluxius.storage import auth as auth_store
from confluxius.storage import backup_package
from confluxius.storage.backup import BackupError, create_backup
from confluxius.storage.backup_container import ContainerWriter
from confluxius.storage.backup_key import (
    KEY_FILE,
    header_fields,
    load_device_key,
    new_device_key,
    save_device_key,
)
from confluxius.storage.backup_package import (
    WORK_PREFIX,
    create_package,
    extract_package,
    list_packages,
    open_key,
    prune_packages,
    remove_leftovers,
    restore_package,
)
from confluxius.storage.restore import KNOWN_SCHEMAS, platform_running, restore_backup

dirs = test_backup.dirs
PASSWORD = "ein langes Passwort"
HASH = hash_password(PASSWORD)
KEY = new_device_key(PASSWORD, 1, HASH, NOW)
STAMP = "2026-01-01T00:00:00.000000Z"


def make(dirs, **kwargs):
    data, config, target = dirs
    kwargs.setdefault("key", KEY)
    kwargs.setdefault("now", NOW)
    return create_package(data, config, target, version="0.1.0", **kwargs)


def fresh(tmp_path, name="new"):
    data, config = tmp_path / name / "data", tmp_path / name / "config"
    data.mkdir(parents=True)
    config.mkdir(parents=True)
    return data, config


def bring_back(path, data, config, **kwargs):
    kwargs.setdefault("device", None)
    kwargs.setdefault("password", PASSWORD)
    return restore_package(path, data, config, now=NOW, known_schemas=KNOWN_SCHEMAS, **kwargs)


def traces(data, target):
    return sorted(p.name for p in data.glob(f"{WORK_PREFIX}*")) + sorted(
        p.name for p in target.glob("*.part")
    )


def names_in(path, tmp_path):
    out = tmp_path / "unpacked"
    extract_package(path, out, KEY.key)
    return sorted(p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file())


def test_round_trip_into_empty_folders(dirs, tmp_path):
    data, config, target = dirs
    fill(data)
    made = make(dirs)
    assert made.path.name == "confluxius-backup-20261122T040000Z.cfxbackup"
    assert made.size == made.path.stat().st_size and made.damaged == []
    assert b"geheim" not in made.path.read_bytes()
    assert traces(data, target) == []
    new_data, new_config = fresh(tmp_path)
    done = bring_back(made.path, new_data, new_config, with_config=True)
    assert "auth.db" in done.restored
    assert rows(new_data, "closings.db", "closings") == rows(data, "closings.db", "closings")
    assert (new_config / "secrets.yaml").read_bytes() == (config / "secrets.yaml").read_bytes()
    assert load_device_key(new_data).key == KEY.key
    assert not (new_data / "restore-unpack").exists()


def test_the_device_key_file_is_never_inside(dirs, tmp_path):
    data = dirs[0]
    save_device_key(data, KEY)
    names = names_in(make(dirs).path, tmp_path)
    assert KEY_FILE not in names and "secrets.yaml" in names and "manifest.json" in names
    assert "config-backup/rev-000001.json" in names


def test_two_backups_in_one_second_get_two_names(dirs):
    first, second = make(dirs), make(dirs)
    assert second.path.name == "confluxius-backup-20261122T040000Z-2.cfxbackup"
    assert [p.path for p in list_packages(dirs[2])] == [first.path, second.path]


def test_a_full_disk_leaves_no_trace(dirs, monkeypatch):
    data, _, target = dirs
    before = (data / "confluxius.db").read_bytes()

    def full(self, chunk):
        raise OSError(errno.ENOSPC, "full")

    monkeypatch.setattr(ContainerWriter, "write", full)
    with pytest.raises(BackupError, match="io_failed"):
        make(dirs)
    assert list(target.iterdir()) == [] and traces(data, target) == []
    assert (data / "confluxius.db").read_bytes() == before


def test_too_little_space_is_noticed_before_anything_is_written(dirs, monkeypatch):
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda path: usage(10, 9, 1))
    with pytest.raises(BackupError, match="no_space"):
        make(dirs)
    assert list(dirs[2].iterdir()) == [] and traces(dirs[0], dirs[2]) == []


def test_a_cancelled_backup_leaves_no_trace(dirs):
    stop = threading.Event()
    stop.set()
    with pytest.raises(BackupError, match="cancelled"):
        make(dirs, cancelled=stop)
    assert list(dirs[2].iterdir()) == [] and traces(dirs[0], dirs[2]) == []


def test_a_matching_device_key_needs_no_password_and_a_foreign_one_does(dirs):
    made = make(dirs)
    assert open_key(made.path, KEY, None) == KEY.key
    other = new_device_key(PASSWORD, 1, HASH, NOW)
    with pytest.raises(BackupError, match="password_needed"):
        open_key(made.path, other, None)
    assert open_key(made.path, other, PASSWORD) == KEY.key


def test_a_wrong_password_touches_nothing(dirs, tmp_path):
    made = make(dirs)
    data, config = fresh(tmp_path)
    (data / "confluxius.db").write_bytes(b"")
    with pytest.raises(BackupError, match="password_wrong"):
        bring_back(made.path, data, config, password="falsch falsch")
    assert sorted(p.name for p in data.iterdir()) == ["confluxius.db"]


def test_a_cut_file_is_damaged_and_leaves_the_target_alone(dirs, tmp_path):
    made = make(dirs)
    made.path.write_bytes(made.path.read_bytes()[:-5])
    data, config = fresh(tmp_path)
    (data / "confluxius.db").write_bytes(b"")
    with pytest.raises(BackupError, match="damaged"):
        bring_back(made.path, data, config)
    assert sorted(p.name for p in data.iterdir()) == ["confluxius.db"]


def forged(tmp_path, member, *, first_the_manifest=True):
    path = tmp_path / "forged.cfxbackup"
    with path.open("wb") as out:
        writer = ContainerWriter(out, KEY.key, {"format": 1, **header_fields(KEY)})
        with tarfile.open(fileobj=writer, mode="w|") as tar:
            if first_the_manifest:
                body = json.dumps({"format": 1, "files": {}}).encode()
                manifest = tarfile.TarInfo("manifest.json")
                manifest.size = len(body)
                tar.addfile(manifest, io.BytesIO(body))
            if member.isreg():
                tar.addfile(member, io.BytesIO(b"x" * member.size))
            else:
                tar.addfile(member)
        writer.finish()
    return path


def regular(name):
    info = tarfile.TarInfo(name)
    info.size = 1
    return info


def link():
    info = tarfile.TarInfo("confluxius.db")
    info.type, info.linkname = tarfile.SYMTYPE, "/etc/passwd"
    return info


@pytest.mark.parametrize(
    "member",
    [
        regular("../x"),
        regular("/tmp/x"),
        regular("config-backup/../../x"),
        regular("backup-key.json"),
        link(),
    ],
    ids=["parent", "absolute", "through", "foreign", "link"],
)
def test_an_unexpected_entry_is_refused(tmp_path, member):
    path = forged(tmp_path, member)
    out = tmp_path / "deep" / "out"
    out.parent.mkdir()
    with pytest.raises(BackupError, match="manifest_invalid"):
        extract_package(path, out, KEY.key)
    assert [p.name for p in out.parent.rglob("*") if p.is_file()] == ["manifest.json"]
    assert not (tmp_path / "x").exists()


def test_an_archive_without_the_manifest_first_is_refused(tmp_path):
    path = forged(tmp_path, regular("confluxius.db"), first_the_manifest=False)
    out = tmp_path / "out"
    with pytest.raises(BackupError, match="manifest_invalid"):
        extract_package(path, out, KEY.key)
    assert [p for p in out.rglob("*") if p.is_file()] == []


def test_unpacking_stops_before_the_databases_when_there_is_no_room(dirs, tmp_path, monkeypatch):
    made = make(dirs)
    usage = namedtuple("usage", "total used free")
    monkeypatch.setattr(shutil, "disk_usage", lambda path: usage(2000, 1000, 1000))
    out = tmp_path / "out"
    with pytest.raises(BackupError, match="no_space"):
        extract_package(made.path, out, KEY.key)
    assert [p.name for p in out.rglob("*") if p.is_file()] == ["manifest.json"]


def test_a_set_stop_ends_the_unpacking(dirs, tmp_path):
    made = make(dirs)
    stop = threading.Event()
    stop.set()
    out = tmp_path / "out"
    with pytest.raises(BackupError, match="cancelled"):
        extract_package(made.path, out, KEY.key, cancelled=stop)
    assert [p for p in out.rglob("*") if p.is_file()] == []


def test_a_running_platform_is_refused(dirs):
    made = make(dirs)
    data, config, _ = dirs
    holder = sqlite3.connect(data / "confluxius.db")
    holder.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
    try:
        assert platform_running(data)
        with pytest.raises(BackupError, match="platform_running"):
            bring_back(made.path, data, config)
    finally:
        holder.close()


def add_tokens(data):
    conn = sqlite3.connect(data / "auth.db", isolation_level=None)
    user = auth_store.insert_user(conn, "admin", "operator", HASH, STAMP)
    auth_store.insert_session_token(conn, user, HASH, "a", "session", STAMP, STAMP)
    auth_store.insert_token(conn, None, "viewer", "b", "grafana", STAMP, None)
    conn.close()


def live_labels(data):
    conn = sqlite3.connect(data / "auth.db")
    try:
        return [t.label for t in auth_store.list_tokens(conn)]
    finally:
        conn.close()


def test_sessions_end_and_machine_tokens_stay(dirs, tmp_path):
    add_tokens(dirs[0])
    made = make(dirs)
    data, config = fresh(tmp_path)
    bring_back(made.path, data, config)
    assert live_labels(data) == ["grafana"]
    key = load_device_key(data)
    assert key.user_id == 1 and key.fingerprint == KEY.fingerprint


def test_a_password_that_no_longer_fits_the_user_leaves_the_fingerprint_empty(dirs, tmp_path):
    conn = sqlite3.connect(dirs[0] / "auth.db", isolation_level=None)
    auth_store.insert_user(conn, "admin", "operator", hash_password("ein neues Passwort"), STAMP)
    conn.close()
    made = make(dirs)
    data, config = fresh(tmp_path)
    bring_back(made.path, data, config)
    assert load_device_key(data).fingerprint == ""


def test_with_the_device_key_the_key_file_is_left_alone(dirs, tmp_path):
    made = make(dirs)
    data, config = fresh(tmp_path)
    save_device_key(data, KEY)
    before = (data / KEY_FILE).read_bytes()
    bring_back(made.path, data, config, device=KEY, password=None)
    assert (data / KEY_FILE).read_bytes() == before


def test_an_old_backup_directory_still_restores(dirs, tmp_path):
    data, config, target = dirs
    old = create_backup(data, config, target, now=NOW, version="0.1.0")
    new_data, new_config = fresh(tmp_path)
    restore_backup(old.path, new_data, new_config, now=NOW, known_schemas=KNOWN_SCHEMAS)
    assert (new_data / "confluxius.db").exists()


def stamp_files(folder, stamps):
    for stamp in stamps:
        (folder / f"confluxius-backup-{stamp}.cfxbackup").write_bytes(b"x")


def test_prune_keeps_one_per_day(tmp_path):
    stamp_files(
        tmp_path,
        ["20261120T033000Z", "20261121T033000Z", "20261122T033000Z"]
        + ["20261122T100000Z", "20261122T100001Z"],
    )
    (tmp_path / "notes.txt").write_text("x")
    prune_packages(tmp_path, keep=2)
    assert [p.name[18:34] for p in list_packages(tmp_path)] == [
        "20261121T033000Z",
        "20261122T100001Z",
    ]
    assert (tmp_path / "notes.txt").exists()


def test_prune_never_removes_the_file_just_made_when_the_clock_went_back(tmp_path):
    stamp_files(tmp_path, [f"202612{day:02d}T033000Z" for day in range(1, 8)])
    stamp_files(tmp_path, ["20261101T033000Z"])
    made = tmp_path / "confluxius-backup-20261101T033000Z.cfxbackup"
    removed = prune_packages(
        tmp_path, keep=7, now=datetime(2026, 11, 1, 3, 30, tzinfo=UTC), protect=made
    )
    assert removed == [] and made.exists()


def test_a_file_from_the_future_takes_no_place_and_stays(tmp_path):
    stamp_files(tmp_path, ["20261120T033000Z", "20261121T033000Z", "20261122T033000Z"])
    stamp_files(tmp_path, ["20300101T033000Z"])
    prune_packages(tmp_path, keep=2, now=datetime(2026, 11, 22, 4, 0, tzinfo=UTC))
    assert [p.name[18:26] for p in list_packages(tmp_path)] == ["20261121", "20261122", "20300101"]


def test_the_protected_file_is_the_one_kept_of_its_day(tmp_path):
    stamp_files(tmp_path, ["20261122T033000Z", "20261122T100000Z"])
    earlier = tmp_path / "confluxius-backup-20261122T033000Z.cfxbackup"
    prune_packages(tmp_path, keep=1, protect=earlier)
    assert [p.path for p in list_packages(tmp_path)] == [earlier]


def full_disk(*args, **kwargs):
    raise OSError(errno.ENOSPC, "full")


@pytest.mark.parametrize(
    "broken, keyword",
    [("save_device_key", "key_not_restored OSError"), ("revoke", "sessions_not_revoked")],
)
def test_a_failure_after_the_data_is_in_place_says_so(dirs, tmp_path, monkeypatch, broken, keyword):
    add_tokens(dirs[0])
    made = make(dirs)
    data, config = fresh(tmp_path)
    if broken == "revoke":

        def locked(*args):
            raise sqlite3.OperationalError("locked")

        monkeypatch.setattr(auth_store, "revoke_sessions", locked)
    else:
        monkeypatch.setattr(backup_package, broken, full_disk)
    with pytest.raises(BackupError) as caught:
        bring_back(made.path, data, config)
    message = str(caught.value)
    assert message.startswith(keyword) and "the data is restored" in message
    assert (data / "confluxius.db").exists() and not (data / "restore-unpack").exists()


def test_a_data_directory_that_cannot_be_made_is_an_io_error(dirs, tmp_path):
    made = make(dirs)
    blocker = tmp_path / "file"
    blocker.write_text("x")
    with pytest.raises(BackupError, match="io_failed"):
        bring_back(made.path, blocker / "data", tmp_path)


def test_only_our_regular_files_are_listed(tmp_path):
    stamp_files(tmp_path, ["20261120T033000Z", "20261399T033000Z"])
    (tmp_path / "confluxius-backup-20261121T033000Z.cfxbackup").mkdir()
    (tmp_path / "confluxius-backup-20261122T033000Z.cfxbackup.part").write_bytes(b"x")
    (tmp_path / "other-20261122T033000Z.cfxbackup").write_bytes(b"x")
    (info,) = list_packages(tmp_path)
    assert info.created.isoformat() == "2026-11-20T03:30:00+00:00" and info.size == 1
    assert list_packages(tmp_path / "missing") == []


def test_old_leftovers_go_and_young_ones_stay(tmp_path):
    data, target = tmp_path / "data", tmp_path / "target"
    for folder in (data, target):
        folder.mkdir()
    old = [data / f"{WORK_PREFIX}a", data / "restore-unpack"]
    young = data / f"{WORK_PREFIX}b"
    for folder in (*old, young):
        folder.mkdir()
    part = target / "confluxius-backup-20261122T033000Z.cfxbackup.part"
    part.write_bytes(b"x")
    past = time.time() - 7200
    for path in (*old, part):
        os.utime(path, (past, past))
    remove_leftovers(data, target)
    assert sorted(p.name for p in data.iterdir()) == [young.name]
    assert not part.exists()
    remove_leftovers(data, None)


def test_a_damaged_database_is_named(dirs):
    data = dirs[0]
    for suffix in ("-wal", "-shm"):
        (data / f"closings.db{suffix}").unlink(missing_ok=True)
    (data / "closings.db").write_bytes(b"garbage" * 500)
    made = make(dirs)
    assert made.damaged == ["closings.db"]
    assert json.dumps(made.damaged)
