"""Persistence of the last known states, with exact value round trips."""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterable
from datetime import UTC, datetime
from decimal import Decimal

from confluxius.core.state import State, Value
from confluxius.plugin_api.vocabulary import Flag, Quality
from confluxius.storage.database import Database

log = logging.getLogger(__name__)

_UPSERT = """
INSERT INTO last_states
    (entity_uid, value_type, value, measured_at, received_at, quality, flags)
VALUES (?, ?, ?, ?, ?, ?, ?)
ON CONFLICT(entity_uid) DO UPDATE SET
    value_type = excluded.value_type,
    value = excluded.value,
    measured_at = excluded.measured_at,
    received_at = excluded.received_at,
    quality = excluded.quality,
    flags = excluded.flags
"""


def encode_value(value: Value) -> tuple[str, str | None]:
    """Encode a value as (type, text); bool is checked before anything else."""
    if isinstance(value, bool):
        return "bool", "true" if value else "false"
    if isinstance(value, Decimal):
        return "decimal", str(value)
    if isinstance(value, str):
        return "text", value
    if value is None:
        return "none", None
    raise ValueError(f"unsupported value type {type(value).__name__}")


def decode_value(value_type: str, text: str | None) -> Value:
    """Inverse of encode_value; raises ValueError for an unknown type or bad text."""
    if value_type == "none":
        return None
    if text is None:
        raise ValueError(f"value of type {value_type} is missing")
    if value_type == "decimal":
        number = Decimal(text)
        if not number.is_finite():
            raise ValueError("non-finite decimal")
        return number
    if value_type == "bool":
        if text not in ("true", "false"):
            raise ValueError("invalid bool text")
        return text == "true"
    if value_type == "text":
        return text
    raise ValueError(f"unknown value type {value_type}")


def _encode_time(moment: datetime) -> str:
    return moment.astimezone(UTC).isoformat()


def _row(state: State) -> tuple[object, ...]:
    value_type, text = encode_value(state.value)
    return (
        state.entity_uid,
        value_type,
        text,
        _encode_time(state.measured_at),
        _encode_time(state.received_at),
        state.quality.value,
        ",".join(sorted(flag.value for flag in state.flags)),
    )


def _read(conn: sqlite3.Connection) -> list[tuple]:
    return conn.execute(
        "SELECT entity_uid, value_type, value, measured_at, received_at, quality, flags"
        " FROM last_states ORDER BY entity_uid"
    ).fetchall()


class StateStore:
    def __init__(self, db: Database) -> None:
        self._db = db

    def save(self, states: Iterable[State]) -> None:
        """Upsert the states in one transaction."""
        rows = [_row(state) for state in states]
        if rows:
            self._db.submit(lambda conn: conn.executemany(_UPSERT, rows))

    async def load(self) -> list[State]:
        states: list[State] = []
        for uid, value_type, text, measured, received, quality, flags in await self._db.call(_read):
            try:
                states.append(
                    State(
                        entity_uid=uid,
                        value=decode_value(value_type, text),
                        measured_at=datetime.fromisoformat(measured),
                        received_at=datetime.fromisoformat(received),
                        quality=Quality(quality),
                        flags=frozenset(Flag(f) for f in flags.split(",") if f),
                    )
                )
            except (ArithmeticError, ValueError):
                log.warning("skipping an unreadable state row")  # no uid: it may name a meter
        return states
