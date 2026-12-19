"""Restore a backup into a data directory.

Everything is checked before anything is touched: manifest, checksums, integrity and schema
version. Existing files are never deleted, they are moved to `before-restore-<time>/`; if the
placement of the new files fails, the old ones are moved back.
"""

from __future__ import annotations

import contextlib
import errno
import json
import os
import shutil
import sqlite3
import threading
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath

from confluxius.storage.auth import AUTH_MIGRATIONS
from confluxius.storage.backup import (
    CONFIG_COPY_DIR,
    CONFIG_FILE,
    DATABASES,
    DEVICE_PROFILE_DIR,
    SECRETS_FILE,
    BackupError,
    read_manifest,
    sha256_of,
    stop_if,
)
from confluxius.storage.closings import CLOSINGS_MIGRATIONS
from confluxius.storage.commands import COMMANDS_MIGRATIONS
from confluxius.storage.config_versions import CONFIG_MIGRATIONS
from confluxius.storage.migrations import MIGRATIONS
from confluxius.storage.series import SERIES_MIGRATIONS

KNOWN_SCHEMAS: Mapping[str, int] = {
    "confluxius.db": len(MIGRATIONS),
    "closings.db": len(CLOSINGS_MIGRATIONS),
    "config.db": len(CONFIG_MIGRATIONS),
    "commands.db": len(COMMANDS_MIGRATIONS),
    "auth.db": len(AUTH_MIGRATIONS),
    "series.db": len(SERIES_MIGRATIONS),
}
_STAGING = "restore.restore-part"
_PART = ".restore-part"  # a new configuration file, waiting beside its place
_CONFIGURATION = (CONFIG_FILE, SECRETS_FILE)  # restored only when asked for
_SUFFIXES = ("", "-wal", "-shm")


@dataclass(frozen=True, slots=True)
class RestoreResult:
    restored: list[str]
    moved_to: Path | None
    configuration: list[str] = field(default_factory=list)  # the configuration files put back


def allowed_name(name: str) -> bool:
    """Exactly what a backup holds: the databases, the configuration file, secrets.yaml and
    flat files of config-backup/ and device-profiles/. Nothing else is placed, whatever a
    manifest says."""
    if name in DATABASES or name in (CONFIG_FILE, SECRETS_FILE):
        return True
    parts = PurePosixPath(name).parts
    return (
        len(parts) == 2
        and parts[0] in (CONFIG_COPY_DIR, DEVICE_PROFILE_DIR)
        and parts[1] not in ("", ".", "..")
        and "\\" not in name
        and ":" not in name
    )


def _check_database(path: Path, cancelled: threading.Event | None = None) -> int:
    """Integrity of one copy and its schema version; the file itself is not changed. On a
    small device this runs for a long while: a stop breaks it off."""
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
    except sqlite3.Error as error:
        raise BackupError(f"integrity_failed {path.name}: {error}") from None
    try:
        if cancelled is not None:  # asked every so many steps of the engine
            conn.set_progress_handler(cancelled.is_set, 1000)
        verdict = conn.execute("PRAGMA integrity_check").fetchone()[0]
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
    except sqlite3.Error as error:
        stop_if(cancelled)  # broken off, not broken
        raise BackupError(f"integrity_failed {path.name}: {error}") from None
    finally:
        conn.close()
    if verdict != "ok":
        raise BackupError(f"integrity_failed {path.name}: {verdict}")
    return version


def verify_backup(
    source: Path, *, known_schemas: Mapping[str, int], cancelled: threading.Event | None = None
) -> dict:
    """The manifest of a backup that is complete, unchanged and not newer than this program.
    A stop is looked at between the files and while one is summed up."""
    manifest = read_manifest(source)
    for name, entry in manifest["files"].items():  # every name first: nothing is read before
        if not allowed_name(name) or not isinstance(entry, dict):
            raise BackupError(f"manifest_invalid unexpected entry {name!r}")
    try:
        for folder in (CONFIG_COPY_DIR, DEVICE_PROFILE_DIR):
            if (source / folder).is_symlink():
                raise BackupError(f"manifest_invalid {folder} is a symbolic link")
        for name, entry in manifest["files"].items():
            stop_if(cancelled)
            _check_file(source / name, name, entry, known_schemas, cancelled)
    except OSError as error:
        raise BackupError(f"io_failed {type(error).__name__}") from None
    return manifest


