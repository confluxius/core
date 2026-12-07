"""Daily closings of the energy balance in their own small database file `closings.db`.

A closing is appended, never changed: triggers refuse UPDATE and DELETE. A later difference
is a new version of the same day. The functions run inside the database thread
(Database.call); insert_closing opens no transaction of its own, the caller wraps it.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence

from confluxius.core.closings import StoredClosing

CLOSINGS_DB = "closings.db"

# only append; CLOSINGS_MIGRATIONS[n - 1] turns schema version n - 1 into n
CLOSINGS_MIGRATIONS: tuple[str, ...] = (
    """
    CREATE TABLE closings (
        day TEXT NOT NULL,
        version INTEGER NOT NULL,
        closed_at TEXT NOT NULL,
        reason TEXT NOT NULL CHECK (reason IN ('closed', 'late_data', 'roles_changed')),
        zone TEXT NOT NULL,
        start_s INTEGER NOT NULL,
        end_s INTEGER NOT NULL,
        roles TEXT NOT NULL,
        content TEXT NOT NULL,
        PRIMARY KEY (day, version)
    );
    CREATE TRIGGER closings_no_update BEFORE UPDATE ON closings
    BEGIN SELECT RAISE(ABORT, 'closings are immutable'); END;
    CREATE TRIGGER closings_no_replace BEFORE INSERT ON closings
    WHEN EXISTS (SELECT 1 FROM closings WHERE day = NEW.day AND version = NEW.version)
    BEGIN SELECT RAISE(ABORT, 'closings are immutable'); END;
    CREATE TRIGGER closings_no_delete BEFORE DELETE ON closings
    BEGIN SELECT RAISE(ABORT, 'closings are immutable'); END;
    """,
)

_COLUMNS = "day, version, closed_at, reason, zone, start_s, end_s, roles, content"


def insert_closing(
    conn: sqlite3.Connection,
    *,
    day: str,
    closed_at: str,
    reason: str,
    zone: str,
    start_s: int,
    end_s: int,
    roles: str,
    content: str,
) -> int:
    """Append the next version of a day and return its number."""
    conn.execute(
        f"INSERT INTO closings ({_COLUMNS}) SELECT ?, COALESCE(MAX(version), 0) + 1, ?, ?, ?, ?,"
        " ?, ?, ? FROM closings WHERE day = ?",
        (day, closed_at, reason, zone, start_s, end_s, roles, content, day),
    )
    return int(
        conn.execute("SELECT MAX(version) FROM closings WHERE day = ?", (day,)).fetchone()[0]
    )


def latest_by_day(conn: sqlite3.Connection, days: Sequence[str]) -> dict[str, StoredClosing]:
    found: dict[str, StoredClosing] = {}
    for day in days:
        row = conn.execute(
            f"SELECT {_COLUMNS} FROM closings WHERE day = ? ORDER BY version DESC LIMIT 1", (day,)
        ).fetchone()
        if row is not None:
            found[day] = StoredClosing(*row)
    return found


def get_closing(conn: sqlite3.Connection, day: str, version: int | None) -> StoredClosing | None:
    """One version of a day; None for `version` means the newest."""
    if version is None:
        return latest_by_day(conn, [day]).get(day)
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM closings WHERE day = ? AND version = ?", (day, version)
    ).fetchone()
    return None if row is None else StoredClosing(*row)


def versions_of(conn: sqlite3.Connection, day: str) -> list[StoredClosing]:
    rows = conn.execute(f"SELECT {_COLUMNS} FROM closings WHERE day = ? ORDER BY version", (day,))
    return [StoredClosing(*row) for row in rows]


def list_range(
    conn: sqlite3.Connection, first_day: str, last_day: str, *, all_versions: bool
) -> list[StoredClosing]:
    """The closings of the days first_day..last_day (inclusive), by day, then version."""
    where = "day >= ? AND day <= ?"
    if not all_versions:
        where += (
            " AND version = (SELECT MAX(version) FROM closings AS c WHERE c.day = closings.day)"
        )
    rows = conn.execute(
        f"SELECT {_COLUMNS} FROM closings WHERE {where} ORDER BY day, version",
        (first_day, last_day),
    )
    return [StoredClosing(*row) for row in rows]
