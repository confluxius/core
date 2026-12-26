"""SQLite behind a narrow interface, owned by one dedicated thread.

The connection is created, used and closed only in the writer thread; the event
loop hands work over with submit() (fire and forget, batched into one
transaction) or call() (awaits a result). Opening checks integrity, moves a
damaged file aside and starts empty (emergency path), refuses a schema newer
than this program knows, and runs the pending migrations atomically.
"""

from __future__ import annotations

import asyncio
import logging
import queue
import sqlite3
import threading
from collections.abc import Callable, Iterator, Sequence
from concurrent.futures import Future, InvalidStateError
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import TypeVar

from confluxius.storage.migrations import MIGRATIONS

log = logging.getLogger(__name__)

T = TypeVar("T")
Work = Callable[[sqlite3.Connection], object]

MAX_BATCH = 500
_NOT_OPEN = "database is not open"


@dataclass(slots=True, eq=False)
class _Tracked:
    """A queued write that wants to learn its final outcome."""

    work: Work
    done: Callable[[BaseException | None], None]

    def __call__(self, conn: sqlite3.Connection) -> object:
        return self.work(conn)


def _notify(work: Work, error: BaseException | None) -> None:
    if isinstance(work, _Tracked):
        try:
            work.done(error)
        except Exception:
            log.exception("database: a write callback failed")


