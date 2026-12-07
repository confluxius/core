"""What the interface learns about how far a target has got that sends from the history.

A plugin tells this in `describe()`. Nothing of it is passed on unchecked: a state is one of
the known ones, a cause is a short code, a time is read and written anew, and every other key
stays where it is."""

from __future__ import annotations

import re
from collections.abc import Mapping
from datetime import datetime

STATES = frozenset(
    {
        "starting",
        "ok",
        "unreachable",
        "login_refused",
        "unknown_target",
        "too_large",
        "rejected",
        "all_refused",
        "history_off",
        "resource_credentials",
    }
)
UNKNOWN = "unknown"
_CAUSE = re.compile(r"[a-z0-9_]{0,40}")


def delivery_of(described: Mapping[str, object], now: datetime) -> dict[str, object]:
    """`state` is None if the plugin says nothing (it does not run): that is not "ok"."""
    state = None
    if described:
        told = described.get("state")
        state = told if isinstance(told, str) and told in STATES else UNKNOWN
    cause = described.get("cause")
    since = _time(described.get("backlog_since"))
    success = _time(described.get("last_success"))
    return {
        "state": state,
        "cause": cause if isinstance(cause, str) and _CAUSE.fullmatch(cause) else "",
        "last_success": None if success is None else success.isoformat(),
        "backlog_age_seconds": None
        if since is None
        else max(0, int((now - since).total_seconds())),
        "gap": _gap(described.get("gap")),
    }


def _time(value: object) -> datetime | None:
    """An ISO 8601 time that names its zone."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return None if moment.utcoffset() is None else moment


def _gap(value: object) -> list[str] | None:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        return None
    ends = [_time(end) for end in value]
    if any(end is None for end in ends) or ends[0] > ends[1]:
        return None
    return [end.isoformat() for end in ends]
