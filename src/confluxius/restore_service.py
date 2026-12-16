"""The restore of the first setup: take the file, check it in the background, mark it for the
next start.

One thing at a time: an upload, then its check, then the confirmation. The password lives only
as long as the check. Writing and checking run in worker threads, so that the loop of the
platform (and with it the watchdog) is never held up.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import logging
import os
import shutil
import threading
from collections.abc import AsyncIterator, Mapping
from dataclasses import asdict
from pathlib import Path
from typing import BinaryIO

from confluxius.core.clock import Clock
from confluxius.core.tool_errors import ToolError
from confluxius.storage.backup import BackupError
from confluxius.storage.backup_package import ROOM_KEPT_FREE
from confluxius.storage.restore import KNOWN_SCHEMAS
from confluxius.storage.restore_pending import (
    PENDING_DIR,
    UPLOAD_NAME,
    check_upload,
    clear_outcome,
    confirm_pending,
    discard_pending,
    is_unfinished,
    pending_dir,
    read_outcome,
    read_pending,
)

log = logging.getLogger(__name__)

MAX_UPLOAD = 4 * 1024**3
# an upload from which nothing comes for this long is given up: a tunnel that broke leaves a
# half open connection for hours
IDLE_SECONDS = 60.0
_CHUNK = 1 << 20
_PART = ".part"
_BINARY = getattr(os, "O_BINARY", 0)
# what the first word of a failed check means for whoever uploaded the file
_PROBLEMS = {
    "password_wrong": "password_wrong",
    "not_a_backup": "not_a_backup",
    "version_too_new": "version_too_new",
    "schema_too_new": "schema_too_new",
    "no_space": "no_space",
    "damaged": "damaged",
    "too_large": "damaged",
    "manifest_invalid": "damaged",
    "checksum_mismatch": "damaged",
    "integrity_failed": "damaged",
    "file_missing": "damaged",
}


class RestoreRefused(ToolError):
    """`code`: restore_busy, restore_nothing, restore_failed, restore_unfinished, too_large,
    no_space, upload_interrupted."""


def _write(handle: BinaryIO, data: bytes) -> None:
    handle.write(data)


class RestoreService:
    def __init__(
        self,
        *,
        data_dir: Path,
        clock: Clock,
        version: str,
        known_schemas: Mapping[str, int] = KNOWN_SCHEMAS,
        max_upload: int = MAX_UPLOAD,
        idle_timeout: float = IDLE_SECONDS,
    ) -> None:
        self._data_dir = data_dir
        self._clock = clock
        self._version = version
        self._schemas = known_schemas
        self._max = max_upload
        self._idle = idle_timeout
        self._uploading = False
        self._abandoned = False  # an upload under way is to be given up
        self._length: int | None = None
        self._task: asyncio.Task[None] | None = None
        self._cancelled = threading.Event()
        self._problem: str | None = None
        self._closed = False
        self._changing = asyncio.Lock()  # the stage is being confirmed or removed

    # ---- state -----------------------------------------------------------------------

    @property
    def _checking(self) -> bool:
        return self._task is not None and not self._task.done()

    def _upload_path(self) -> Path:
        return pending_dir(self._data_dir) / UPLOAD_NAME

    def status(self) -> dict[str, object]:
        """state: idle | uploading | uploaded | checking | checked | confirmed"""
        info = None
        if self._uploading:
            state = "uploading"
        elif self._checking:
            state = "checking"
        elif (pending := read_pending(self._data_dir)) is not None:
            info, confirmed = asdict(pending[0]), pending[1]
            state = "confirmed" if confirmed else "checked"
        elif (self._data_dir / PENDING_DIR / UPLOAD_NAME).is_file():
            state = "uploaded"
        else:
            state = "idle"
        return {"state": state, "problem": self._problem, "info": info}

    def is_confirmed(self) -> bool:
        pending = read_pending(self._data_dir)
        return pending is not None and pending[1]

    def setup_summary(self) -> dict[str, object]:
        """What the setup page must know before anyone typed the code. `applied` tells that a
        backup was put in place that brought no users."""
        outcome = read_outcome(self._data_dir)
        failed = None if outcome is None or outcome.ok else outcome.problem
        applied = outcome is not None and outcome.ok
        return {"confirmed": self.is_confirmed(), "failed": failed, "applied": applied}

    async def setup_done(self) -> None:
        """A user was made by hand: what was uploaded is of no use any more."""
        with contextlib.suppress(RestoreRefused):  # a begun apply ends at the next start
            await self.discard()
        clear_outcome(self._data_dir)

    # ---- the upload ------------------------------------------------------------------

    def reserve_upload(self, length: int | None) -> None:
        """Ask for the place before a byte is read; what was uploaded or checked before is
        replaced. Raises RestoreRefused."""
        busy = self._closed or self._uploading or self._checking or self._changing.locked()
        if busy or self.is_confirmed():
            raise RestoreRefused("restore_busy")
        if length is not None and length > self._max:
            raise RestoreRefused("too_large")
        discard_pending(self._data_dir)
        clear_outcome(self._data_dir)
        self._problem = None
        self._check_room(length or 0)
        self._uploading, self._abandoned, self._length = True, False, length

    def _check_room(self, coming: int) -> None:
        """The running platform goes on recording: it keeps its room."""
        if shutil.disk_usage(self._data_dir).free < coming + ROOM_KEPT_FREE:
            raise RestoreRefused("no_space")

    async def upload(self, chunks: AsyncIterator[bytes]) -> None:
        """Take the file of a reserved upload. Raises RestoreRefused; nothing stays behind
        a failure."""
        if not self._uploading:
            raise RestoreRefused("restore_nothing")
        complete = False
        try:
            final = self._upload_path()
            part = final.with_name(final.name + _PART)
            await self._receive(chunks, part)
            if self._abandoned:  # given up while the last piece was written
                raise RestoreRefused("upload_interrupted")
            os.replace(part, final)
            complete = True
        except OSError as error:
            code = "no_space" if error.errno == errno.ENOSPC else "upload_interrupted"
            raise RestoreRefused(code) from None
        finally:
            if not complete:
                discard_pending(self._data_dir)
            self._uploading = False

    async def _receive(self, chunks: AsyncIterator[bytes], part: Path) -> None:
        out = await asyncio.to_thread(_open_part, part)
        received = 0
        waiting = bytearray()
        with out:
            source = aiter(chunks)
            while True:
                try:
                    chunk = await asyncio.wait_for(anext(source), self._idle)
                except StopAsyncIteration:
                    break
                except Exception:  # noqa: BLE001 - whatever the connection does when it breaks
                    raise RestoreRefused("upload_interrupted") from None
                received += len(chunk)
                if received > self._max:
                    raise RestoreRefused("too_large")
                if self._abandoned:
                    raise RestoreRefused("upload_interrupted")
                waiting += chunk
                if len(waiting) >= _CHUNK:
                    self._check_room(len(waiting))
                    await asyncio.to_thread(_write, out, bytes(waiting))
                    waiting.clear()
            if self._abandoned or (self._length is not None and received != self._length):
                raise RestoreRefused("upload_interrupted")
            await asyncio.to_thread(_write, out, bytes(waiting))

    # ---- the check -------------------------------------------------------------------

    def start_check(self, password: str) -> None:
        state = self.status()["state"]
        if self._closed or self._changing.locked() or state in ("uploading", "checking"):
            raise RestoreRefused("restore_busy")
        if state != "uploaded":
            raise RestoreRefused("restore_nothing")
        self._problem = None
        self._cancelled = threading.Event()
        self._task = asyncio.get_running_loop().create_task(
            self._check(password, self._cancelled), name="restore-check"
        )

    async def _check(self, password: str, cancelled: threading.Event) -> None:
        try:
            await asyncio.to_thread(
                check_upload,
                self._data_dir,
                password,
                program_version=self._version,
                known_schemas=self._schemas,
                cancelled=cancelled,
            )
        except BackupError as error:
            self._check_failed(str(error))
        except Exception as error:  # noqa: BLE001 - the page must learn that it ended
            self._check_failed(f"restore_failed {type(error).__name__}")

    def _check_failed(self, message: str) -> None:
        word = message.split()[0].rstrip(":")
        if word == "cancelled":
            discard_pending(self._data_dir)
            return
        self._problem = _PROBLEMS.get(word, "restore_failed")
        log.warning("the uploaded backup was refused: %s", message)
        if self._problem != "password_wrong":  # that one is tried again without a new upload
            discard_pending(self._data_dir)

    # ---- after the check -------------------------------------------------------------

    async def confirm(self) -> None:
        """What was checked is to be applied at the next start."""
        async with self._changing:
            if self.status()["state"] != "checked":
                raise RestoreRefused("restore_nothing")
            try:
                await asyncio.to_thread(confirm_pending, self._data_dir)
            except BackupError:
                raise RestoreRefused("restore_nothing") from None
            except OSError as error:
                code = "no_space" if error.errno == errno.ENOSPC else "restore_failed"
                log.warning("the restore could not be confirmed: %s", error)
                raise RestoreRefused(code) from None

    async def discard(self) -> None:
        """Give up whatever there is: an upload, a check, a staged restore. What an apply has
        begun cannot be given up. Raises RestoreRefused."""
        self._abandoned = True
        await self._stop_check(None)
        self._problem = None
        if self._uploading:  # it removes its own file
            return
        async with self._changing:
            if is_unfinished(self._data_dir):
                raise RestoreRefused("restore_unfinished")
            await asyncio.to_thread(discard_pending, self._data_dir)

    async def close(self, timeout: float) -> None:
        """The platform stops: end a check within `timeout` seconds. What was confirmed
        stays for the next start."""
        self._closed = True
        self._abandoned = True
        await self._stop_check(max(timeout, 0.0))

    async def _stop_check(self, timeout: float | None) -> None:
        self._cancelled.set()
        task = self._task
        if task is None or task.done():
            return
        done, _ = await asyncio.wait({task}, timeout=timeout)
        if not done:
            log.warning("the check of a restore did not stop in time")
        with contextlib.suppress(asyncio.CancelledError):
            if done:
                task.result()


def _open_part(part: Path) -> BinaryIO:
    """The upload file, only for the owner (0600), opened outside the event loop."""
    handle = os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | _BINARY, 0o600)
    return os.fdopen(handle, "wb")
