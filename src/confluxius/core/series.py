"""Types of the series store that the web layer and the plugin host share.

A series holds forecasts or prices: points that are each valid for one resolution step. Every
changed publication is a new version of the same key, older versions stay readable.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from confluxius.plugin_api.series import Series, SeriesPoint, SeriesResult

MAX_POINTS = 10_000
MAX_UNIT = 16
NAME_PATTERN = re.compile(r"[a-z][a-z0-9_]{0,63}")
INSTANCE_PATTERN = re.compile(r"[a-z][a-z0-9_]*")


@dataclass(frozen=True, slots=True)
class SeriesInfo:
    key: str
    version: int
    created_at: datetime
    resolution_seconds: int
    unit: str
    point_count: int
    first: datetime | None  # start of the first point
    last: datetime | None  # start of the last point
    versions: int = 0  # stored versions of the key; only set by the list of keys


class SeriesUnavailable(Exception):
    """The series store is off or could not be read or written."""


class SeriesAccess(Protocol):
    async def publish(
        self,
        key: str,
        points: Sequence[SeriesPoint],
        *,
        resolution: timedelta,
        unit: str,
    ) -> SeriesResult: ...

    async def read(
        self, key: str, *, version: int | None = None, as_of: datetime | None = None
    ) -> Series | None: ...
