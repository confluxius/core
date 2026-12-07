"""Versioned series (prices, forecasts) in their own small database file `series.db`.

A version is appended, never changed: triggers refuse UPDATE and a second INSERT under the same
key. The only deletion is the cleanup of old versions, and the newest version of a key can never
be deleted. The functions run inside the database thread (Database.call); `insert_version`
opens no transaction of its own, the caller wraps it in BEGIN IMMEDIATE ... COMMIT.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from confluxius.core.series import SeriesInfo
from confluxius.plugin_api.series import Series, SeriesPoint

SERIES_DB = "series.db"

# only append; SERIES_MIGRATIONS[n - 1] turns schema version n - 1 into n
SERIES_MIGRATIONS: tuple[str, ...] = (
    """
    CREATE TABLE series_versions (
        key TEXT NOT NULL,
        version INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        resolution_s INTEGER NOT NULL,
        unit TEXT NOT NULL,
        point_count INTEGER NOT NULL,
        first_s INTEGER,
        last_s INTEGER,
        PRIMARY KEY (key, version)
    );
    CREATE TABLE series_points (
        key TEXT NOT NULL,
        version INTEGER NOT NULL,
        start_s INTEGER NOT NULL,
        value TEXT NOT NULL,
        PRIMARY KEY (key, version, start_s)
    ) WITHOUT ROWID;
    CREATE TRIGGER series_versions_no_update BEFORE UPDATE ON series_versions
    BEGIN SELECT RAISE(ABORT, 'series are immutable'); END;
    CREATE TRIGGER series_points_no_update BEFORE UPDATE ON series_points
    BEGIN SELECT RAISE(ABORT, 'series are immutable'); END;
    CREATE TRIGGER series_versions_no_replace BEFORE INSERT ON series_versions
    WHEN EXISTS (SELECT 1 FROM series_versions WHERE key = NEW.key AND version = NEW.version)
    BEGIN SELECT RAISE(ABORT, 'series are immutable'); END;
    CREATE TRIGGER series_points_no_add BEFORE INSERT ON series_points
    WHEN EXISTS (SELECT 1 FROM series_versions WHERE key = NEW.key AND version = NEW.version)
    BEGIN SELECT RAISE(ABORT, 'series are immutable'); END;
    CREATE TRIGGER series_versions_keep_newest BEFORE DELETE ON series_versions
    WHEN OLD.version = (SELECT MAX(version) FROM series_versions WHERE key = OLD.key)
    BEGIN SELECT RAISE(ABORT, 'the newest version of a series stays'); END;
    CREATE TRIGGER series_points_keep_newest BEFORE DELETE ON series_points
    WHEN OLD.version = (SELECT MAX(version) FROM series_versions WHERE key = OLD.key)
    BEGIN SELECT RAISE(ABORT, 'the newest version of a series stays'); END;
    """,
)

_TIME = "%Y-%m-%dT%H:%M:%SZ"
_INFO = "key, version, created_at, resolution_s, unit, point_count, first_s, last_s"


def _text(moment: datetime) -> str:
    return moment.astimezone(UTC).strftime(_TIME)


def _moment(text: str) -> datetime:
    return datetime.strptime(text, _TIME).replace(tzinfo=UTC)


def _epoch(seconds: int | None) -> datetime | None:
    return None if seconds is None else datetime.fromtimestamp(seconds, UTC)


def _info(row: tuple, versions: int = 0) -> SeriesInfo:
    key, version, created_at, resolution_s, unit, count, first_s, last_s = row
    return SeriesInfo(
        key=key,
        version=version,
        created_at=_moment(created_at),
        resolution_seconds=resolution_s,
        unit=unit,
        point_count=count,
        first=_epoch(first_s),
        last=_epoch(last_s),
        versions=versions,
    )


def insert_version(
    conn: sqlite3.Connection,
    *,
    key: str,
    created_at: datetime,
    resolution_s: int,
    unit: str,
    points: Sequence[tuple[int, str]],
) -> tuple[int, bool]:
    """Append the points as the next version of `key`; (version, created).

    When resolution, unit and points equal the newest version nothing is written and that
    version comes back with created False. Values compare as numbers (10.0 equals 10).
    """
    newest = conn.execute(
        "SELECT version, resolution_s, unit, point_count FROM series_versions"
        " WHERE key = ? ORDER BY version DESC LIMIT 1",
        (key,),
    ).fetchone()
    if newest is not None:
        version, old_resolution, old_unit, old_count = newest
        if old_resolution == resolution_s and old_unit == unit and old_count == len(points):
            stored = conn.execute(
                "SELECT start_s, value FROM series_points WHERE key = ? AND version = ?"
                " ORDER BY start_s",
                (key, version),
            ).fetchall()
            if all(
                s_start == start and Decimal(s_value) == Decimal(value)
                for (s_start, s_value), (start, value) in zip(stored, points, strict=True)
            ):
                return version, False
        number = version + 1
    else:
        number = 1
    conn.executemany(
        "INSERT INTO series_points (key, version, start_s, value) VALUES (?, ?, ?, ?)",
        [(key, number, start, value) for start, value in points],
    )
    conn.execute(
        f"INSERT INTO series_versions ({_INFO}) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            key,
            number,
            _text(created_at),
            resolution_s,
            unit,
            len(points),
            min((start for start, _ in points), default=None),
            max((start for start, _ in points), default=None),
        ),
    )
    return number, True


def info_of(conn: sqlite3.Connection, key: str, version: int | None = None) -> SeriesInfo | None:
    """Metadata of one version of `key`; None for `version` means the newest."""
    if version is None:
        row = conn.execute(
            f"SELECT {_INFO} FROM series_versions WHERE key = ? ORDER BY version DESC LIMIT 1",
            (key,),
        ).fetchone()
    else:
        row = conn.execute(
            f"SELECT {_INFO} FROM series_versions WHERE key = ? AND version = ?", (key, version)
        ).fetchone()
    return None if row is None else _info(row)


def list_latest(conn: sqlite3.Connection) -> list[SeriesInfo]:
    """The newest version of every key, by key, with the number of stored versions."""
    rows = conn.execute(
        f"SELECT {_INFO}, (SELECT COUNT(*) FROM series_versions AS c WHERE c.key = v.key)"
        " FROM series_versions AS v"
        " WHERE v.version = (SELECT MAX(version) FROM series_versions AS m WHERE m.key = v.key)"
        " ORDER BY v.key"
    )
    return [_info(row[:-1], row[-1]) for row in rows]


def list_versions(conn: sqlite3.Connection, key: str, limit: int) -> list[SeriesInfo]:
    """The stored versions of `key`, newest first."""
    rows = conn.execute(
        f"SELECT {_INFO} FROM series_versions WHERE key = ? ORDER BY version DESC LIMIT ?",
        (key, limit),
    )
    return [_info(row) for row in rows]


def read_series(
    conn: sqlite3.Connection,
    key: str,
    *,
    version: int | None = None,
    as_of: datetime | None = None,
    start_s: int | None = None,
    end_s: int | None = None,
) -> Series | None:
    """One version with its points; by default the newest, with `as_of` the one with the
    newest creation time not after that moment. `start_s` and `end_s` cut the points to the
    half-open range [start_s, end_s)."""
    if as_of is not None:
        row = conn.execute(
            f"SELECT {_INFO} FROM series_versions WHERE key = ? AND created_at <= ?"
            " ORDER BY created_at DESC, version DESC LIMIT 1",
            (key, _text(as_of)),
        ).fetchone()
        found = None if row is None else _info(row)
    else:
        found = info_of(conn, key, version)
    if found is None:
        return None
    where, args = "key = ? AND version = ?", [key, found.version]
    if start_s is not None:
        where += " AND start_s >= ?"
        args.append(start_s)
    if end_s is not None:
        where += " AND start_s < ?"
        args.append(end_s)
    stored = conn.execute(
        f"SELECT start_s, value FROM series_points WHERE {where} ORDER BY start_s", args
    )
    return Series(
        key=key,
        version=found.version,
        created_at=found.created_at,
        resolution=timedelta(seconds=found.resolution_seconds),
        points=tuple(SeriesPoint(_epoch(start), Decimal(value)) for start, value in stored),
        unit=found.unit,
    )


def delete_old(conn: sqlite3.Connection, cutoff: datetime, max_versions: int) -> int:
    """Delete versions created before `cutoff`, points first, but never the newest version of
    a key and at most `max_versions` versions. Returns the number of versions deleted."""
    rows = conn.execute(
        "SELECT key, version FROM series_versions AS v WHERE created_at < ?"
        " AND version < (SELECT MAX(version) FROM series_versions AS m WHERE m.key = v.key)"
        " ORDER BY created_at, key, version LIMIT ?",
        (_text(cutoff), max_versions),
    ).fetchall()
    for key, version in rows:
        conn.execute("DELETE FROM series_points WHERE key = ? AND version = ?", (key, version))
        conn.execute("DELETE FROM series_versions WHERE key = ? AND version = ?", (key, version))
    return len(rows)
