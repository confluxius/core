"""A backup as one encrypted file (`.cfxbackup`).

Made from the same directory a plain backup is (see `storage.backup`), which is built in a
work folder of the data directory, streamed into the encrypted container and removed again.
Restoring unpacks the whole file, proves its end, and then goes the way of a directory.
"""

from __future__ import annotations

import contextlib
import errno
import os
import re
import shutil
import sqlite3
import tarfile
import tempfile
import threading
import time
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from confluxius.core.credentials import verify_password
from confluxius.storage import auth as auth_store
from confluxius.storage.backup import (
    BACKUP_PREFIX,
    CONFIG_FILE,
    DATABASES,
    MANIFEST,
    BackupError,
    fill_backup,
    prepare_target,
    read_manifest,
    stop_if,
)
from confluxius.storage.backup_container import (
    ContainerError,
    ContainerReader,
    ContainerWriter,
    read_header,
)
from confluxius.storage.backup_key import (
    DeviceKey,
    KeyFileError,
    Wrap,
    fingerprint_of,
    header_fields,
    save_device_key,
    unwrap_key,
    wrap_from_header,
)
from confluxius.storage.commands import iso
from confluxius.storage.restore import (
    RestoreResult,
    allowed_name,
    platform_running,
    restore_backup,
)

SUFFIX = ".cfxbackup"
WORK_PREFIX = "backup-work-"
UNPACK_DIR = "restore-unpack"
MAX_UNPACKED = 16 * 1024**3
# taken in or unpacked for a restore, this much stays free for the running platform
ROOM_KEPT_FREE = 256 * 1024**2
FORMAT = 1
_COPY_BLOCK = 1 << 20
_PART = ".part"
_STALE_SECONDS = 3600.0
_FUTURE = timedelta(days=1)  # dated further ahead than this: from a wrong clock
_STAMP = "%Y%m%dT%H%M%SZ"
_BINARY = getattr(os, "O_BINARY", 0)
_OWNER_NEW = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _BINARY
_NAME = re.compile(rf"{BACKUP_PREFIX}(\d{{8}}T\d{{6}}Z)(?:-(\d+))?\{SUFFIX}")


@dataclass(frozen=True, slots=True)
class PackageResult:
    path: Path
    size: int
    damaged: list[str]
    seconds: float


@dataclass(frozen=True, slots=True)
class PackageInfo:
    name: str
    path: Path
    size: int
    created: datetime


class _Stoppable:
    """The writer of the container, asked before every piece whether to go on."""

    def __init__(self, writer: ContainerWriter, cancelled: threading.Event | None) -> None:
        self._writer = writer
        self._cancelled = cancelled

    def write(self, data: bytes) -> int:
        stop_if(self._cancelled)
        return self._writer.write(data)


def _check_space(data_dir: Path, target: Path) -> None:
    """Room for the work copy plus the file in the data directory, and for the file at the
    target; counted with the full size of the databases, so on the safe side."""
    size = 0
    for name in DATABASES:
        for path in (data_dir / name, data_dir / f"{name}-wal"):
            with contextlib.suppress(OSError):
                size += path.stat().st_size
    if shutil.disk_usage(data_dir).free < 2 * size or shutil.disk_usage(target).free < size:
        raise BackupError("no_space")


def _open_part(target: Path, stem: str) -> tuple[Path, Path, BinaryIO]:
    """(final path, part path, the part file, new and for the owner only)."""
    number = 1
    while True:
        name = stem if number == 1 else f"{stem}-{number}"
        final = target / f"{name}{SUFFIX}"
        part = target / f"{name}{SUFFIX}{_PART}"
        number += 1
        if final.exists():
            continue
        try:
            handle = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _BINARY, 0o600)
        except FileExistsError:
            continue
        return final, part, os.fdopen(handle, "wb")