def _check_file(
    path: Path,
    name: str,
    entry: Mapping,
    known_schemas: Mapping[str, int],
    cancelled: threading.Event | None,
) -> None:
    """One file of a backup: a plain file, unchanged, a database not newer than known."""
    if path.is_symlink():
        raise BackupError(f"manifest_invalid {name} is a symbolic link")
    if not path.is_file():
        raise BackupError(f"file_missing {name}")
    if path.stat().st_size != entry.get("size") or sha256_of(path, cancelled) != entry.get(
        "sha256"
    ):
        raise BackupError(f"checksum_mismatch {name}")
    if name in DATABASES:
        version = _check_database(path, cancelled)
        if version > known_schemas.get(name, 0):
            raise BackupError(
                f"schema_too_new {name}: version {version},"
                f" this program knows {known_schemas.get(name, 0)}"
            )


def platform_running(data_dir: Path) -> bool:
    """Whether another process holds one of the databases: an exclusive lock cannot be taken
    while a connection of the running platform is open."""
    for name in DATABASES:
        path = data_dir / name
        if not path.exists():
            continue
        try:
            conn = sqlite3.connect(path, timeout=0.2, isolation_level=None)
        except sqlite3.Error:
            continue
        try:
            conn.execute("PRAGMA locking_mode = EXCLUSIVE")
            conn.execute("SELECT COUNT(*) FROM sqlite_master").fetchone()
            conn.execute("BEGIN EXCLUSIVE")
            conn.execute("COMMIT")
        except sqlite3.OperationalError:
            return True
        except sqlite3.Error:
            continue  # damaged: not a sign of a running platform
        finally:
            conn.close()
    return False


def sync_file(path: Path) -> None:
    """The content of a file on the disk, not only in memory."""
    # Windows flushes only a handle open for writing; elsewhere reading is enough, and a
    # file of the configuration need not be writable
    with path.open("rb+" if os.name == "nt" else "rb") as handle:
        os.fsync(handle.fileno())


def sync_dir(path: Path) -> None:
    """The names in a folder on the disk. Windows has no such thing."""
    if os.name == "nt":
        return
    handle = os.open(path, os.O_RDONLY)
    try:
        os.fsync(handle)
    except OSError as error:
        if error.errno != errno.EINVAL:  # a file system without it
            raise
    finally:
        os.close(handle)


def _carry(source: Path, target: Path) -> None:
    """Move, also to another file system (the configuration directory may lie on one). There
    the copy is on the disk before the source goes: a power loss never leaves neither."""
    try:
        os.replace(source, target)
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
        _copy_to_disk(source, target)
        _remove(source)
    sync_dir(target.parent)
    sync_dir(source.parent)


def _copy_to_disk(source: Path, target: Path) -> None:
    if source.is_dir():
        shutil.copytree(source, target)
        for path in target.rglob("*"):
            (sync_dir if path.is_dir() else sync_file)(path)
        sync_dir(target)
    else:
        shutil.copy2(source, target)
        sync_file(target)
    sync_dir(target.parent)


def _move(old: Path, new: Path, moved: list[tuple[Path, Path]]) -> None:
    new.parent.mkdir(parents=True, exist_ok=True)
    sync_dir(new.parent.parent)  # the folder it goes to must outlast it
    _carry(old, new)
    moved.append((new, old))


def _put_aside(
    data_dir: Path,
    config_dir: Path,
    aside: Path,
    wanted: list[str],
    moved: list[tuple[Path, Path]],
    config_name: str,
) -> None:
    """What is in the way goes aside. The whole state is replaced: databases that are not in
    the backup must not stay beside the restored ones (they would not match), so every known
    file goes aside."""
    for name in DATABASES:
        for suffix in _SUFFIXES:
            old = data_dir / f"{name}{suffix}"
            if old.exists():
                _move(old, aside / old.name, moved)
    if (data_dir / CONFIG_COPY_DIR).exists():
        _move(data_dir / CONFIG_COPY_DIR, aside / CONFIG_COPY_DIR, moved)
    # a backup without profile files says nothing about the ones that are there
    if _has_profiles(wanted) and (config_dir / DEVICE_PROFILE_DIR).exists():
        _move(config_dir / DEVICE_PROFILE_DIR, aside / DEVICE_PROFILE_DIR, moved)
    for name in _CONFIGURATION:
        place = _place_of(f"config/{name}", data_dir, config_dir, config_name)
        if name in wanted and place.exists():
            (aside / "config").mkdir(parents=True, exist_ok=True)
            sync_dir(data_dir)
            _move(place, aside / "config" / name, moved)


def _aside_folder(data_dir: Path, now: datetime) -> Path:
    """A folder of its own: what an earlier restore put aside is never written over."""
    stem = f"before-restore-{now.astimezone(UTC).strftime('%Y%m%dT%H%M%SZ')}"
    folder, number = data_dir / stem, 1
    while folder.exists():
        number += 1
        folder = data_dir / f"{stem}-{number}"
    return folder


