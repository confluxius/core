"""A restore that is checked now and applied at the next start (first setup).

The uploaded file lies in a folder of its own below the data directory. `check_upload` unpacks
and checks it there and puts the key of the file beside it: the password is needed only now and
is never written down. After `confirm_pending` the next start calls `apply_pending` before it
reads the configuration or opens a database. An apply that was killed is done again; the stage
is only removed once the restore has ended, one way or the other.
"""

from __future__ import annotations

import contextlib
import errno
import json
import logging
import os
import shutil
import sqlite3
import threading
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path

from packaging.version import InvalidVersion, Version

from confluxius.core.credentials import verify_password
from confluxius.storage import auth as auth_store
from confluxius.storage.backup import (
    CONFIG_FILE,
    DATABASES,
    SECRETS_FILE,
    BackupError,
    stop_if,
)
from confluxius.storage.backup_key import (
    DeviceKey,
    KeyFileError,
    fingerprint_of,
    load_device_key,
    save_device_key,
    unwrap_key,
)
from confluxius.storage.backup_package import (
    after_restore,
    extract_package,
    header_of,
    io_problem,
)
from confluxius.storage.commands import iso
from confluxius.storage.restore import (
    platform_running,
    restore_backup,
    sync_dir,
    undo_restore,
    verify_backup,
)

log = logging.getLogger(__name__)

PENDING_DIR = "restore-pending"
UPLOAD_NAME = "upload.cfxbackup"
OUTCOME_FILE = "restore-outcome.json"
MAX_ATTEMPTS = 3
_UNPACKED = "unpacked"
_JOURNAL = "journal.json"  # what an apply has moved
_STATE = "pending.json"


@dataclass(frozen=True, slots=True)
class PendingInfo:
    created: str
    version: str
    databases: list[str]
    missing: list[str]  # left out of the backup: damaged then, or no users at all
    configuration: bool
    secrets: bool
    operators: list[str]


@dataclass(frozen=True, slots=True)
class Outcome:
    ok: bool
    problem: str  # "" when ok


def pending_dir(data_dir: Path) -> Path:
    """The folder of a pending restore, made for the owner only."""
    folder = data_dir / PENDING_DIR
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    folder.chmod(0o700)
    return folder


def _write_json(path: Path, body: Mapping[str, object]) -> None:
    """In one step, for the owner only."""
    part = path.with_name(path.name + ".part")
    part.unlink(missing_ok=True)
    handle = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        json.dump(body, out)
        out.flush()
        os.fsync(out.fileno())
    os.replace(part, path)
    sync_dir(path.parent)


def _read_state(folder: Path) -> dict | None:
    try:
        state = json.loads((folder / _STATE).read_text(encoding="utf-8"))
        PendingInfo(**state["info"])
        if not isinstance(state["confirmed"], bool) or not isinstance(state["applying"], bool):
            return None
        int(state["attempts"])
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None
    return state


def _forget_stage(folder: Path) -> None:
    """Everything a check made; the upload stays."""
    shutil.rmtree(folder / _UNPACKED, ignore_errors=True)
    for path in folder.glob("*"):
        if path.name != UPLOAD_NAME:
            with contextlib.suppress(OSError):
                path.unlink()


def _check_version(header: Mapping, program_version: str) -> str:
    try:
        made_with = str(header["version"])
        newer = Version(made_with) > Version(program_version)
    except (KeyError, InvalidVersion):
        raise BackupError("damaged unreadable program version") from None
    if newer:
        raise BackupError(f"version_too_new {made_with}")
    return made_with


def _users_of(unpacked: Path, password: str) -> tuple[int, str, list[str]]:
    """(id of the first operator, fingerprint of that password hash if `password` is the one
    for it, names of the active operators) of the users in the unpacked backup."""
    path = unpacked / auth_store.AUTH_DB
    if not path.exists():
        return 0, "", []
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
        try:
            first = auth_store.first_operator(conn)
            users = auth_store.list_users(conn)
        finally:
            conn.close()
    except sqlite3.Error as error:
        raise BackupError(f"integrity_failed {path.name}: {error}") from None
    names = [u.name for u in users if u.role == "operator" and not u.disabled]
    if first is None:
        return 0, "", names
    fits = verify_password(password, first.password)
    return first.id, fingerprint_of(first.password) if fits else "", names