def create_package(
    data_dir: Path,
    config_dir: Path,
    target: Path,
    *,
    key: DeviceKey,
    now: datetime,
    version: str,
    pages: int = 0,
    pause_ms: int = 20,
    create_target: bool = False,
    cancelled: threading.Event | None = None,
    config_name: str = CONFIG_FILE,
) -> PackageResult:
    """Back up everything, the secrets included, into one encrypted file below `target`.
    Synchronous: run it in a worker thread when the platform is running."""
    started = time.monotonic()
    prepare_target(target, data_dir, create_target)
    work: Path | None = None
    part: Path | None = None
    try:
        _check_space(data_dir, target)
        stop_if(cancelled)
        work = Path(tempfile.mkdtemp(prefix=WORK_PREFIX, dir=data_dir))  # mode 0700
        files, _excluded, damaged = fill_backup(
            data_dir,
            config_dir,
            work,
            now=now,
            version=version,
            include_secrets=True,
            pages=pages,
            pause_ms=pause_ms,
            cancelled=cancelled,
            config_name=config_name,
        )
        stop_if(cancelled)
        stamp = now.astimezone(UTC)
        final, part, out = _open_part(target, BACKUP_PREFIX + stamp.strftime(_STAMP))
        with out:
            header = {
                "format": FORMAT,
                "created": stamp.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "version": version,
                **header_fields(key),
            }
            writer = ContainerWriter(out, key.key, header)
            with tarfile.open(fileobj=_Stoppable(writer, cancelled), mode="w|") as tar:
                for name in [MANIFEST, *(f.name for f in files)]:
                    stop_if(cancelled)
                    tar.add(work / name, arcname=name, recursive=False)
            writer.finish()
            out.flush()
            os.fsync(out.fileno())
        size = part.stat().st_size
        os.replace(part, final)
    except ContainerError as error:
        raise BackupError(str(error)) from None
    except OSError as error:
        raise BackupError(f"io_failed {type(error).__name__}") from None
    finally:
        if part is not None:
            with contextlib.suppress(OSError):
                part.unlink(missing_ok=True)
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)
    return PackageResult(final, size, damaged, round(time.monotonic() - started, 3))


def list_packages(target: Path) -> list[PackageInfo]:
    """The backup files below `target`, oldest first; whatever else lies there is left out."""
    found: list[tuple[datetime, int, PackageInfo]] = []
    try:
        entries = list(target.iterdir())
    except OSError:
        return []
    for path in entries:
        match = _NAME.fullmatch(path.name)
        if match is None:
            continue
        try:
            # a folder that may be read but not entered refuses even these questions
            if path.is_symlink() or not path.is_file():
                continue
            created = datetime.strptime(match[1], _STAMP).replace(tzinfo=UTC)
            size = path.stat().st_size
        except (ValueError, OSError):
            continue
        number = int(match[2] or 1)
        found.append((created, number, PackageInfo(path.name, path, size, created)))
    return [info for _, _, info in sorted(found, key=lambda item: item[:2])]


def dated_names(names: Iterable[str]) -> list[tuple[str, datetime]]:
    """The names of backup files among `names` with the moment each was made, oldest first;
    the order of `list_packages`."""
    found: list[tuple[datetime, int, str]] = []
    for name in names:
        match = _NAME.fullmatch(name)
        if match is None:
            continue
        try:
            created = datetime.strptime(match[1], _STAMP).replace(tzinfo=UTC)
        except ValueError:
            continue
        found.append((created, int(match[2] or 1), name))
    return [(name, created) for created, _, name in sorted(found)]


