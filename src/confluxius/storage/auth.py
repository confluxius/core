"""Users and tokens in their own small database file `auth.db`.

The functions run inside the database thread (Database.call) and open their own transactions.
Anything that must keep at least one active operator (delete, demote, disable) checks it in
the same transaction as the change, so two concurrent requests cannot remove each other.
Only the SHA-256 of a token is stored, never the token.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

AUTH_DB = "auth.db"
LAST_OPERATOR = "last_operator"
UNKNOWN_USER = "unknown_user"
PASSWORD_WRONG = "password_wrong"
UNAUTHORIZED = "unauthorized"

# only append; AUTH_MIGRATIONS[n - 1] turns schema version n - 1 into n
AUTH_MIGRATIONS: tuple[str, ...] = (
    """
    CREATE TABLE users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL UNIQUE COLLATE NOCASE,
        role TEXT NOT NULL CHECK (role IN ('viewer', 'operator')),
        password TEXT NOT NULL,
        disabled INTEGER NOT NULL DEFAULT 0 CHECK (disabled IN (0, 1)),
        created_at TEXT NOT NULL
    );
    CREATE TABLE tokens (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER REFERENCES users (id),
        role TEXT NOT NULL CHECK (role IN ('viewer', 'operator')),
        hash TEXT NOT NULL UNIQUE,
        label TEXT NOT NULL DEFAULT '',
        created_at TEXT NOT NULL,
        expires_at TEXT,
        revoked_at TEXT,
        last_used_at TEXT
    );
    CREATE INDEX tokens_by_user ON tokens (user_id);
    """,
)


@dataclass(frozen=True, slots=True)
class UserRow:
    id: int
    name: str
    role: str
    password: str
    disabled: bool
    created_at: str


@dataclass(frozen=True, slots=True)
class TokenRow:
    id: int
    user_id: int | None
    role: str
    hash: str
    label: str
    created_at: str
    expires_at: str | None
    revoked_at: str | None
    last_used_at: str | None


_USER_COLUMNS = "id, name, role, password, disabled, created_at"
_TOKEN_COLUMNS = "id, user_id, role, hash, label, created_at, expires_at, revoked_at, last_used_at"


def _user(row: tuple) -> UserRow:
    return UserRow(row[0], row[1], row[2], row[3], bool(row[4]), row[5])


@contextmanager
def _transaction(conn: sqlite3.Connection) -> Iterator[None]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def insert_user(conn: sqlite3.Connection, name: str, role: str, password: str, now: str) -> int:
    """Raises sqlite3.IntegrityError for a name that exists (ignoring case)."""
    with _transaction(conn):
        cursor = conn.execute(
            "INSERT INTO users (name, role, password, created_at) VALUES (?, ?, ?, ?)",
            (name, role, password, now),
        )
        return int(cursor.lastrowid or 0)


def get_user(conn: sqlite3.Connection, name: str) -> UserRow | None:
    row = conn.execute(f"SELECT {_USER_COLUMNS} FROM users WHERE name = ?", (name,)).fetchone()
    return None if row is None else _user(row)


def list_users(conn: sqlite3.Connection) -> list[UserRow]:
    rows = conn.execute(f"SELECT {_USER_COLUMNS} FROM users ORDER BY id").fetchall()
    return [_user(row) for row in rows]


def user_count(conn: sqlite3.Connection) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM users").fetchone()[0])


def first_operator(conn: sqlite3.Connection) -> UserRow | None:
    """The active operator that was created first: the backups open with its password."""
    row = conn.execute(
        f"SELECT {_USER_COLUMNS} FROM users WHERE role = 'operator' AND disabled = 0"
        " ORDER BY id LIMIT 1"
    ).fetchone()
    return None if row is None else _user(row)


def count_active_operators(conn: sqlite3.Connection) -> int:
    return int(
        conn.execute(
            "SELECT COUNT(*) FROM users WHERE role = 'operator' AND disabled = 0"
        ).fetchone()[0]
    )


def _is_active_operator(row: UserRow) -> bool:
    return row.role == "operator" and not row.disabled


def update_user(
    conn: sqlite3.Connection,
    user_id: int,
    *,
    role: str | None = None,
    password: str | None = None,
    disabled: bool | None = None,
    now: str | None = None,
) -> str | None:
    """Change a user. Returns `last_operator` (and changes nothing) if that would leave no
    active operator and `unknown_user` for a row that is gone (nothing changed). A user that is disabled, changes role or gets a new password loses all its live tokens
    (`now` is their end), so no old token keeps an old role or an old secret."""
    with _transaction(conn):
        row = conn.execute(f"SELECT {_USER_COLUMNS} FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            return UNKNOWN_USER
        before = _user(row)
        after_role = before.role if role is None else role
        after_disabled = before.disabled if disabled is None else disabled
        stays = after_role == "operator" and not after_disabled
        if _is_active_operator(before) and not stays and count_active_operators(conn) <= 1:
            return LAST_OPERATOR
        conn.execute(
            "UPDATE users SET role = ?, disabled = ?, password = ? WHERE id = ?",
            (
                after_role,
                int(after_disabled),
                before.password if password is None else password,
                user_id,
            ),
        )
        changed = (
            (after_disabled and not before.disabled)
            or after_role != before.role
            or (password is not None and password != before.password)
        )
        if changed and now is not None:
            conn.execute(
                "UPDATE tokens SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
                (now, user_id),
            )
        return None


def change_password(
    conn: sqlite3.Connection,
    user_id: int,
    expected_hash: str,
    new_hash: str,
    keep_token_id: int,
    now: str,
) -> str | None:
    """Set a new password if the stored one is still `expected_hash` (`password_wrong` and
    nothing changed otherwise, `unknown_user` for a row that is gone, `unauthorized` when the
    user is locked or `keep_token_id` is no live token of this user). All live tokens of the
    user end at `now`, except `keep_token_id`: the session that asked stays signed in."""
    with _transaction(conn):
        row = conn.execute(f"SELECT {_USER_COLUMNS} FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            return UNKNOWN_USER
        alive = conn.execute(
            "SELECT 1 FROM tokens WHERE id = ? AND user_id = ? AND revoked_at IS NULL",
            (keep_token_id, user_id),
        ).fetchone()
        if _user(row).disabled or alive is None:
            return UNAUTHORIZED  # the session that asks is gone: a lock or a change came first
        if _user(row).password != expected_hash:
            return PASSWORD_WRONG
        conn.execute("UPDATE users SET password = ? WHERE id = ?", (new_hash, user_id))
        conn.execute(
            "UPDATE tokens SET revoked_at = ? WHERE user_id = ? AND id != ? AND revoked_at IS NULL",
            (now, user_id, keep_token_id),
        )
        return None


def delete_user(conn: sqlite3.Connection, user_id: int) -> str | None:
    """Delete a user and its tokens; `last_operator` (nothing changed) for the last one."""
    with _transaction(conn):
        row = conn.execute(f"SELECT {_USER_COLUMNS} FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            return UNKNOWN_USER
        if _is_active_operator(_user(row)) and count_active_operators(conn) <= 1:
            return LAST_OPERATOR
        conn.execute("DELETE FROM tokens WHERE user_id = ?", (user_id,))
        conn.execute("DELETE FROM users WHERE id = ?", (user_id,))
        return None


def insert_token(
    conn: sqlite3.Connection,
    user_id: int | None,
    role: str,
    token_hash: str,
    label: str,
    now: str,
    expires_at: str | None,
) -> int:
    with _transaction(conn):
        cursor = conn.execute(
            "INSERT INTO tokens (user_id, role, hash, label, created_at, expires_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, role, token_hash, label, now, expires_at),
        )
        return int(cursor.lastrowid or 0)


def insert_session_token(
    conn: sqlite3.Connection,
    user_id: int,
    expected_password: str,
    token_hash: str,
    label: str,
    now: str,
    expires_at: str,
) -> str | None:
    """Issue a login token only if the user still exists, is not disabled and still has the
    password that was just verified; the role comes from the row as it is now. Returns that
    role, or None when the user changed in the meantime (a login racing a demotion, a lock,
    a password change or a deletion must not get a token with the old rights)."""
    with _transaction(conn):
        row = conn.execute(f"SELECT {_USER_COLUMNS} FROM users WHERE id = ?", (user_id,)).fetchone()
        if row is None:
            return None
        user = _user(row)
        if user.disabled or user.password != expected_password:
            return None
        conn.execute(
            "INSERT INTO tokens (user_id, role, hash, label, created_at, expires_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (user_id, user.role, token_hash, label, now, expires_at),
        )
        return user.role


def session_token_id(conn: sqlite3.Connection, token_hash: str) -> int:
    return int(conn.execute("SELECT id FROM tokens WHERE hash = ?", (token_hash,)).fetchone()[0])


def list_tokens(conn: sqlite3.Connection, *, include_revoked: bool = False) -> list[TokenRow]:
    where = "" if include_revoked else " WHERE revoked_at IS NULL"
    rows = conn.execute(f"SELECT {_TOKEN_COLUMNS} FROM tokens{where} ORDER BY id").fetchall()
    return [TokenRow(*row) for row in rows]


def load_live_tokens(conn: sqlite3.Connection) -> list[TokenRow]:
    return list_tokens(conn)


def revoke_token(conn: sqlite3.Connection, token_id: int, now: str) -> bool:
    with _transaction(conn):
        cursor = conn.execute(
            "UPDATE tokens SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL", (now, token_id)
        )
        return cursor.rowcount > 0


def revoke_sessions(conn: sqlite3.Connection, now: str) -> None:
    """End every sign-in; the tokens made for machines stay."""
    with _transaction(conn):
        conn.execute(
            "UPDATE tokens SET revoked_at = ? WHERE label = 'session' AND user_id IS NOT NULL"
            " AND revoked_at IS NULL",
            (now,),
        )


def revoke_user_tokens(conn: sqlite3.Connection, user_id: int, now: str) -> None:
    with _transaction(conn):
        conn.execute(
            "UPDATE tokens SET revoked_at = ? WHERE user_id = ? AND revoked_at IS NULL",
            (now, user_id),
        )


def touch_token(conn: sqlite3.Connection, token_id: int, now: str) -> None:
    # one statement, no own transaction: it is also queued with `Database.submit`, which runs
    # it inside a batch transaction
    conn.execute("UPDATE tokens SET last_used_at = ? WHERE id = ?", (now, token_id))