@contextmanager
def transaction_block(conn: sqlite3.Connection) -> Iterator[None]:
    """BEGIN IMMEDIATE ... COMMIT around a `with` block. Whatever ends it otherwise, a COMMIT
    that fails included, rolls back: a transaction left open would refuse every later one."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    finally:
        if conn.in_transaction:
            conn.execute("ROLLBACK")


def transaction(work: Callable[[sqlite3.Connection], T]) -> Callable[[sqlite3.Connection], T]:
    """Wrap work for Database.call in BEGIN IMMEDIATE ... COMMIT, ROLLBACK on any error."""

    def run(conn: sqlite3.Connection) -> T:
        with transaction_block(conn):
            return work(conn)

    return run


class SchemaTooNew(Exception):
    def __init__(self, found: int, supported: int) -> None:
        super().__init__(f"database schema {found} is newer than supported {supported}")
        self.found = found
        self.supported = supported


@dataclass(frozen=True, slots=True)
class OpenResult:
    version: int
    recovered_from: Path | None  # where the damaged file was moved, if it was


@dataclass(slots=True, eq=False)
class _Run:
    """Everything one database thread owns. A reopened database gets a fresh one, so a
    stuck old thread can never touch the queue, connection or end event of its successor."""

    queue: queue.SimpleQueue[tuple[Work, Future | None] | None] = field(
        default_factory=queue.SimpleQueue
    )
    ended: threading.Event = field(default_factory=threading.Event)  # set as the very last action
    conn: sqlite3.Connection | None = None


class Database:
    def __init__(
        self,
        path: Path,
        *,
        migrations: Sequence[str] = MIGRATIONS,
        lock_timeout: float = 5.0,
        thread_name: str = "confluxius-db",
        recover: bool = True,
        synchronous: str = "NORMAL",
        throwaway: bool = False,
    ) -> None:
        if synchronous not in ("NORMAL", "FULL"):
            raise ValueError(f"synchronous must be NORMAL or FULL, not {synchronous!r}")
        self.path = path
        self._synchronous = synchronous  # FULL for files that are an audit trail
        self._throwaway = throwaway  # of a connection test: its creation is no news
        self.thread_name = thread_name
        self.lock_timeout = lock_timeout
        self._recover = recover  # False: a damaged file raises and stays where it is
        self.failed_writes = 0
        self._migrations = tuple(migrations)
        self._run: _Run | None = None  # the run that accepts work
        self._closing: _Run | None = None  # the run a close() is waiting for

    async def open(self, now: datetime) -> OpenResult:
        """Start the thread and open the file. Raises SchemaTooNew or sqlite3.Error."""
        if self._run is not None:
            raise RuntimeError("database already open")
        run = self._run = _Run()
        threading.Thread(
            target=self._serve, args=(run,), name=self.thread_name, daemon=True
        ).start()
        try:
            return await self._call_raw(run, lambda _: self._open(run, now))
        except BaseException:
            await self.close()
            raise

    def submit(
        self, work: Work, *, done: Callable[[BaseException | None], None] | None = None
    ) -> None:
        """Queue a write. It runs in a transaction together with other queued writes.

        `done` is called once in the database thread when the outcome is final: None once the
        write is committed, otherwise its error. A write may run twice (its batch failed
        because of another write and is retried one by one); only the last run counts.
        """
        run = self._run
        if run is None:
            raise RuntimeError(_NOT_OPEN)
        run.queue.put((work if done is None else _Tracked(work, done), None))

    async def call(self, work: Callable[[sqlite3.Connection], T]) -> T:
        """Run work in the database thread after all queued writes and return its result."""
        run = self._run
        if run is None or run.conn is None:
            raise RuntimeError(_NOT_OPEN)
        return await self._call_raw(run, work)

    async def close(self, timeout: float | None = None) -> bool:
        """Finish queued writes, close the connection, end the thread.

        Returns False if the thread did not end within timeout seconds; it then stays behind
        as a daemon thread. A close() while another one is still waiting waits for the same end.
        After a timed-out close and a reopen, a later close waits only for the newest run, and
        failed_writes may still be increased by a stuck old thread.
        """
        run, self._run = self._run, None
        if run is not None:
            self._closing = run
            run.queue.put(None)
        else:
            run = self._closing
            if run is None:
                return True
        if run.ended.is_set():
            return True
        # Not the default executor: asyncio.run() waits for its workers at exit, which would
        # hang with a stuck database thread. A daemon helper resolves a loop future instead;
        # it gives up after the timeout itself, so it never outlives a close() for good.
        loop = asyncio.get_running_loop()
        result: asyncio.Future[bool] = loop.create_future()

        def resolve(value: bool) -> None:
            if not result.done():
                result.set_result(value)

        def watch() -> None:
            value = run.ended.wait(timeout)
            try:
                loop.call_soon_threadsafe(resolve, value)
            except RuntimeError:  # the loop is already closed
                pass

        threading.Thread(target=watch, name="confluxius-db-close", daemon=True).start()
        try:
            ended = await result
        finally:
            result.cancel()
        if not ended:
            log.error("database thread did not end within %.1f s", timeout)
        return ended

    def size_bytes(self) -> int:
        """Total size of the database file and its WAL and shared-memory files."""
        total = 0
        for suffix in ("", "-wal", "-shm"):
            try:
                total += Path(f"{self.path}{suffix}").stat().st_size
            except FileNotFoundError:
                pass
        return total

    # --- inside the database thread -------------------------------------------------

    async def _call_raw(self, run: _Run, work: Callable[[sqlite3.Connection], T]) -> T:
        future: Future = Future()
        run.queue.put((work, future))
        return await asyncio.wrap_future(future)

    def _write_batch(self, run: _Run, first: Work) -> bool:
        """Write `first` and the writes queued behind it in one batch; a read that is queued
        among them is answered after the writes before it. True when the stop marker came."""
        batch = [first]
        stop = False
        while len(batch) < MAX_BATCH:
            try:
                nxt = run.queue.get_nowait()
            except queue.Empty:
                break
            if nxt is None:
                stop = True
                break
            if nxt[1] is not None:
                self._write(run, batch)
                batch = []
                self._answer(run, *nxt)
                continue
            batch.append(nxt[0])
        if batch:
            self._write(run, batch)
        return stop

    def _serve(self, run: _Run) -> None:
        try:
            while True:
                item = run.queue.get()
                if item is None:
                    return
                work, future = item
                if future is not None:
                    self._answer(run, work, future)
                    continue
                if self._write_batch(run, work):
                    return
        finally:
            try:
                self._shut_down(run)
            finally:
                run.ended.set()  # even if closing the connection or the drain raised

    @staticmethod
    def _shut_down(run: _Run) -> None:
        try:
            if run.conn is not None:
                try:
                    run.conn.close()
                except Exception as error:  # noqa: BLE001 - the thread must still end cleanly
                    log.error("closing the database connection failed: %s", type(error).__name__)
        finally:
            run.conn = None
            while True:
                try:
                    item = run.queue.get_nowait()
                except queue.Empty:
                    break
                if item is not None and item[1] is not None:
                    try:
                        item[1].set_exception(RuntimeError("database is closed"))
                    except InvalidStateError:  # cancelled or answered meanwhile
                        pass

    @staticmethod
    def _answer(run: _Run, work: Work, future: Future) -> None:
        if not future.set_running_or_notify_cancel():
            return
        try:
            future.set_result(work(run.conn))
        except BaseException as error:  # noqa: BLE001 - handed to the awaiting coroutine
            future.set_exception(error)

    def _write(self, run: _Run, batch: list[Work]) -> None:
        if run.conn is None:
            self.failed_writes += len(batch)
            log.error("database write dropped: %s", _NOT_OPEN)
            for work in batch:
                _notify(work, RuntimeError(_NOT_OPEN))
            return
        try:
            self._transaction(run.conn, batch)
        except BaseException:  # noqa: BLE001 - a failing write must never end the database thread
            # Find the failing write; the others must not be lost with it. Any error,
            # not only sqlite3.Error: a broken work function must not end the thread.
            for work in batch:
                try:
                    self._transaction(run.conn, [work])
                except BaseException as error:  # noqa: BLE001 - a failing write must never end the database thread
                    self.failed_writes += 1
                    log.error("database write failed: %s", type(error).__name__)
                    _notify(work, error)
                else:
                    _notify(work, None)
        else:
            for work in batch:
                _notify(work, None)

    @staticmethod
    def _transaction(conn: sqlite3.Connection, batch: list[Work]) -> None:
        conn.execute("BEGIN")
        try:
            for work in batch:
                work(conn)
            conn.execute("COMMIT")
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise

    def _open(self, run: _Run, now: datetime) -> OpenResult:
        recovered = None
        try:
            conn = self._connect()
        except sqlite3.OperationalError:
            raise  # locked, missing permissions, unreadable: not damage, never move it
        except sqlite3.DatabaseError as error:
            if not self._recover:
                raise
            log.error("database %s is damaged (%s); starting empty", self.path, error)
            recovered = self._move_aside(now)
            conn = self._connect()
        run.conn = conn
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version > len(self._migrations):
            raise SchemaTooNew(version, len(self._migrations))  # before anything writes
        conn.execute("PRAGMA journal_mode = WAL")
        conn.execute(f"PRAGMA synchronous = {self._synchronous}")
        conn.execute("PRAGMA foreign_keys = ON")
        for target in range(version + 1, len(self._migrations) + 1):
            script = self._migrations[target - 1]
            try:
                conn.executescript(f"BEGIN;\n{script}\nPRAGMA user_version = {target};\nCOMMIT;")
            except sqlite3.Error:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
        self._log_schema(version)
        return OpenResult(len(self._migrations), recovered)

    def _log_schema(self, before: int) -> None:
        """One line when opening created the file or raised its schema."""
        current = len(self._migrations)
        if before == current or self._throwaway:
            return
        if before == 0:
            log.info("database %s created", self.path.name)
        else:
            log.info(
                "database %s updated from schema version %d to %d", self.path.name, before, current
            )

    def _connect(self) -> sqlite3.Connection:
        """Open and check the file without writing to it. Raises sqlite3.DatabaseError if damaged."""
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path, isolation_level=None, timeout=self.lock_timeout)
        try:
            result = conn.execute("PRAGMA quick_check").fetchone()[0]
            if result != "ok":
                raise sqlite3.DatabaseError(f"quick_check: {result}")
        except BaseException:
            conn.close()
            raise
        return conn

    def _move_aside(self, now: datetime) -> Path:
        stamp = now.strftime("%Y%m%dT%H%M%SZ")
        target = self.path.with_name(f"{self.path.name}.damaged-{stamp}")
        for suffix in ("", "-wal", "-shm"):
            source = Path(f"{self.path}{suffix}")
            if source.exists():
                source.replace(Path(f"{target}{suffix}"))
        return target