def check_upload(
    data_dir: Path,
    password: str,
    *,
    program_version: str,
    known_schemas: Mapping[str, int],
    cancelled: threading.Event | None = None,
) -> PendingInfo:
    """Unpack and check the uploaded file and stage it. Nothing outside the folder of the
    pending restore changes; after a failure only the upload is left there. Synchronous and
    slow: run it in a worker thread."""
    folder = pending_dir(data_dir)
    upload = folder / UPLOAD_NAME
    _forget_stage(folder)
    try:
        header, key_id, wrap = header_of(upload)
        made_with = _check_version(header, program_version)
        stop_if(cancelled)
        try:
            key = unwrap_key(wrap, key_id, password)
        except KeyFileError as error:
            raise BackupError(str(error)) from None
        unpacked = folder / _UNPACKED
        extract_package(upload, unpacked, key, cancelled=cancelled)
        manifest = verify_backup(unpacked, known_schemas=known_schemas, cancelled=cancelled)
        stop_if(cancelled)
        user_id, fingerprint, operators = _users_of(unpacked, password)
        created = str(header.get("created", ""))
        save_device_key(folder, DeviceKey(key, key_id, wrap, user_id, fingerprint, created))
        files = manifest["files"]
        databases = [name for name in DATABASES if name in files]
        missing = [str(name) for name in manifest.get("damaged", [])]
        if auth_store.AUTH_DB not in files and auth_store.AUTH_DB not in missing:
            missing.append(auth_store.AUTH_DB)
        info = PendingInfo(
            created=created,
            version=made_with,
            databases=databases,
            missing=missing,
            configuration=CONFIG_FILE in files,
            secrets=SECRETS_FILE in files,
            operators=operators,
        )
        _write_json(
            folder / _STATE,
            {"info": asdict(info), "confirmed": False, "applying": False, "attempts": 0},
        )
        upload.unlink()
    except OSError as error:
        _forget_stage(folder)
        raise io_problem(error) from None
    except BaseException:
        _forget_stage(folder)
        raise
    return info


def read_pending(data_dir: Path) -> tuple[PendingInfo, bool] | None:
    """(what is staged, whether it was confirmed), or None."""
    state = _read_state(data_dir / PENDING_DIR)
    if state is None:
        return None
    return PendingInfo(**state["info"]), state["confirmed"]


def confirm_pending(data_dir: Path) -> None:
    """The staged restore is to be applied at the next start."""
    folder = data_dir / PENDING_DIR
    state = _read_state(folder)
    if state is None:
        raise BackupError("nothing_pending")
    _write_json(folder / _STATE, {**state, "confirmed": True})


def discard_pending(data_dir: Path) -> None:
    folder = data_dir / PENDING_DIR
    with contextlib.suppress(OSError):  # first: half removed must never be applied
        (folder / _STATE).unlink(missing_ok=True)
        sync_dir(folder)
    shutil.rmtree(folder, ignore_errors=True)


def is_unfinished(data_dir: Path) -> bool:
    """An apply moved things and has not ended: only the next start may touch the stage."""
    return (data_dir / PENDING_DIR / _JOURNAL).exists()


def read_outcome(data_dir: Path) -> Outcome | None:
    """How the last apply ended, or None."""
    try:
        body = json.loads((data_dir / OUTCOME_FILE).read_text(encoding="utf-8"))
        return Outcome(bool(body["ok"]), str(body["problem"]))
    except (OSError, ValueError, KeyError, TypeError, RecursionError):
        return None


