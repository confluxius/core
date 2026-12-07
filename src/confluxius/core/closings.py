"""Pure rules of the daily closings: which days are closed, how a day is cut, when a new
version is due. No clock, no storage."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta, tzinfo

from confluxius.core.balance import Assignment
from confluxius.core.statistics import StatRow


@dataclass(frozen=True, slots=True)
class StoredClosing:
    """One version of a closed day as stored; `roles` and `content` are JSON texts."""

    day: str
    version: int
    closed_at: str
    reason: str
    zone: str
    start_s: int
    end_s: int
    roles: str
    content: str


def _midnight(day: date, zone: tzinfo) -> int:
    return int(datetime.combine(day, time.min, tzinfo=zone).timestamp())


def day_bounds(day: date, zone: tzinfo) -> tuple[int, int]:
    """UTC seconds from local midnight to the next local midnight: 23 or 25 hours at a
    changeover."""
    return _midnight(day, zone), _midnight(day + timedelta(days=1), zone)


def closable_days(now: datetime, zone: tzinfo, wait: timedelta, lookback_days: int) -> list[date]:
    """The local days that are closed at `now` (their end plus `wait` has passed), at most
    `lookback_days` of them, oldest first."""
    day = now.astimezone(zone).date() - timedelta(days=1)
    while day_bounds(day, zone)[1] + wait.total_seconds() > now.timestamp():
        day -= timedelta(days=1)
    return [day - timedelta(days=n) for n in range(lookback_days - 1, -1, -1)]


def roles_of(assignment: Assignment) -> dict[str, list[str]]:
    """Quantity -> sorted entity ids that fed it."""
    return {
        quantity: sorted(source.entity_id for source in found)
        for quantity, found in assignment.sources.items()
        if found
    }


def canonical(content: Mapping) -> str:
    return json.dumps(content, sort_keys=True, separators=(",", ":"))


def revision_reason(
    latest: tuple[str, str] | None, content: Mapping, roles: Mapping[str, Sequence[str]]
) -> str | None:
    """None: nothing changed. `latest` is the (roles, content) JSON of the newest version.
    `closed` for the first version, `roles_changed` when the assignment differs from the
    newest version, otherwise `late_data`."""
    if latest is None:
        return "closed"
    if canonical(json.loads(latest[0])) != canonical(roles):
        return "roles_changed"
    if canonical(json.loads(latest[1])) != canonical(content):
        return "late_data"
    return None


def day_has_data(rows: Mapping[str, Sequence[StatRow]], day: date) -> bool:
    """Whether any row belongs to the local `day`; a row counts in the day of the offset
    stored with it, as in the balance."""
    for found in rows.values():
        for item in found:
            local = datetime.fromtimestamp(item.period_start + item.utc_offset_seconds, UTC)
            if local.date() == day:
                return True
    return False
