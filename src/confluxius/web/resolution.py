"""Which level of the history answers a request: raw values or statistics (concept, section 9)."""

from __future__ import annotations

import math
from datetime import datetime, timedelta

from confluxius.core.registry import EntityRecord
from confluxius.core.statistics import PERIODS
from confluxius.plugin_api.vocabulary import EntityType

RESOLUTIONS = ("auto", "raw", *PERIODS)
# raw values are read only for short spans: a long span costs seconds of database time on a Pi 2
RAW_MAX_SPAN = timedelta(hours=48)
# a client computes `from` as its clock minus the retention; the server's now is a little later
RETENTION_GRACE = timedelta(minutes=5)
# the shortest length of a period in seconds: bounds the number of periods of a request
PERIOD_SECONDS = {
    "hour": 3600,
    "day": 86400,
    "month": 28 * 86400,
    "year": 365 * 86400,
}


class NoLevel(Exception):
    """No level can answer; `code` is history_unavailable, statistics_unavailable or invalid_from."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def is_numeric(record: EntityRecord) -> bool:
    """True for entities with statistics: sensors and numbers with a unit."""
    description = record.description
    return (
        description.entity_type in (EntityType.SENSOR, EntityType.NUMBER)
        and description.unit is not None
    )


def choose_level(
    *,
    start: datetime,
    end: datetime,
    now: datetime,
    max_points: int,
    numeric: bool,
    raw_keep_days: int | None,
    statistics: bool,
) -> str:
    """The level `raw` or the finest period with at most `max_points` periods; raises NoLevel.

    `raw_keep_days` None means there is no raw history; `statistics` False means no statistics.
    """
    span = end - start
    raw_ok = raw_keep_days is not None and start >= (
        now - timedelta(days=raw_keep_days) - RETENTION_GRACE
    )
    if not numeric:
        if raw_keep_days is None:
            raise NoLevel("history_unavailable")
        return "raw"
    if span <= RAW_MAX_SPAN and raw_ok:
        return "raw"
    if not statistics:
        raise NoLevel("statistics_unavailable")
    seconds = span.total_seconds()
    for period in PERIODS:
        # a calendar period cut at `from` is returned too (hours start at `from`, so no cut)
        cut = 0 if period == "hour" else 1
        if math.ceil(seconds / PERIOD_SECONDS[period]) + cut <= max_points:
            return period
    raise NoLevel("invalid_from")