def clear_outcome(data_dir: Path) -> None:
    with contextlib.suppress(OSError):
        (data_dir / OUTCOME_FILE).unlink(missing_ok=True)


def _record(data_dir: Path, problem: str, now: datetime) -> Outcome:
    outcome = Outcome(not problem, problem)
    with contextlib.suppress(OSError):
        _write_json(data_dir / OUTCOME_FILE, {**asdict(outcome), "at": iso(now)})
    return outcome


def _end(data_dir: Path, problem: str, now: datetime) -> Outcome:
    discard_pending(data_dir)
    return _record(data_dir, problem, now)


def _undone(journal: Path, data_dir: Path, config_dir: Path) -> bool:
    try:
        undo_restore(journal, data_dir, config_dir)
    except OSError:
        log.exception("the state before the restore could not be brought back")
        return False
    return True


def _has_users(data_dir: Path) -> bool:
    path = data_dir / auth_store.AUTH_DB
    if not path.exists():
        return False
    try:
        conn = sqlite3.connect(path)
        try:
            return auth_store.user_count(conn) > 0
        finally:
            conn.close()
    except sqlite3.Error:
        return False  # unreadable: the platform could not sign anyone in either


def apply_pending(
    data_dir: Path,
    config_dir: Path,
    *,
    now: datetime,
    known_schemas: Mapping[str, int],
    config_name: str = CONFIG_FILE,
) -> Outcome | None:
    """Put a confirmed restore in place; None if there was none to apply. The platform must
    not have opened a database of `data_dir`. What was staged but never confirmed is removed."""
    folder = data_dir / PENDING_DIR
    if not folder.exists():
        return None
    state = _read_state(folder)
    if state is None or not state["confirmed"]:
        discard_pending(data_dir)
        return None
    # once begun, the users in place may be those of the backup itself
    if not state["applying"] and _has_users(data_dir):
        return _end(data_dir, "already_set_up", now)
    if platform_running(data_dir):
        return _record(data_dir, "platform_running", now)
    journal = folder / _JOURNAL
    # an attempt that was broken off left a half state: back to where it began
    if not _undone(journal, data_dir, config_dir):
        return _record(data_dir, "restore_failed", now)
    if state["attempts"] >= MAX_ATTEMPTS:
        return _end(data_dir, "restore_failed", now)
    return _attempt(
        data_dir, config_dir, state, now=now, known_schemas=known_schemas, config_name=config_name
    )


def _problem_of(error: Exception) -> str:
    """The first word of a refusal, or "" if the error has none to give."""
    if isinstance(error, BackupError):
        return str(error).split()[0].rstrip(":")
    full = isinstance(error, OSError) and error.errno == errno.ENOSPC
    return "no_space" if full else ""


def _attempt(
    data_dir: Path,
    config_dir: Path,
    state: Mapping,
    *,
    now: datetime,
    known_schemas: Mapping[str, int],
    config_name: str,
) -> Outcome:
    """One try to put the confirmed stage in place; all of it or nothing."""
    folder = data_dir / PENDING_DIR
    journal = folder / _JOURNAL
    try:
        _write_json(folder / _STATE, {**state, "applying": True, "attempts": state["attempts"] + 1})
        key = load_device_key(folder)
        restore_backup(
            folder / _UNPACKED,
            data_dir,
            config_dir,
            now=now,
            known_schemas=known_schemas,
            with_config=True,
            journal=journal,
            config_name=config_name,
        )
        after_restore(data_dir, now, None)  # the old sign-ins end
        if key is not None:
            save_device_key(data_dir, key)
    except Exception as error:  # noqa: BLE001 - the platform starts all the same
        problem = _problem_of(error)
        log.warning("applying the restore failed: %s", error)
        # all or nothing; if the old state cannot be brought back now, the next start tries
        if not _undone(journal, data_dir, config_dir):
            return _record(data_dir, problem or "restore_failed", now)
        return _end(data_dir, problem or "restore_failed", now)
    return _end(data_dir, "", now)
