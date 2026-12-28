"""The raw history table behind a narrow interface.

An entity is a small number (`history_entities`), the table has no row id, and the time is
UTC in milliseconds: a row costs little on a small SD card. All SQL of the history lives here.
Values use the text coding of `storage.states` so that decimals come back exactly.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from confluxius.core.history import HistoryRead, RawPoint
from confluxius.core.state import State
from confluxius.plugin_api.vocabulary import Quality
from confluxius.storage.database import Database, transaction
from confluxius.storage.history_query import Thinner
from confluxius.storage.states import decode_value, encode_value

log = logging.getLogger(__name__)

VALUE_TYPE = {"none": 0, "decimal": 1, "bool": 2, "text": 3}
VALUE_TYPE_NAME = {number: name for name, number in VALUE_TYPE.items()}
QUALITY_CODE = {
    Quality.VALID: 0,
    Quality.STALE: 1,
    Quality.IMPLAUSIBLE: 2,
    Quality.UNAVAILABLE: 3,
}
QUALITY_BY_CODE = {code: quality for quality, code in QUALITY_CODE.items()}

_MILLISECOND = timedelta(milliseconds=1)


@dataclass(frozen=True, slots=True)
class RawRow:
    entity_uid: str
    ts_ms: int
    value_type: int
    text: str | None
    quality: int


def ts_ms_of(moment: datetime) -> int:
    """UTC milliseconds since the epoch of an aware datetime."""
    return (moment.astimezone(UTC) - datetime(1970, 1, 1, tzinfo=UTC)) // _MILLISECOND


def raw_row(state: State, ts_ms: int | None = None) -> RawRow:
    """The row of a state. An unavailable state keeps no value: the row says "gap"."""
    value = None if state.quality is Quality.UNAVAILABLE else state.value
    type_name, text = encode_value(value)
    return RawRow(
        state.entity_uid,
        ts_ms_of(state.measured_at) if ts_ms is None else ts_ms,
        VALUE_TYPE[type_name],
        text,
        QUALITY_CODE[state.quality],
    )


_INSERT_ENTITY = "INSERT OR IGNORE INTO history_entities (entity_uid) VALUES (?)"
_INSERT_ROW = (
    "INSERT INTO raw_history (entity, ts, value_type, value, quality, seq)"
    " VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (entity, ts) DO NOTHING"
)
# The rows after a number, oldest number first. INDEXED BY and CROSS JOIN pin the plan:
# with unlucky statistics SQLite would otherwise scan and sort for every page.
PENDING_ROWS = (
    "SELECT r.seq, h.entity_uid, r.ts, r.value_type, r.value, r.quality"
    " FROM raw_history r INDEXED BY raw_history_seq CROSS JOIN history_entities h"
    " WHERE h.id = r.entity AND r.seq > ? ORDER BY r.seq LIMIT ?"
)
LAST_NUMBER = "SELECT last FROM history_sequence"


_POWERS = (
    f"SELECT ts, CASE WHEN quality = {QUALITY_CODE[Quality.VALID]}"
    f" AND value_type = {VALUE_TYPE['decimal']} THEN CAST(value AS REAL) END"
    " FROM raw_history WHERE entity = ? AND ts >= ? AND ts < ? ORDER BY ts"
)


def _entity_number(conn: sqlite3.Connection, entity_uid: str) -> int | None:
    found = conn.execute(
        "SELECT id FROM history_entities WHERE entity_uid = ?", (entity_uid,)
    ).fetchone()
    return None if found is None else found[0]


def _decode(entity_uid: str, row: tuple) -> RawPoint | None:
    ts, value_type, text, quality = row
    try:
        return RawPoint(
            ts, decode_value(VALUE_TYPE_NAME[value_type], text), QUALITY_BY_CODE[quality]
        )
    except (ArithmeticError, KeyError, ValueError):
        log.warning("skipping an unreadable history row of %s", entity_uid)
        return None


_OLDEST_TIMES = "SELECT ts FROM raw_history WHERE entity = ? AND ts < ? ORDER BY ts LIMIT ?"


def _note_gaps(conn: sqlite3.Connection, entity_uid: str, oldest: tuple[int, int, int]) -> None:
    """Per export target: which of the rows about to be deleted it had not confirmed.

    This means "something may be missing": it does not see `include` or `exclude` from the
    configuration file, nor a page that is sent but not yet confirmed.
    """
    targets = conn.execute(
        "SELECT target, position, gap_seq, gap_first_ms, gap_last_ms FROM export_targets"
    ).fetchall()
    for target, position, gap_seq, first_ms, last_ms in targets:
        known = conn.execute(
            "SELECT excluded, start_seq FROM export_entities WHERE target = ? AND entity_uid = ?",
            (target, entity_uid),
        ).fetchone()
        excluded, start = known or (0, None)
        if excluded:
            continue
        number = oldest[0]
        first, last, highest = conn.execute(
            "SELECT MIN(ts), MAX(ts), MAX(seq) FROM raw_history"
            f" WHERE entity = ? AND ts IN ({_OLDEST_TIMES}) AND seq > ?",
            (number, *oldest, max(position, start or 0)),
        ).fetchone()
        if highest is None:
            continue
        if gap_seq is not None and position < gap_seq:  # the target has not passed the old one
            first, last = min(first, first_ms), max(last, last_ms)
            highest = max(highest, gap_seq)
        conn.execute(
            "UPDATE export_targets SET gap_seq = ?, gap_first_ms = ?, gap_last_ms = ?"
            " WHERE target = ?",
            (highest, first, last, target),
        )


PAGE_ROWS = 20_000  # rows one database call reads; other work gets in between pages


class HistoryStore:
    def __init__(self, db: Database, page_rows: int = PAGE_ROWS) -> None:
        self._db = db
        self._page_rows = page_rows

    def write(self, rows: Sequence[RawRow]) -> None:
        """Queue the rows in one write. Each row gets the next running number, in the same
        transaction as the stored counter, so no number is ever given twice. No row replaces
        another: where its millisecond is taken, a row gets the next free one."""
        if not rows:
            return
        uids = sorted({row.entity_uid for row in rows})
        batch = [(r.entity_uid, r.ts_ms, r.value_type, r.text, r.quality) for r in rows]

        def work(conn: sqlite3.Connection) -> None:
            # this may run twice (a failed batch is retried write by write): no state
            # outside the transaction changes here
            conn.executemany(_INSERT_ENTITY, [(uid,) for uid in uids])
            numbers = {uid: _entity_number(conn, uid) for uid in uids}
            last = conn.execute(LAST_NUMBER).fetchone()[0]
            for uid, ts, value_type, text, quality in batch:
                last += 1
                entity = numbers[uid]
                while not conn.execute(
                    _INSERT_ROW, (entity, ts, value_type, text, quality, last)
                ).rowcount:
                    ts += 1
            conn.execute("UPDATE history_sequence SET last = ?", (last,))

        self._db.submit(work)

    async def read(
        self, entity_uid: str, start_ms: int, end_ms: int, max_points: int
    ) -> HistoryRead | None:
        """The points with start <= time < end; None for an entity without history.

        A window with more rows than `max_points` is thinned while it is read, page by page,
        so a long window never holds the database thread for longer than one page.
        """

        def head(conn: sqlite3.Connection) -> tuple[int, int, int, int] | None:
            number = _entity_number(conn, entity_uid)
            if number is None:
                return None
            total, first, last = conn.execute(
                "SELECT COUNT(*), MIN(ts), MAX(ts) FROM raw_history"
                " WHERE entity = ? AND ts >= ? AND ts < ?",
                (number, start_ms, end_ms),
            ).fetchone()
            return number, total, first, last

        found = await self._db.call(head)
        if found is None:
            return None
        number, total, first, last = found

        def page(
            conn: sqlite3.Connection, after: int, limit: int, thinner: Thinner | None
        ) -> tuple[int, int, list[RawPoint]]:
            # decoding and thinning happen here, in the database thread: on the event loop a
            # page of rows would stall everything else (measured on a Pi 2)
            rows = self._rows(conn, number, after, end_ms, limit)
            points = self._decode_all(entity_uid, rows)
            if thinner is not None:
                thinner.add_all(points)
                points = []
            return len(rows), (rows[-1][0] if rows else after), points

        if total <= max_points:
            _, _, points = await self._db.call(
                lambda conn: page(conn, start_ms - 1, max(total, 1), None)
            )
            return HistoryRead(points, False)
        # the buckets cover the data found, not a possibly huge requested range
        thinner = Thinner(first, last + 1, max_points)
        after = start_ms - 1
        while True:
            count, after, _ = await self._db.call(
                lambda conn, after=after: page(conn, after, self._page_rows, thinner)
            )
            if count < self._page_rows:
                return HistoryRead(thinner.result(), True)

    async def read_powers(
        self, entity_uids: Sequence[str], start_ms: int, end_ms: int
    ) -> dict[str, list[tuple[int, float | None]]]:
        """The numbers of several entities with start <= time < end, None for what is not a
        valid one; as floats, for a curve. Keep the window small, other work waits."""

        def work(conn: sqlite3.Connection) -> dict[str, list[tuple[int, float | None]]]:
            return {
                uid: conn.execute(_POWERS, (_entity_number(conn, uid), start_ms, end_ms)).fetchall()
                for uid in entity_uids
            }

        return await self._db.call(work)

    @staticmethod
    def _rows(
        conn: sqlite3.Connection, number: int, after_ms: int, end_ms: int, limit: int
    ) -> list[tuple]:
        return conn.execute(
            "SELECT ts, value_type, value, quality FROM raw_history"
            " WHERE entity = ? AND ts > ? AND ts < ? ORDER BY ts LIMIT ?",
            (number, after_ms, end_ms, max(limit, 1)),
        ).fetchall()

    @staticmethod
    def _decode_all(entity_uid: str, rows: list[tuple]) -> list[RawPoint]:
        points = (_decode(entity_uid, row) for row in rows)
        return [point for point in points if point is not None]

    async def entity_uids(self) -> list[str]:
        def work(conn: sqlite3.Connection) -> list[str]:
            return [r[0] for r in conn.execute("SELECT entity_uid FROM history_entities")]

        return await self._db.call(work)

    async def delete_older(self, entity_uid: str, before_ms: int, limit: int) -> int:
        """Delete at most `limit` of the oldest rows of an entity before `before_ms`. What an
        export target had not got yet is noted as its gap, in the same transaction."""

        def work(conn: sqlite3.Connection) -> int:
            number = _entity_number(conn, entity_uid)
            if number is None:
                return 0
            oldest = (number, before_ms, limit)
            _note_gaps(conn, entity_uid, oldest)
            cursor = conn.execute(
                f"DELETE FROM raw_history WHERE entity = ? AND ts IN ({_OLDEST_TIMES})",
                (number, *oldest),
            )
            return cursor.rowcount

        return await self._db.call(transaction(work))

    async def oldest_ts(self) -> int | None:
        def work(conn: sqlite3.Connection) -> int | None:
            oldest = None
            for (number,) in conn.execute("SELECT id FROM history_entities").fetchall():
                first = conn.execute(
                    "SELECT MIN(ts) FROM raw_history WHERE entity = ?", (number,)
                ).fetchone()[0]
                if first is not None and (oldest is None or first < oldest):
                    oldest = first
            return oldest

        return await self._db.call(work)

    async def used_bytes(self) -> int:
        """The pages in use; the file itself does not shrink when rows are deleted."""

        def work(conn: sqlite3.Connection) -> int:
            pages = conn.execute("PRAGMA page_count").fetchone()[0]
            free = conn.execute("PRAGMA freelist_count").fetchone()[0]
            return (pages - free) * conn.execute("PRAGMA page_size").fetchone()[0]

        return await self._db.call(work)

    async def count(self) -> int:
        def work(conn: sqlite3.Connection) -> int:
            return conn.execute("SELECT COUNT(*) FROM raw_history").fetchone()[0]

        return await self._db.call(work)