def _in_the_way(wanted: list[str]) -> list[str]:
    """Everything a restore moves away or replaces, as it is called inside the folder of
    what was put aside."""
    names = [f"{name}{suffix}" for name in DATABASES for suffix in _SUFFIXES]
    names.append(CONFIG_COPY_DIR)
    if _has_profiles(wanted):
        names.append(DEVICE_PROFILE_DIR)
    return names + [f"config/{name}" for name in _CONFIGURATION if name in wanted]


def _is_profile(name: str) -> bool:
    return name.startswith(f"{DEVICE_PROFILE_DIR}/")


def _has_profiles(wanted: list[str]) -> bool:
    return any(_is_profile(name) for name in wanted)


def _place_of(name: str, data_dir: Path, config_dir: Path, config_name: str) -> Path:
    """Where a file lies in the installation; `config/...` names one of the configuration,
    of which the configuration file may have another name there (`--config`)."""
    if name.startswith("config/"):
        member = name.removeprefix("config/")
        return config_dir / (config_name if member == CONFIG_FILE else member)
    if name == DEVICE_PROFILE_DIR or _is_profile(name):
        return config_dir / name
    return data_dir / name


def _write_journal(journal: Path, body: Mapping[str, object]) -> None:
    part = journal.with_name(journal.name + ".part")
    with part.open("w", encoding="utf-8") as out:
        json.dump(body, out)
        out.flush()
        os.fsync(out.fileno())
    os.replace(part, journal)
    sync_dir(journal.parent)


def _remove(path: Path) -> None:
    if path.is_dir() and not path.is_symlink():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)


def _read_journal(journal: Path) -> tuple[dict, list[str], set[str]] | None:
    """(the journal, what a restore touches, what was there before it); None without one.
    Raises OSError if it cannot be read."""
    try:
        body = json.loads(journal.read_text(encoding="utf-8"))
        names = [str(name) for name in body["names"]]
        originals = {str(name) for name in body["originals"]}
        _ = body["aside"], body["phase"]  # both must be there
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError, KeyError, TypeError) as error:
        raise OSError(f"unreadable restore journal: {type(error).__name__}") from None
    return body, names, originals


def _drop_half_copies(originals: set[str], aside: Path, place_of: Callable[[str], Path]) -> None:
    """Broken off while moving aside: nothing new is in place yet, so where the old file
    still is, what lies aside of it may be half."""
    for name in originals:
        if place_of(name).exists():
            _remove(aside / name)


def _bring_back(
    names: list[str], originals: set[str], aside: Path, place_of: Callable[[str], Path]
) -> None:
    """What lies aside is complete and counts: it takes the place of what came instead."""
    waiting = [name for name in originals if (aside / name).exists()]
    for name in names:  # first away with everything new: no database beside a foreign journal
        if name not in originals or name in waiting:
            _remove(place_of(name))
    for name in reversed(names):  # a database comes back after its -wal and -shm
        if name in waiting:
            place = place_of(name)
            place.parent.mkdir(parents=True, exist_ok=True)
            _carry(aside / name, place)


def undo_restore(journal: Path, data_dir: Path, config_dir: Path) -> None:
    """Bring back what was there before a restore that wrote `journal` began, however far it
    came, also if this is itself broken off and run again. Without a journal nothing has
    moved. Raises OSError (the journal stays) if it cannot be done."""
    found = _read_journal(journal)
    if found is None:
        return
    body, names, originals = found
    aside = data_dir / Path(str(body["aside"])).name
    config_name = Path(str(body.get("config_name", CONFIG_FILE))).name

    def place_of(name: str) -> Path:
        return _place_of(name, data_dir, config_dir, config_name)

    if body["phase"] == "moving":
        _drop_half_copies(originals, aside, place_of)
        _write_journal(journal, {**body, "phase": "placing"})
    _bring_back(names, originals, aside, place_of)
    _clear_staging(data_dir / _STAGING, config_dir)
    for folder in (data_dir, config_dir):  # what was removed stays removed
        if folder.is_dir():
            sync_dir(folder)
    journal.unlink()
    sync_dir(journal.parent)


