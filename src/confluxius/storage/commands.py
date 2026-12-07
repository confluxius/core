"""The command log in its own small database file `commands.db`.

An audit trail of every command and every state it went through. Rows of finished commands are
immutable: triggers refuse changes except the few the platform itself makes (a counter of
duplicates, the two start-up transitions, the `reconciled` flag) and refuse DELETE unless the
pruning sets its flag in the same transaction. The functions run inside the database thread
(Database.call) and open their own transactions.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime

from confluxius.core.commands import CommandState, transition

COMMANDS_DB = "commands.db"

_STATES = (
    "'requested','validated','queued','sent','pending_confirmation','confirmed',"
    "'unconfirmed','failed','rejected','unknown'"
)
_END = "'confirmed','failed','rejected','unconfirmed','unknown'"
_PRUNABLE_STATES = "'confirmed','failed','rejected','unconfirmed'"
_OPEN = ("requested", "validated", "queued", "sent", "pending_confirmation")
_FROZEN_COLUMNS = (
    "id",
    "key",
    "entity_id",
    "integration",
    "device_key",
    "point",
    "setpoint",
    "origin",
    "created_at",
    "conflicts_with",
    "sent_at",
    "readback",
    "retry_after",
)
_PAIRS = (
    ("requested", "validated"),
    ("requested", "rejected"),
    ("validated", "queued"),
    ("queued", "sent"),
    ("queued", "failed"),
    ("sent", "confirmed"),
    ("sent", "pending_confirmation"),
    ("sent", "unconfirmed"),
    ("sent", "failed"),
    ("pending_confirmation", "confirmed"),
    ("pending_confirmation", "unconfirmed"),
    ("pending_confirmation", "failed"),
    # at start only (the manager passes recovery=True; the database cannot tell)
    ("requested", "failed"),
    ("validated", "failed"),
    ("sent", "unknown"),
    ("pending_confirmation", "unknown"),
    ("unconfirmed", "unknown"),
)
_ALLOWED = " OR ".join(f"(OLD.state = '{old}' AND NEW.state = '{new}')" for old, new in _PAIRS)
_FROZEN = " OR ".join(f"NEW.{column} IS NOT OLD.{column}" for column in _FROZEN_COLUMNS) + (
    # reason and updated_at may change only together with a state transition (recovery)
    " OR (NEW.state IS OLD.state AND (NEW.reason IS NOT OLD.reason"
    " OR NEW.updated_at IS NOT OLD.updated_at))"
)

# only append; COMMANDS_MIGRATIONS[n - 1] turns schema version n - 1 into n
COMMANDS_MIGRATIONS: tuple[str, ...] = (
    f"""
    CREATE TABLE commands (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        key TEXT,
        entity_id TEXT NOT NULL,
        integration TEXT NOT NULL DEFAULT '',
        device_key TEXT NOT NULL DEFAULT '',
        point TEXT NOT NULL DEFAULT '',
        setpoint TEXT NOT NULL,
        origin TEXT NOT NULL CHECK (origin IN ('user', 'automation', 'optimization')),
        state TEXT NOT NULL CHECK (state IN ({_STATES})),
        reason TEXT,
        readback TEXT,
        duplicates INTEGER NOT NULL DEFAULT 0,
        conflicts_with INTEGER,
        retry_after REAL,
        created_at TEXT NOT NULL,
        sent_at TEXT,
        updated_at TEXT NOT NULL,
        reconciled INTEGER NOT NULL DEFAULT 0 CHECK (reconciled IN (0, 1))
    );
    CREATE INDEX commands_by_key ON commands (key, created_at);
    CREATE INDEX commands_by_point ON commands (integration, device_key, point, sent_at);
    CREATE INDEX commands_by_state ON commands (state);
    CREATE TABLE command_events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        command_id INTEGER NOT NULL,
        at TEXT NOT NULL,
        state TEXT NOT NULL,
        reason TEXT
    );
    CREATE INDEX command_events_by_command ON command_events (command_id);
    CREATE TABLE maintenance (prune INTEGER NOT NULL);
    INSERT INTO maintenance VALUES (0);
    CREATE TRIGGER commands_initial_state BEFORE INSERT ON commands
    WHEN NEW.state NOT IN ('requested', 'queued', 'rejected')
    BEGIN SELECT RAISE(ABORT, 'a command starts requested, queued or rejected'); END;
    CREATE TRIGGER commands_end_rows_are_immutable BEFORE UPDATE ON commands
    WHEN OLD.state IN ({_END}) AND ({_FROZEN})
    BEGIN SELECT RAISE(ABORT, 'finished commands are immutable'); END;
    CREATE TRIGGER commands_transitions BEFORE UPDATE ON commands
    WHEN NEW.state <> OLD.state AND NOT ({_ALLOWED})
    BEGIN SELECT RAISE(ABORT, 'command state transition not allowed'); END;
    CREATE TRIGGER commands_reconciled BEFORE UPDATE ON commands
    WHEN NEW.reconciled <> OLD.reconciled
        AND NOT (OLD.reconciled = 0 AND NEW.reconciled = 1 AND OLD.state = 'unknown')
    BEGIN SELECT RAISE(ABORT, 'reconciled only goes from 0 to 1 on unknown'); END;
    CREATE TRIGGER commands_duplicates_only_grow BEFORE UPDATE ON commands
    WHEN NEW.duplicates < OLD.duplicates
    BEGIN SELECT RAISE(ABORT, 'duplicates only grow'); END;
    CREATE TRIGGER commands_no_delete BEFORE DELETE ON commands
    WHEN (SELECT prune FROM maintenance) = 0
        OR NOT (OLD.state IN ({_PRUNABLE_STATES}) OR (OLD.state = 'unknown' AND OLD.reconciled = 1))
    BEGIN SELECT RAISE(ABORT, 'commands are immutable'); END;
    CREATE TRIGGER command_events_no_update BEFORE UPDATE ON command_events
    BEGIN SELECT RAISE(ABORT, 'command events are immutable'); END;
    CREATE TRIGGER command_events_no_delete BEFORE DELETE ON command_events
    WHEN (SELECT prune FROM maintenance) = 0
    BEGIN SELECT RAISE(ABORT, 'command events are immutable'); END;
    """,
    # 2: the delete guard also holds if the flag row is missing, and the row cannot be removed
    f"""
    DROP TRIGGER commands_no_delete;
    DROP TRIGGER command_events_no_delete;
    CREATE TRIGGER commands_no_delete BEFORE DELETE ON commands
    WHEN COALESCE((SELECT prune FROM maintenance), 0) = 0
        OR NOT (OLD.state IN ({_PRUNABLE_STATES}) OR (OLD.state = 'unknown' AND OLD.reconciled = 1))
    BEGIN SELECT RAISE(ABORT, 'commands are immutable'); END;
    CREATE TRIGGER command_events_no_delete BEFORE DELETE ON command_events
    WHEN COALESCE((SELECT prune FROM maintenance), 0) = 0
    BEGIN SELECT RAISE(ABORT, 'command events are immutable'); END;
    CREATE TRIGGER maintenance_no_delete BEFORE DELETE ON maintenance
    BEGIN SELECT RAISE(ABORT, 'the maintenance row stays'); END;
    CREATE TRIGGER maintenance_no_insert BEFORE INSERT ON maintenance
    BEGIN SELECT RAISE(ABORT, 'the maintenance row stays'); END;
    CREATE TRIGGER maintenance_flag BEFORE UPDATE ON maintenance
    WHEN NEW.prune NOT IN (0, 1)
    BEGIN SELECT RAISE(ABORT, 'the maintenance flag is 0 or 1'); END;
    """,
    # 3: who asked through the API (token id); NULL for commands from inside the platform
    (
        "ALTER TABLE commands ADD COLUMN actor INTEGER;"
        " CREATE TRIGGER commands_actor_immutable BEFORE UPDATE ON commands"
        " WHEN NEW.actor IS NOT OLD.actor"
        " BEGIN SELECT RAISE(ABORT, 'the actor of a command cannot change'); END;"
    ),
)


def iso(moment: datetime) -> str:
    """Fixed-width UTC text that sorts like the time."""
    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


@contextmanager
def _transaction(conn: sqlite3.Connection) -> Iterator[None]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def _event(
    conn: sqlite3.Connection, command_id: int, at: str, state: str, reason: str | None
) -> None:
    conn.execute(
        "INSERT INTO command_events (command_id, at, state, reason) VALUES (?, ?, ?, ?)",
        (command_id, at, state, reason),
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class NewCommand:
    """A command to store, in the state it is first stored in (`at`: when it got there).
    The manager hands out `command_id` (`next_id`) so it can reserve the command before it
    is stored; without one the database picks it."""

    key: str | None
    entity_id: str
    integration: str
    device_key: str
    point: str
    setpoint: str
    origin: str
    created_at: str
    state: CommandState
    at: str
    reason: str | None = None
    conflicts_with: int | None = None
    retry_after: float | None = None
    command_id: int | None = None
    actor: int | None = None


def insert_command(conn: sqlite3.Connection, command: NewCommand) -> int:
    """Append a command and the events that led to its first stored state: `queued` records
    requested, validated and queued; `rejected` records requested and rejected. Returns the
    id of the command."""
    state = command.state
    path = {
        CommandState.REQUESTED: (CommandState.REQUESTED,),
        CommandState.QUEUED: (CommandState.REQUESTED, CommandState.VALIDATED, CommandState.QUEUED),
        CommandState.REJECTED: (CommandState.REQUESTED, CommandState.REJECTED),
    }[state]
    with _transaction(conn):
        cursor = conn.execute(
            "INSERT INTO commands (id, key, entity_id, integration, device_key, point, setpoint,"
            " origin, state, reason, conflicts_with, retry_after, created_at, updated_at, actor)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                command.command_id,
                command.key,
                command.entity_id,
                command.integration,
                command.device_key,
                command.point,
                command.setpoint,
                command.origin,
                state.value,
                command.reason,
                command.conflicts_with,
                command.retry_after,
                command.created_at,
                command.at,
                command.actor,
            ),
        )
        command_id = int(cursor.lastrowid)
        for step in path:
            _event(
                conn, command_id, command.at, step.value, command.reason if step is state else None
            )
    return command_id


def _apply(
    conn: sqlite3.Connection,
    command_id: int,
    new: CommandState,
    *,
    at: str,
    reason: str | None,
    readback: str | None,
    sent_at: str | None,
    recovery: bool,
) -> None:
    row = conn.execute("SELECT state FROM commands WHERE id = ?", (command_id,)).fetchone()
    if row is None:
        raise KeyError(command_id)
    transition(CommandState(row[0]), new, recovery=recovery)
    conn.execute(
        "UPDATE commands SET state = ?, reason = COALESCE(?, reason),"
        " readback = COALESCE(?, readback), sent_at = COALESCE(?, sent_at), updated_at = ?"
        " WHERE id = ?",
        (new.value, reason, readback, sent_at, at, command_id),
    )
    _event(conn, command_id, at, new.value, reason)


def set_state(
    conn: sqlite3.Connection,
    command_id: int,
    new: CommandState,
    *,
    at: str,
    reason: str | None = None,
    readback: str | None = None,
    sent_at: str | None = None,
    recovery: bool = False,
) -> None:
    """Change the state and append the event in one transaction. Raises InvalidTransition."""
    with _transaction(conn):
        _apply(
            conn,
            command_id,
            new,
            at=at,
            reason=reason,
            readback=readback,
            sent_at=sent_at,
            recovery=recovery,
        )


def bump_duplicates(conn: sqlite3.Connection, command_id: int) -> None:
    conn.execute("UPDATE commands SET duplicates = duplicates + 1 WHERE id = ?", (command_id,))


def recover(conn: sqlite3.Connection, *, at: str) -> dict[str, int]:
    """Start-up: what was never sent fails (`restart`), what may have been sent becomes
    unknown. Nothing is sent again."""
    failed = unknown = 0
    with _transaction(conn):
        rows = conn.execute(
            "SELECT id, state FROM commands WHERE state IN"
            " ('requested','validated','queued','sent','pending_confirmation','unconfirmed')"
            " ORDER BY id"
        ).fetchall()
        for command_id, state in rows:
            target = (
                CommandState.UNKNOWN
                if state in ("sent", "pending_confirmation", "unconfirmed")
                else CommandState.FAILED
            )
            _apply(
                conn,
                command_id,
                target,
                at=at,
                reason="restart",
                readback=None,
                sent_at=None,
                recovery=True,
            )
            if target is CommandState.UNKNOWN:
                unknown += 1
            else:
                failed += 1
    return {"failed": failed, "unknown": unknown}


@dataclass(frozen=True, slots=True)
class RebuildRow:
    id: int
    key: str | None
    entity_id: str
    setpoint: str
    state: str
    reason: str | None
    created_at: str
    sent_at: str | None
    integration: str
    device_key: str
    point: str


def recent_for_rebuild(conn: sqlite3.Connection, *, since: str) -> list[RebuildRow]:
    """Commands created or sent since `since`, oldest first: the manager rebuilds its
    deduplication and spacing books from them."""
    rows = conn.execute(
        "SELECT id, key, entity_id, setpoint, state, reason, created_at, sent_at, integration,"
        " device_key, point FROM commands WHERE created_at >= ? OR (sent_at IS NOT NULL AND sent_at >= ?)"
        " ORDER BY id",
        (since, since),
    )
    return [RebuildRow(*row) for row in rows]


def prune(conn: sqlite3.Connection, *, before: str, limit: int = 500) -> int:
    """Delete finished commands last changed before `before` (never open ones and never an
    unknown one that is not reconciled), at most `limit`, with their events."""
    with _transaction(conn):
        ids = [
            row[0]
            for row in conn.execute(
                f"SELECT id FROM commands WHERE (state IN ({_PRUNABLE_STATES}) OR"
                " (state = 'unknown' AND reconciled = 1)) AND updated_at < ? ORDER BY id LIMIT ?",
                (before, limit),
            )
        ]
        if ids:
            conn.execute("UPDATE maintenance SET prune = 1")
            marks = ",".join("?" * len(ids))
            conn.execute(f"DELETE FROM command_events WHERE command_id IN ({marks})", ids)
            conn.execute(f"DELETE FROM commands WHERE id IN ({marks})", ids)
            conn.execute("UPDATE maintenance SET prune = 0")
    return len(ids)


def counts_by_state(conn: sqlite3.Connection) -> dict[str, int]:
    """Commands per state; an unknown one that was reconciled is not counted any more."""
    rows = conn.execute(
        "SELECT state, COUNT(*) FROM commands"
        " WHERE NOT (state = 'unknown' AND reconciled = 1) GROUP BY state"
    )
    return dict(rows)


def unknown_unreconciled(
    conn: sqlite3.Connection, *, after: int = 0, limit: int = 500
) -> list[tuple[int, str, str]]:
    """(id, entity id, setpoint) of the commands of unknown outcome not yet reconciled, with
    an id above `after`, at most `limit`: read page by page, so that rows that cannot be
    decided do not hide the ones behind them."""
    rows = conn.execute(
        "SELECT id, entity_id, setpoint FROM commands"
        " WHERE state = 'unknown' AND reconciled = 0 AND id > ? ORDER BY id LIMIT ?",
        (after, limit),
    )
    return [(row[0], row[1], row[2]) for row in rows]


def mark_reconciled(conn: sqlite3.Connection, command_id: int, *, at: str, reason: str) -> None:
    """Mark an unknown command as reconciled, once, and keep the outcome as an event. The state
    stays `unknown`: the log cannot tell whether the value comes from the command."""
    with _transaction(conn):
        changed = conn.execute(
            "UPDATE commands SET reconciled = 1 WHERE id = ? AND state = 'unknown'"
            " AND reconciled = 0",
            (command_id,),
        ).rowcount
        if changed != 1:
            raise sqlite3.IntegrityError("only an open unknown command can be reconciled")
        _event(conn, command_id, at, CommandState.UNKNOWN.value, reason)


def oldest_open(conn: sqlite3.Connection) -> str | None:
    marks = ",".join("?" * len(_OPEN))
    row = conn.execute(
        f"SELECT MIN(created_at) FROM commands WHERE state IN ({marks})", _OPEN
    ).fetchone()
    return row[0]


def next_id(conn: sqlite3.Connection) -> int:
    """The id the next command gets: one above the highest ever used (a pruned id is not
    reused)."""
    row = conn.execute("SELECT seq FROM sqlite_sequence WHERE name = 'commands'").fetchone()
    return (0 if row is None else int(row[0])) + 1


@dataclass(frozen=True, slots=True)
class CommandRow:
    id: int
    key: str | None
    entity_id: str
    integration: str
    device_key: str
    point: str
    setpoint: str
    origin: str
    state: str
    reason: str | None
    readback: str | None
    duplicates: int
    conflicts_with: int | None
    retry_after: float | None
    created_at: str
    sent_at: str | None
    updated_at: str
    reconciled: int
    actor: int | None = None


_ROW_COLUMNS = (
    "id, key, entity_id, integration, device_key, point, setpoint, origin, state, reason,"
    " readback, duplicates, conflicts_with, retry_after, created_at, sent_at, updated_at,"
    " reconciled, actor"
)


def list_commands(
    conn: sqlite3.Connection, *, limit: int, state: str | None, entity_id: str | None
) -> list[CommandRow]:
    """Newest first; the filters are bound parameters."""
    where, params = [], []
    if state is not None:
        where.append("state = ?")
        params.append(state)
    if entity_id is not None:
        where.append("entity_id = ?")
        params.append(entity_id)
    clause = f" WHERE {' AND '.join(where)}" if where else ""
    rows = conn.execute(
        f"SELECT {_ROW_COLUMNS} FROM commands{clause} ORDER BY id DESC LIMIT ?", (*params, limit)
    ).fetchall()
    return [CommandRow(*row) for row in rows]


def command_events(conn: sqlite3.Connection, command_id: int) -> list[tuple[str, str, str | None]]:
    return [
        (row[0], row[1], row[2])
        for row in conn.execute(
            "SELECT at, state, reason FROM command_events WHERE command_id = ? ORDER BY id",
            (command_id,),
        )
    ]


def fetch_command(conn: sqlite3.Connection, command_id: int) -> CommandRow | None:
    row = conn.execute(
        f"SELECT {_ROW_COLUMNS} FROM commands WHERE id = ?", (command_id,)
    ).fetchone()
    return None if row is None else CommandRow(*row)