def outdated(
    dated: list[tuple[str, datetime]],
    keep: int,
    *,
    now: datetime | None = None,
    protect: str | None = None,
) -> list[str]:
    """Of backup files (name, made; oldest first) those to remove: the newest of each day for
    the newest `keep` days stays. Counting days means that extra runs on one day cannot push
    out earlier days.

    `protect`, the file just made, is never removed, whatever the clock said when it was
    made. Files dated after `now` by more than a day take no place and are left alone."""
    if now is not None:
        dated = [(n, c) for n, c in dated if n == protect or c <= now + _FUTURE]
    newest = {created.date(): name for name, created in dated}  # later ones win
    newest.update({created.date(): name for name, created in dated if name == protect})
    kept = {newest[day] for day in sorted(newest)[-keep:]} | {protect}
    return [name for name, _ in dated if name not in kept]


def prune_packages(
    target: Path, keep: int, *, now: datetime | None = None, protect: Path | None = None
) -> list[Path]:
    """Remove the backup files of `target` that `outdated` names."""
    packages = list_packages(target)
    paths = {info.name: info.path for info in packages}
    removed = [
        paths[name]
        for name in outdated(
            [(info.name, info.created) for info in packages],
            keep,
            now=now,
            protect=None if protect is None else protect.name,
        )
    ]
    for path in removed:
        path.unlink(missing_ok=True)
    return removed


def remove_leftovers(data_dir: Path, target: Path | None) -> None:
    """Remove what an aborted run left behind, once it is an hour old (a run of the command
    line beside the platform is younger)."""
    found = [*data_dir.glob(f"{WORK_PREFIX}*"), data_dir / UNPACK_DIR]
    if target is not None:
        found += target.glob(f"{BACKUP_PREFIX}*{SUFFIX}{_PART}")
    for path in found:
        with contextlib.suppress(OSError):
            if time.time() - path.lstat().st_mtime < _STALE_SECONDS:
                continue
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()


def header_of(source: Path) -> tuple[Mapping, str, Wrap]:
    """(header, key id, sealed key) of a backup file."""
    try:
        with source.open("rb") as handle:
            header, _ = read_header(handle)
        if header.get("format") != FORMAT:
            raise BackupError(f"manifest_invalid unknown format in {source.name}")
        key_id, wrap = wrap_from_header(header)
    except (ContainerError, KeyFileError) as error:
        raise BackupError(str(error)) from None
    except OSError as error:
        raise BackupError(f"io_failed {type(error).__name__}") from None
    return header, key_id, wrap


def open_key(source: Path, device: DeviceKey | None, password: str | None) -> bytes:
    """The key of a backup file: the device key if it is the one, else out of the header with
    the password."""
    _, key_id, wrap = header_of(source)
    if device is not None and device.key_id == key_id:
        return device.key
    if password is None:
        raise BackupError("password_needed")
    try:
        return unwrap_key(wrap, key_id, password)
    except KeyFileError as error:
        raise BackupError(str(error)) from None


def extract_package(
    source: Path, destination: Path, key: bytes, *, cancelled: threading.Event | None = None
) -> None:
    """Unpack a backup file into `destination`: only plain entries with the names a backup
    has, the manifest first, and only a file that proves complete to its end. The manifest
    says how much is to come: without room for it twice (unpacked, then placed) nothing more
    is written."""
    try:
        destination.mkdir(mode=0o700, parents=True, exist_ok=True)
        with source.open("rb") as handle:
            reader = ContainerReader(handle, key, limit=MAX_UNPACKED)
            with tarfile.open(fileobj=reader, mode="r|") as tar:
                first = True
                for member in tar:
                    stop_if(cancelled)
                    if first and member.name != MANIFEST:
                        raise BackupError(f"manifest_invalid {MANIFEST} is not the first entry")
                    _extract_member(tar, member, destination, cancelled)
                    if first:
                        _check_room(destination)
                        first = False
            reader.drain()
    except ContainerError as error:
        raise BackupError(str(error)) from None
    except tarfile.TarError:
        raise BackupError("damaged") from None
    except OSError as error:
        raise io_problem(error) from None


def io_problem(error: OSError) -> BackupError:
    if error.errno == errno.ENOSPC:
        return BackupError("no_space")
    return BackupError(f"io_failed {type(error).__name__}")


