"""The hourly statistics table behind a narrow interface.

Rows of the same hour arrive in parts (a flush every few minutes, a restart inside the hour);
a part is merged with what is stored, in the database thread. A part is written once only, so
nothing is counted twice. The last counted reading of each counter is stored in the same
transaction as the parts it belongs to, so that a start after a crash counts against it and
not against an older saved state.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Callable, Collection, Mapping, Sequence
from decimal import Decimal
from threading import Lock
from typing import TypeVar

from confluxius.core.statistics import (
    HOUR_MS,
    HOUR_SECONDS,
    HourRow,
    PeriodStat,
    StatRow,
    TooManyRows,
)
from confluxius.storage.database import Database
from confluxius.storage.statistics_memory import PeriodMemory
from confluxius.storage.statistics_periods import RawHour

log = logging.getLogger(__name__)

T = TypeVar("T")

MAX_ROWS = 50_000  # hourly rows one request may read (almost six years)
MAX_RETRY_PARTS = 2000  # parts held back after a failed write (about 6 flushes of 300 entities)

_SELECT = (
    "SELECT entity_uid, period_start, utc_offset_seconds, valid_ms, mean, minimum, maximum,"
    " increase, energy_positive, energy_negative FROM statistics"
)
_REPLACE = (
    "INSERT OR REPLACE INTO statistics (entity_uid, period_seconds, period_start,"
    " utc_offset_seconds, valid_ms, mean, minimum, maximum, increase, energy_positive,"
    " energy_negative) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
)
_COUNTER = "INSERT OR REPLACE INTO statistics_counters (entity_uid, last_value) VALUES (?, ?)"


def _text(value: Decimal | None) -> str | None:
    return None if value is None else str(value)


def _number(text: str | None) -> Decimal | None:
    return None if text is None else Decimal(text)


def _from_db(row: tuple) -> StatRow:
    uid, start, offset, valid, mean, low, high, increase, positive, negative = row
    return StatRow(
        uid,
        start,
        offset,
        valid,
        _number(mean),
        _number(low),
        _number(high),
        _number(increase),
        _number(positive),
        _number(negative),
    )


def _add(a: Decimal | None, b: Decimal | None) -> Decimal | None:
    if a is None or b is None:
        return b if a is None else a
    return a + b


def _smaller(a: Decimal | None, b: Decimal | None) -> Decimal | None:
    if a is None or b is None:
        return b if a is None else a
    return min(a, b)


def _larger(a: Decimal | None, b: Decimal | None) -> Decimal | None:
    if a is None or b is None:
        return b if a is None else a
    return max(a, b)


def _field(
    compute: Callable[[], Decimal | None], kept: Decimal | None
) -> tuple[Decimal | None, int]:
    """One merged field; at the decimal limits the stored value stays and counts one error."""
    try:
        return compute(), 0
    except ArithmeticError:
        return kept, 1


def _mean(old: StatRow, new: StatRow, total: int) -> Decimal | None:
    if old.mean is not None and old.valid_ms > 0 and new.mean is not None and new.valid_ms > 0:
        return (old.mean * old.valid_ms + new.mean * new.valid_ms) / total
    if new.mean is not None and new.valid_ms > 0:
        return new.mean
    return old.mean


def merge(old: StatRow, new: StatRow) -> tuple[StatRow, int]:
    """The two parts of one hour as one row, and the number of fields that failed at the
    decimal limits (each keeps its stored value; the other fields still merge)."""
    total = old.valid_ms + new.valid_ms
    mean, e1 = _field(lambda: _mean(old, new, total), old.mean)
    increase, e2 = _field(lambda: _add(old.increase, new.increase), old.increase)
    positive, e3 = _field(
        lambda: _add(old.energy_positive, new.energy_positive), old.energy_positive
    )
    negative, e4 = _field(
        lambda: _add(old.energy_negative, new.energy_negative), old.energy_negative
    )
    row = StatRow(
        new.entity_uid,
        new.period_start,
        old.utc_offset_seconds,  # the offset at the start of the hour is fixed by the first part
        min(total, HOUR_MS),
        mean,
        _smaller(old.minimum, new.minimum),
        _larger(old.maximum, new.maximum),
        increase,
        positive,
        negative,
    )
    return row, e1 + e2 + e3 + e4


_NUMBERS = ("increase", "energy_positive", "energy_negative")  # in the order of HourRow


def _lean_hours(
    conn: sqlite3.Connection, uid: str, wanted: Collection[str], start_s: int, end_s: int
) -> list[HourRow]:
    columns = ", ".join(name if name in wanted else "NULL" for name in _NUMBERS)
    cursor = conn.execute(
        f"SELECT period_start, utc_offset_seconds, valid_ms, {columns} FROM statistics"
        " WHERE entity_uid = ? AND period_seconds = ?"
        " AND period_start >= ? AND period_start < ? ORDER BY period_start",
        (uid, HOUR_SECONDS, start_s, end_s),
    )
    return [
        HourRow(start, offset, valid, _number(increase), _number(positive), _number(negative))
        for start, offset, valid, increase, positive, negative in cursor
    ]


def _raw_hours(
    conn: sqlite3.Connection, uid: str, start_s: int, end_s: int, limit: int
) -> list[RawHour]:
    """The hours as plain tuples in the order of RawHour, oldest first."""
    return conn.execute(
        "SELECT period_start, utc_offset_seconds, valid_ms, mean, minimum, maximum, increase,"
        " energy_positive, energy_negative FROM statistics"
        " WHERE entity_uid = ? AND period_seconds = ?"
        " AND period_start >= ? AND period_start < ? ORDER BY period_start LIMIT ?",
        (uid, HOUR_SECONDS, start_s, end_s, limit),
    ).fetchall()


MAX_CHANGES = 1000


class _Changes:
    """Which hours were written lately. Written in the database thread, read from the event
    loop. Only an entry whose hour lies before those of all later ones says something new, so
    in normal operation there is one entry per hour."""

    def __init__(self) -> None:
        self._lock = Lock()
        self._count = 0
        self._entries: list[tuple[int, int]] = []  # number of the write, its first hour

    def add(self, first_hour: int) -> None:
        with self._lock:
            self._count += 1
            while self._entries and self._entries[-1][1] >= first_hour:
                self._entries.pop()
            self._entries.append((self._count, first_hour))
            if len(self._entries) > MAX_CHANGES:  # keep the earlier hour for both
                (_, hour), (number, _) = self._entries[:2]
                self._entries[:2] = [(number, hour)]

    def since(self, token: int) -> tuple[int, int | None]:
        with self._lock:
            hour = next((hour for number, hour in self._entries if number > token), None)
            return self._count, hour


class StatisticsStore:
    def __init__(self, db: Database) -> None:
        self._db = db
        self.errors = 0  # fields that could not be merged (numbers at the decimal limit)
        self.merged = 0  # parts merged into the table (committed)
        self.retried = 0  # writes that carried parts held back after a failed one
        self.dropped_parts = 0  # held-back parts given up beyond MAX_RETRY_PARTS
        # Parts and counter readings of a write that failed with a SQLite error wait in `_held`
        # until the next write takes them over; `_taken` keeps what a write carries until the
        # database reports its final outcome. Only the database thread touches either.
        self._held: tuple[list[StatRow], dict[str, str]] | None = None
        self._taken: dict[object, tuple[list[StatRow], dict[str, str], int, int]] = {}
        self._changes = _Changes()
        self._memory = PeriodMemory()  # only the database thread touches it

    def write(self, rows: Sequence[StatRow], counters: Mapping[str, Decimal] | None = None) -> None:
        """Queue the parts and the last counter readings in one write; each part is merged with
        the stored row of its hour. If the write fails with a SQLite error, its parts and
        readings are held back and go in with the next write, never twice."""
        mine = list(rows)
        values = {uid: str(value) for uid, value in (counters or {}).items()}
        if not mine and not values and self._held is None:
            return
        token = object()

        def work(conn: sqlite3.Connection) -> None:
            if token in self._taken:  # run again: its batch failed because of another write
                batch, last_values, _, _ = self._taken[token]
            else:
                batch, last_values = self._take_over(mine, values)
                # recorded before the first statement: if this run fails, the repeated run and
                # `done` still know the parts it took over
                self._taken[token] = (batch, last_values, 0, 0)
            merged = errors = 0
            for part in batch:
                done, failed = self._merge_part(conn, part)
                merged, errors = merged + done, errors + failed
            for uid, text in last_values.items():
                conn.execute(_COUNTER, (uid, text))
            self._taken[token] = (batch, last_values, merged, errors)

        def done(error: BaseException | None) -> None:
            self._finish(self._taken.pop(token, (mine, values, 0, 0)), error)

        self._db.submit(work, done=done)

    def _finish(
        self, taken: tuple[list[StatRow], dict[str, str], int, int], error: BaseException | None
    ) -> None:
        """The final outcome of a write, reported in the database thread."""
        batch, last_values, merged, errors = taken
        if error is None:
            self.merged += merged
            self.errors += errors
            if batch:
                self._changes.add(min(part.period_start for part in batch))
        elif isinstance(error, sqlite3.Error):
            self._held = self._join(self._held, batch, last_values)  # rolled back: later
        else:
            self.dropped_parts += len(batch)
            log.error("statistics: a write failed and is given up: %s", type(error).__name__)

    def _take_over(
        self, mine: list[StatRow], values: dict[str, str]
    ) -> tuple[list[StatRow], dict[str, str]]:
        held, self._held = self._held, None
        if held is None:
            return mine, values
        self.retried += 1
        return self._join(held, mine, values)

    def _join(
        self,
        earlier: tuple[list[StatRow], dict[str, str]] | None,
        parts: list[StatRow],
        values: dict[str, str],
    ) -> tuple[list[StatRow], dict[str, str]]:
        """Earlier parts first; beyond MAX_RETRY_PARTS the oldest earlier parts are given up."""
        if earlier is None:
            return parts, values
        old_parts, old_values = earlier
        cut = max(0, min(len(old_parts), len(old_parts) + len(parts) - MAX_RETRY_PARTS))
        self.dropped_parts += cut
        return [*old_parts[cut:], *parts], {**old_values, **values}

    def _merge_part(self, conn: sqlite3.Connection, part: StatRow) -> tuple[int, int]:
        """Merge one part into its hour: (parts merged, fields that failed)."""
        found = conn.execute(
            _SELECT + " WHERE entity_uid = ? AND period_seconds = ? AND period_start = ?",
            (part.entity_uid, HOUR_SECONDS, part.period_start),
        ).fetchone()
        row, failed = (part, 0) if found is None else merge(_from_db(found), part)
        if failed:
            log.error("statistics: a field of an hour is at the decimal limit")
        try:
            values = (
                row.entity_uid,
                HOUR_SECONDS,
                row.period_start,
                row.utc_offset_seconds,
                min(row.valid_ms, HOUR_MS),
                _text(row.mean),
                _text(row.minimum),
                _text(row.maximum),
                _text(row.increase),
                _text(row.energy_positive),
                _text(row.energy_negative),
            )
        except ArithmeticError:
            log.error("statistics: cannot store a part of an hour")
            return 0, failed + 1
        conn.execute(_REPLACE, values)
        return 1, failed

    async def load_counters(self) -> dict[str, Decimal]:
        """The last counted reading of every counter, as stored with the last flush."""

        def work(conn: sqlite3.Connection) -> dict[str, Decimal]:
            return {
                uid: Decimal(text)
                for uid, text in conn.execute(
                    "SELECT entity_uid, last_value FROM statistics_counters"
                )
            }

        return await self._db.call(work)

    async def read_hours(self, entity_uid: str, start_s: int, end_s: int) -> list[StatRow]:
        """The hours with start <= period_start < end, oldest first."""

        def work(conn: sqlite3.Connection) -> list[StatRow]:
            return self._hours(conn, entity_uid, start_s, end_s, MAX_ROWS)

        return await self._db.call(work)

    def changed_from(self, token: int) -> tuple[int, int | None]:
        """The token of now, and the earliest hour written since `token` was given out (None:
        nothing was); 0 is the token of a new store."""
        return self._changes.since(token)

    async def read_hours_of(
        self, fields: Mapping[str, Collection[str]], start_s: int, end_s: int
    ) -> dict[str, list[HourRow]]:
        """The hours of several entities, each with only the named fields filled: turning the
        numbers into decimals is most of the work. Keep the window small, other work waits."""

        def work(conn: sqlite3.Connection) -> dict[str, list[HourRow]]:
            return {
                uid: _lean_hours(conn, uid, wanted, start_s, end_s)
                for uid, wanted in fields.items()
            }

        return await self._db.call(work)

    async def spans_of(self, entity_uids: Sequence[str]) -> dict[str, tuple[int, int]]:
        """The first and the last hour of each entity; left out: it has none."""

        def work(conn: sqlite3.Connection) -> dict[str, tuple[int, int]]:
            spans = {uid: self._span(conn, uid) for uid in entity_uids}
            return {uid: span for uid, span in spans.items() if span is not None}

        return await self._db.call(work)

    async def read_periods(
        self, entity_uid: str, start_s: int, end_s: int, period: str, max_rows: int = MAX_ROWS
    ) -> list[PeriodStat]:
        """The periods of an entity. Reading and summing happen in the database thread, never
        on the event loop. Raises TooManyRows for a window of more than `max_rows` hours."""

        def work(conn: sqlite3.Connection) -> list[PeriodStat]:
            def fetch(first_s: int, last_s: int, limit: int) -> list[RawHour]:
                return _raw_hours(conn, entity_uid, first_s, last_s, limit)

            key = (entity_uid, period, start_s)
            return self._memory.read(key, end_s, max_rows, self.changed_from, fetch)

        return await self._db.call(work)

    async def read_balance(
        self,
        entity_uids: Sequence[str],
        start_s: int,
        end_s: int,
        compute: Callable[[dict[str, list[StatRow]], dict[str, tuple[int, int]]], T],
        max_rows: int = MAX_ROWS,
        siblings: Sequence[str] = (),
    ) -> T:
        """The hourly rows of several entities, handed to `compute` in the database thread
        together with the first and the last hour each of them, and each of `siblings`, has a
        row for at all (left out: it has none).
        Raises TooManyRows for a window of more than `max_rows` hours: the balance walks
        every hour of the window, with or without rows."""
        if (end_s - start_s) / HOUR_SECONDS > max_rows:
            raise TooManyRows

        def work(conn: sqlite3.Connection) -> T:
            rows = {uid: self._hours(conn, uid, start_s, end_s, max_rows) for uid in entity_uids}
            spans = {uid: self._span(conn, uid) for uid in {*entity_uids, *siblings}}
            return compute(rows, {uid: span for uid, span in spans.items() if span is not None})

        return await self._db.call(work)

    @staticmethod
    def _span(conn: sqlite3.Connection, entity_uid: str) -> tuple[int, int] | None:
        of = "FROM statistics WHERE entity_uid = :uid AND period_seconds = :hour"
        # two queries in one: SQLite answers a lone MIN or MAX from the index at once
        first, last = conn.execute(
            f"SELECT (SELECT MIN(period_start) {of}), (SELECT MAX(period_start) {of})",
            {"uid": entity_uid, "hour": HOUR_SECONDS},
        ).fetchone()
        return None if first is None else (first, last)

    @staticmethod
    def _hours(
        conn: sqlite3.Connection, entity_uid: str, start_s: int, end_s: int, limit: int
    ) -> list[StatRow]:
        cursor = conn.execute(
            _SELECT + " WHERE entity_uid = ? AND period_seconds = ?"
            " AND period_start >= ? AND period_start < ? ORDER BY period_start LIMIT ?",
            (entity_uid, HOUR_SECONDS, start_s, end_s, limit),
        )
        return [_from_db(row) for row in cursor.fetchall()]

    async def count(self) -> int:
        def work(conn: sqlite3.Connection) -> int:
            return conn.execute("SELECT COUNT(*) FROM statistics").fetchone()[0]

        return await self._db.call(work)
