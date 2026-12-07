"""Time zones from the bundled `tzdata` package only, so that Windows and Linux (and a Pi with
a stale system database) give the same answers."""

from __future__ import annotations

import zoneinfo
from zoneinfo import ZoneInfo


def use_bundled_timezones() -> None:
    """Ignore the system's zone files; zone names are looked up in the `tzdata` package."""
    zoneinfo.reset_tzpath(to=())


def zone(name: str) -> ZoneInfo:
    """The zone of an IANA name. Every unusable name (unknown, empty, a path, a directory such
    as `Europe`) raises `KeyError`."""
    try:
        return ZoneInfo(name)
    except (ValueError, OSError) as error:
        raise KeyError(name) from error
