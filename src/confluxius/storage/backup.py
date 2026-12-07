"""A consistent copy of the data of a running platform.

The databases are copied with SQLite's online backup (a read-only connection of its own, in
slices with pauses: the writer of the platform is not blocked), checked, and written to a
directory that only gets its final name once everything is complete. An abort never leaves a
directory that looks like a valid backup.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sqlite3
import threading
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from confluxius.core.layout import DEVICE_PROFILE_DIR

MANIFEST = "manifest.json"
BACKUP_PREFIX = "confluxius-backup-"
FORMAT_VERSION = 1
DATABASES = ("confluxius.db", "closings.db", "config.db", "commands.db", "auth.db", "series.db")
CONFIG_COPY_DIR = "config-backup"
CONFIG_FILE = "confluxius.yaml"
SECRETS_FILE = "secrets.yaml"
_TMP = ".tmp"
_PART = ".part"  # a file that is still being written
_BLOCK = 1 << 20


class BackupError(Exception):
    """`str(error)` starts with a keyword (`source_damaged`, `target_inside_data_dir`, ...)."""


@dataclass(frozen=True, slots=True)
class BackupFile:
    name: str
    size: int
    sha256: str
    user_version: int | None  # None for what is no database


@dataclass(frozen=True, slots=True)
class BackupResult:
    path: Path
    files: list[BackupFile]
    excluded: list[str]
    seconds: float
    damaged: list[str]  # databases left out because the source is damaged


def stop_if(cancelled: threading.Event | None) -> None:
    """Asked between the steps of a backup: a set event ends it with `cancelled`."""
    if cancelled is not None and cancelled.is_set():
        raise BackupError("cancelled")


def sha256_of(path: Path, cancelled: threading.Event | None = None) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while block := handle.read(_BLOCK):
            stop_if(cancelled)
            digest.update(block)
    return digest.hexdigest()


def _inside(path: Path, folder: Path) -> bool:
    try:
        path.resolve().relative_to(folder.resolve())
    except ValueError:
        return False
    return True


def _free_name(target: Path, stem: str) -> str:
    name, number = stem, 1
    while (target / name).exists() or (target / f"{name}{_TMP}").exists():
        number += 1
        name = f"{stem}-{number}"
    return name


def _copy_database(
    source: Path,
    destination: Path,
    pages: int,
    pause_ms: int,
    cancelled: threading.Event | None = None,
) -> int:
    """Copy one database; returns the schema version. Raises BackupError. A stop is looked
    at between the steps and between the pages; one step of SQLite runs to its end."""
    stop_if(cancelled)
    try:
        src = sqlite3.connect(f"{source.resolve().as_uri()}?mode=ro", uri=True, timeout=5.0)
    except sqlite3.Error as error:
        raise BackupError(f"source_unreadable {source.name}: {error}") from None
    try:
        try:
            verdict = src.execute("PRAGMA quick_check").fetchone()[0]
        except sqlite3.Error as error:
            raise BackupError(f"source_damaged {source.name}: {error}") from None
        if verdict != "ok":
            raise BackupError(f"source_damaged {source.name}: {verdict}")
        stop_if(cancelled)
        part = destination.with_name(destination.name + _PART)
        dst = sqlite3.connect(part)
        try:
            if pages <= 0:
                src.backup(dst)  # one step: a consistent snapshot, never restarted
            else:

                def pause(status: int, remaining: int, total: int) -> None:
                    stop_if(cancelled)
                    time.sleep(pause_ms / 1000)  # Connection.backup's own sleep only waits on BUSY

                src.backup(dst, pages=pages, progress=pause)
            stop_if(cancelled)
            verdict = dst.execute("PRAGMA integrity_check").fetchone()[0]
            version = int(dst.execute("PRAGMA user_version").fetchone()[0])
        except sqlite3.Error as error:
            raise BackupError(f"copy_failed {source.name}: {error}") from None
        finally:
            dst.close()
        if verdict != "ok":
            raise BackupError(f"copy_damaged {source.name}: {verdict}")
        part.replace(destination)
        return version
    finally:
        src.close()


def create_backup(
    data_dir: Path,
    config_dir: Path,
    target: Path,
    *,
    now: datetime,
    version: str,
    include_secrets: bool = False,
    pages: int = 0,
    pause_ms: int = 20,
    create_target: bool = False,
) -> BackupResult:
    """Back up the databases of `data_dir` and the configuration into a new directory below
    `target`. Synchronous: run it in a worker thread when the platform is running."""
    started = time.monotonic()
    prepare_target(target, data_dir, create_target)
    stem = BACKUP_PREFIX + now.astimezone(UTC).strftime("%Y%m%dT%H%M%SZ")
    name = _free_name(target, stem)
    work = target / f"{name}{_TMP}"
    try:
        work.mkdir()
        files, excluded, damaged = fill_backup(
            data_dir,
            config_dir,
            work,
            now=now,
            version=version,
            include_secrets=include_secrets,
            pages=pages,
            pause_ms=pause_ms,
        )
        final = target / name
        work.rename(final)
    except BaseException as error:
        shutil.rmtree(work, ignore_errors=True)
        if isinstance(error, OSError):
            raise BackupError(f"io_failed {type(error).__name__}") from None
        raise
    return BackupResult(final, files, excluded, round(time.monotonic() - started, 3), damaged)


def fill_backup(
    data_dir: Path,
    config_dir: Path,
    work: Path,
    *,
    now: datetime,
    version: str,
    include_secrets: bool = False,
    pages: int = 0,
    pause_ms: int = 20,
    cancelled: threading.Event | None = None,
    config_name: str = CONFIG_FILE,
) -> tuple[list[BackupFile], list[str], list[str]]:
    """Put the databases, the configuration and the manifest into the empty folder `work`;
    returns (files, excluded names, damaged databases). `config_name` is what the
    configuration file in use is called; in the backup it is always `confluxius.yaml`."""
    files: list[BackupFile] = []
    excluded: list[str] = []
    damaged = _copy_databases(data_dir, work, (pages, pause_ms), files, excluded, cancelled)
    if damaged and not files:
        raise BackupError(f"source_damaged {', '.join(damaged)}")
    sources = {CONFIG_FILE: config_dir / config_name, SECRETS_FILE: config_dir / SECRETS_FILE}
    _copy_configuration(data_dir, sources, work, include_secrets, files, excluded)
    _copy_device_profiles(config_dir / DEVICE_PROFILE_DIR, work, files)
    manifest = {
        "format": FORMAT_VERSION,
        "created": now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "version": version,
        "files": {
            f.name: {"size": f.size, "sha256": f.sha256, "user_version": f.user_version}
            for f in files
        },
        "excluded": excluded,
        "damaged": damaged,
    }
    part = work / (MANIFEST + _PART)
    part.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    part.replace(work / MANIFEST)
    return files, excluded, damaged


def prepare_target(target: Path, data_dir: Path, create_target: bool) -> None:
    """The target must lie outside the data directory and exist (or be made)."""
    if _inside(target, data_dir):
        raise BackupError("target_inside_data_dir the target must lie outside the data directory")
    if create_target:
        try:
            target.mkdir(parents=True, exist_ok=True)
        except OSError as error:
            raise BackupError(f"target_unusable {type(error).__name__}") from None
    elif not target.is_dir():
        # an unmounted stick must not silently turn into a directory on the system disk
        raise BackupError("target_missing the target directory does not exist")


def _copy_databases(
    data_dir: Path,
    work: Path,
    pace: tuple[int, int],
    files: list[BackupFile],
    excluded: list[str],
    cancelled: threading.Event | None = None,
) -> list[str]:
    """Copy the databases into `work`, adding to `files` and `excluded`; returns the damaged
    ones. `pace`: pages per step and the pause between steps in ms."""
    pages, pause_ms = pace
    damaged: list[str] = []
    for database in DATABASES:
        source = data_dir / database
        if not source.exists():
            excluded.append(database)
            continue
        try:
            user_version = _copy_database(source, work / database, pages, pause_ms, cancelled)
        except BackupError as error:
            if not str(error).startswith("source_damaged"):
                raise
            damaged.append(database)  # the healthy databases are still worth saving
            continue
        copy = work / database
        checksum = sha256_of(copy, cancelled)
        files.append(BackupFile(database, copy.stat().st_size, checksum, user_version))
    return damaged


def _copy_configuration(
    data_dir: Path,
    sources: Mapping[str, Path],
    work: Path,
    include_secrets: bool,
    files: list[BackupFile],
    excluded: list[str],
) -> None:
    """Copy the configuration copies of the data directory and the configuration files (the
    secrets only if wanted) into `work`, adding to `files` and `excluded`."""
    folder = data_dir / CONFIG_COPY_DIR
    if folder.is_dir():
        shutil.copytree(folder, work / CONFIG_COPY_DIR)
        for item in sorted((work / CONFIG_COPY_DIR).rglob("*")):
            if item.is_file():
                relative = item.relative_to(work).as_posix()
                files.append(BackupFile(relative, item.stat().st_size, sha256_of(item), None))
    for plain, wanted in ((CONFIG_FILE, True), (SECRETS_FILE, include_secrets)):
        source = sources[plain]
        if not source.is_file():
            continue
        if not wanted:
            excluded.append(plain)
            continue
        shutil.copy2(source, work / plain)
        files.append(BackupFile(plain, source.stat().st_size, sha256_of(work / plain), None))


def _copy_device_profiles(folder: Path, work: Path, files: list[BackupFile]) -> None:
    """Copy the profile files of the devices, those put aside included: only plain files with
    a name a restore accepts, and nothing half written."""
    if not folder.is_dir() or folder.is_symlink():
        return
    for source in sorted(folder.iterdir()):
        name = source.name
        if source.is_symlink() or not source.is_file() or name.endswith(_PART):
            continue
        if ":" in name or "\\" in name:
            continue
        target = work / DEVICE_PROFILE_DIR / name
        target.parent.mkdir(exist_ok=True)
        shutil.copy2(source, target)
        relative = f"{DEVICE_PROFILE_DIR}/{name}"
        files.append(BackupFile(relative, target.stat().st_size, sha256_of(target), None))


def read_manifest(path: Path) -> dict:
    """The manifest of a backup directory; checks only that it is ours."""
    try:
        manifest = json.loads((path / MANIFEST).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise BackupError(f"manifest_invalid no readable {MANIFEST} in {path.name}") from None
    if (
        not isinstance(manifest, dict)
        or manifest.get("format") != FORMAT_VERSION
        or not isinstance(manifest.get("files"), dict)
    ):
        raise BackupError(f"manifest_invalid unknown format in {path.name}")
    return manifest


def list_backups(target: Path) -> list[Path]:
    """The backups of this platform below `target` (directories with a readable manifest),
    oldest first."""
    found = []
    try:
        entries = sorted(target.iterdir())
    except OSError:
        return []
    for entry in entries:
        if not entry.is_dir() or not entry.name.startswith(BACKUP_PREFIX):
            continue
        if entry.name.endswith(_TMP):
            continue
        try:
            read_manifest(entry)
        except BackupError:
            continue
        found.append(entry)
    return found


def prune_backups(target: Path, keep: int) -> list[Path]:
    """Remove the oldest backups beyond the newest `keep`; foreign directories stay."""
    backups = list_backups(target)
    removed = backups[: max(0, len(backups) - keep)]
    for path in removed:
        shutil.rmtree(path)
    return removed