def _stage(source: Path, staging: Path, config_dir: Path, name: str) -> Path:
    """Copy one file of the backup to where it waits for its place. A configuration file
    waits in its own directory, so that the last step is a rename within one file system."""
    if _is_profile(name):
        target = config_dir / f"{DEVICE_PROFILE_DIR}{_PART}" / name.partition("/")[2]
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / name, target)
        return target
    if name not in _CONFIGURATION:
        target = staging / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / name, target)
        return target
    config_dir.mkdir(parents=True, exist_ok=True)
    target = config_dir / f"{name}{_PART}"
    target.unlink(missing_ok=True)
    if name != SECRETS_FILE:
        shutil.copy2(source / name, target)
        return target
    # for the owner only before the first secret is in it
    handle = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(handle, "wb") as out, (source / name).open("rb") as content:
        shutil.copyfileobj(content, out)
    return target


def _clear_staging(staging: Path, config_dir: Path) -> None:
    shutil.rmtree(staging, ignore_errors=True)
    shutil.rmtree(config_dir / f"{DEVICE_PROFILE_DIR}{_PART}", ignore_errors=True)
    for name in _CONFIGURATION:
        with contextlib.suppress(OSError):
            (config_dir / f"{name}{_PART}").unlink(missing_ok=True)


def _put_back(placed: list[Path], moved: list[tuple[Path, Path]]) -> bool:
    """Undo a restore that failed halfway: the placed files go, the old ones come back.
    What cannot be done is left out and the rest goes on; False then."""
    complete = True
    for path in placed:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            complete = False
    for now_at, came_from in reversed(moved):
        try:
            came_from.parent.mkdir(parents=True, exist_ok=True)
            if came_from.is_dir():
                shutil.rmtree(came_from, ignore_errors=True)  # what was placed there
            _carry(now_at, came_from)
        except OSError:
            complete = False
    return complete


def _refusal(error: OSError, complete: bool, aside: Path) -> BackupError:
    """What a restore that failed says: why, and where the old data is now."""
    word = "no_space" if error.errno == errno.ENOSPC else "restore_failed"
    left = "the old data was put back"
    if not complete:
        left = f"not all old data could be put back, the rest lies in {aside.name}"
    return BackupError(f"{word} {type(error).__name__}: {left}")


def restore_backup(
    source: Path,
    data_dir: Path,
    config_dir: Path,
    *,
    now: datetime,
    known_schemas: Mapping[str, int],
    with_config: bool = False,
    journal: Path | None = None,
    config_name: str = CONFIG_FILE,
) -> RestoreResult:
    """Put the backup in `source` into `data_dir` (and the configuration file and
    `secrets.yaml` into `config_dir` with `with_config`). The platform must not run on
    `data_dir`. With `journal`, what is about to move is written there first, for
    `undo_restore`. `config_name` is what the configuration file is called there."""
    manifest = verify_backup(source, known_schemas=known_schemas)
    if platform_running(data_dir):
        raise BackupError("platform_running stop the platform before restoring")
    data_dir.mkdir(parents=True, exist_ok=True)
    aside = _aside_folder(data_dir, now)
    staging = data_dir / _STAGING
    wanted = [n for n in manifest["files"] if with_config or n not in _CONFIGURATION]
    moved: list[tuple[Path, Path]] = []  # (where it is now, where it came from)
    placed: list[Path] = []
    try:
        _clear_staging(staging, config_dir)
        staged = {name: _stage(source, staging, config_dir, name) for name in wanted}
        for path in staged.values():  # complete on the disk before anything old moves
            sync_file(path)
        for folder in {path.parent for path in staged.values()}:
            sync_dir(folder)
        names = _in_the_way(wanted)
        written = {
            "aside": aside.name,
            "names": names,
            "originals": [
                n for n in names if _place_of(n, data_dir, config_dir, config_name).exists()
            ],
            "config_name": config_name,
            "phase": "moving",
        }
        if journal is not None:
            _write_journal(journal, written)
        _put_aside(data_dir, config_dir, aside, wanted, moved, config_name)
        if journal is not None:
            _write_journal(journal, {**written, "phase": "placing"})
        # the new files take their place
        for name in wanted:
            member = f"config/{name}" if name in _CONFIGURATION else name
            final = _place_of(member, data_dir, config_dir, config_name)
            final.parent.mkdir(parents=True, exist_ok=True)
            os.replace(staged[name], final)
            placed.append(final)
        for folder in {data_dir, *(path.parent for path in placed)}:
            sync_dir(folder)
    except OSError as error:  # shutil.Error is one too
        try:
            complete = _put_back(placed, moved)
        finally:
            _clear_staging(staging, config_dir)
        raise _refusal(error, complete, aside) from None
    _clear_staging(staging, config_dir)
    restored = sorted(n for n in wanted if n in DATABASES)
    configuration = sorted(
        _place_of(f"config/{n}", data_dir, config_dir, config_name).name
        for n in wanted
        if n in _CONFIGURATION
    )
    return RestoreResult(restored, aside if moved else None, configuration)