def _check_room(destination: Path) -> None:
    """Room for what the manifest in `destination` announces, counted twice, and what the
    running platform keeps for itself."""
    entries = read_manifest(destination)["files"].values()
    try:
        size = sum(max(int(entry["size"]), 0) for entry in entries)
    except (KeyError, TypeError, ValueError, OverflowError):
        raise BackupError("manifest_invalid unreadable sizes") from None
    if shutil.disk_usage(destination).free < 2 * size + ROOM_KEPT_FREE:
        raise BackupError("no_space")


def _extract_member(
    tar: tarfile.TarFile,
    member: tarfile.TarInfo,
    destination: Path,
    cancelled: threading.Event | None,
) -> None:
    if not member.isreg() or not (member.name == MANIFEST or allowed_name(member.name)):
        raise BackupError(f"manifest_invalid unexpected entry {member.name!r}")
    path = destination.joinpath(*PurePosixPath(member.name).parts)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    content = tar.extractfile(member)
    assert content is not None  # a regular member has content
    # for the owner only: secrets are among them
    with os.fdopen(os.open(path, _OWNER_NEW, 0o600), "wb") as out:
        while block := content.read(_COPY_BLOCK):
            stop_if(cancelled)
            out.write(block)


def after_restore(data_dir: Path, now: datetime, password: str | None) -> tuple[int, str]:
    """End the sessions of the restored users; (id of the first operator, fingerprint of that
    password hash if `password` is the one for it, else "")."""
    path = data_dir / auth_store.AUTH_DB
    if not path.exists():
        return 0, ""
    try:
        conn = sqlite3.connect(path, isolation_level=None)
        try:
            auth_store.revoke_sessions(conn, iso(now))
            first = auth_store.first_operator(conn)
        finally:
            conn.close()
    except sqlite3.Error as error:
        raise BackupError(
            f"sessions_not_revoked {type(error).__name__}: the data is restored,"
            " but old sign-ins may still work; change the passwords"
        ) from None
    if first is None:
        return 0, ""
    fits = password is not None and verify_password(password, first.password)
    return first.id, fingerprint_of(first.password) if fits else ""


def restore_package(
    source: Path,
    data_dir: Path,
    config_dir: Path,
    *,
    device: DeviceKey | None,
    password: str | None,
    now: datetime,
    known_schemas: Mapping[str, int],
    with_config: bool = False,
    config_name: str = CONFIG_FILE,
) -> RestoreResult:
    """Restore a backup file into `data_dir`. The platform must not run on it. When the
    password was needed, the device takes over the key of the file."""
    if platform_running(data_dir):
        raise BackupError("platform_running stop the platform before restoring")
    header, key_id, wrap = header_of(source)
    by_password = device is None or device.key_id != key_id
    key = open_key(source, device, password)
    try:
        data_dir.mkdir(parents=True, exist_ok=True)
    except OSError as error:
        raise BackupError(f"io_failed {type(error).__name__}") from None
    unpack = data_dir / UNPACK_DIR
    try:
        shutil.rmtree(unpack, ignore_errors=True)
        extract_package(source, unpack, key)
        done = restore_backup(
            unpack,
            data_dir,
            config_dir,
            now=now,
            known_schemas=known_schemas,
            with_config=with_config,
            config_name=config_name,
        )
        user_id, fingerprint = after_restore(data_dir, now, password if by_password else None)
        if by_password:
            created = str(header.get("created", ""))
            device_key = DeviceKey(key, key_id, wrap, user_id, fingerprint, created)
            try:
                save_device_key(data_dir, device_key)
            except OSError as error:
                raise BackupError(
                    f"key_not_restored {type(error).__name__}: the data is restored;"
                    " sign in once as the first operator"
                ) from None
    finally:
        shutil.rmtree(unpack, ignore_errors=True)
    return done
