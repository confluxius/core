"""Configuration versions in their own small database file `config.db`.

The functions run inside the database thread (Database.call) and open no transaction
of their own; the caller (confluxius.config.versions) wraps them in one. read_active()
is the exception: a short read-only connection used at start, before the store opens.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path

CONFIG_DB = "config.db"

# only append; CONFIG_MIGRATIONS[n - 1] turns schema version n - 1 into n
CONFIG_MIGRATIONS: tuple[str, ...] = (
    """
    CREATE TABLE config_versions (
        revision INTEGER PRIMARY KEY AUTOINCREMENT,
        base_revision INTEGER,
        state TEXT NOT NULL CHECK (state IN ('draft', 'active', 'superseded')),
        created_at TEXT NOT NULL,
        activated_at TEXT,
        origin TEXT NOT NULL,
        comment TEXT NOT NULL,
        content TEXT NOT NULL,
        findings TEXT NOT NULL
    );
    CREATE UNIQUE INDEX config_versions_one_active ON config_versions (state)
        WHERE state = 'active';
    """,
)

_COLUMNS = (
    "revision, base_revision, state, created_at, activated_at, origin, comment, content, findings"
)


@dataclass(frozen=True)
class StoredVersion:
    revision: int
    base_revision: int | None
    state: str
    created_at: str
    activated_at: str | None
    origin: str
    comment: str
    content: str
    findings: str


@dataclass(frozen=True)
class ActiveRead:
    revision: int | None
    content: str | None
    activated_at: str | None
    problem: str | None


def insert_version(
    conn: sqlite3.Connection,
    *,
    base_revision: int | None,
    created_at: str,
    origin: str,
    comment: str,
    content: str,
    findings: str,
) -> int:
    """Store a new draft and return its revision."""
    cursor = conn.execute(
        "INSERT INTO config_versions"
        " (base_revision, state, created_at, origin, comment, content, findings)"
        " VALUES (?, 'draft', ?, ?, ?, ?, ?)",
        (base_revision, created_at, origin, comment, content, findings),
    )
    return int(cursor.lastrowid)


def restore_active(
    conn: sqlite3.Connection, *, revision: int, activated_at: str, content: str, created_at: str
) -> None:
    """Enter a backup as the active version with its own revision; only into an empty table."""
    if conn.execute("SELECT COUNT(*) FROM config_versions").fetchone()[0]:
        raise ValueError("config_versions is not empty")
    conn.execute(
        "INSERT INTO config_versions"
        " (revision, base_revision, state, created_at, activated_at, origin, comment, content,"
        " findings) VALUES (?, NULL, 'active', ?, ?, 'backup', '', ?, '{}')",
        (revision, created_at, activated_at, content),
    )


def active_revision(conn: sqlite3.Connection) -> int | None:
    row = conn.execute("SELECT revision FROM config_versions WHERE state = 'active'").fetchone()
    return None if row is None else int(row[0])


def get_version(conn: sqlite3.Connection, revision: int) -> StoredVersion | None:
    row = conn.execute(
        f"SELECT {_COLUMNS} FROM config_versions WHERE revision = ?", (revision,)
    ).fetchone()
    return None if row is None else StoredVersion(*row)


def list_versions(conn: sqlite3.Connection) -> list[StoredVersion]:
    rows = conn.execute(f"SELECT {_COLUMNS} FROM config_versions ORDER BY revision DESC")
    return [StoredVersion(*row) for row in rows]


def count_drafts(conn: sqlite3.Connection) -> int:
    return int(
        conn.execute("SELECT COUNT(*) FROM config_versions WHERE state = 'draft'").fetchone()[0]
    )


def make_active(conn: sqlite3.Connection, revision: int, activated_at: str) -> None:
    """The active version becomes superseded, then this one active."""
    conn.execute("UPDATE config_versions SET state = 'superseded' WHERE state = 'active'")
    conn.execute(
        "UPDATE config_versions SET state = 'active', activated_at = ? WHERE revision = ?",
        (activated_at, revision),
    )


def set_findings(conn: sqlite3.Connection, revision: int, findings: str) -> None:
    conn.execute("UPDATE config_versions SET findings = ? WHERE revision = ?", (findings, revision))


def delete_draft(conn: sqlite3.Connection, revision: int) -> bool:
    cursor = conn.execute(
        "DELETE FROM config_versions WHERE revision = ? AND state = 'draft'", (revision,)
    )
    return cursor.rowcount == 1


def prune(conn: sqlite3.Connection, keep: int = 20) -> int:
    """Remove superseded versions and drafts beyond the newest `keep` of each; never the active."""
    removed = 0
    for state in ("superseded", "draft"):
        cursor = conn.execute(
            "DELETE FROM config_versions WHERE state = ? AND revision NOT IN"
            " (SELECT revision FROM config_versions WHERE state = ?"
            " ORDER BY revision DESC LIMIT ?)",
            (state, state, keep),
        )
        removed += cursor.rowcount
    return removed


def read_active(path: Path, *, timeout: float = 1.0) -> ActiveRead:
    """The active version, read once over a read-only connection. Never writes, never
    creates a file (also no -wal/-shm file while no -wal file exists). A missing file or
    rows without an active one give all None; a file without schema or without any row
    (for example truncated to 0 bytes) gives problem="empty"; a file that cannot be read
    gives problem="unreadable"."""
    if not path.exists():
        return ActiveRead(None, None, None, None)
    wal = path.with_name(path.name + "-wal")
    # without a -wal file the main file is complete: immutable reads it without creating
    # the -wal and -shm files (which a later service user might not be allowed to open)
    query = "mode=ro" if wal.exists() else "mode=ro&immutable=1"
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?{query}", uri=True, timeout=timeout)
    except (sqlite3.Error, OSError):
        return ActiveRead(None, None, None, "unreadable")
    try:
        if path.stat().st_size == 0 or conn.execute("PRAGMA user_version").fetchone()[0] < 1:
            return ActiveRead(None, None, None, "empty")
        if not conn.execute("SELECT COUNT(*) FROM config_versions").fetchone()[0]:
            return ActiveRead(None, None, None, "empty")
        row = conn.execute(
            "SELECT revision, content, activated_at FROM config_versions WHERE state = 'active'"
        ).fetchone()
    except (sqlite3.Error, OSError):
        return ActiveRead(None, None, None, "unreadable")
    finally:
        conn.close()
    if row is None:
        return ActiveRead(None, None, None, None)
    return ActiveRead(int(row[0]), row[1], row[2], None)
