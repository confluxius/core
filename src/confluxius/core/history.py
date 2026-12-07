"""The shape of raw history values. They live in core because the storage writes them and
the status API shows them; the web layer may not import the storage."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Protocol

from confluxius.core.state import Value
from confluxius.plugin_api.history import HistoryBacklog
from confluxius.plugin_api.vocabulary import Quality


@dataclass(frozen=True, slots=True)
class RawPoint:
    ts_ms: int  # UTC milliseconds since the epoch
    value: Value
    quality: Quality


@dataclass(frozen=True, slots=True)
class HistoryRead:
    points: list[RawPoint]
    thinned: bool  # True if the points were reduced to the requested number


@dataclass(frozen=True, slots=True)
class ExportRow:
    seq: int  # the running number of the history row
    entity_uid: str
    point: RawPoint


@dataclass(frozen=True, slots=True)
class ExportPage:
    rows: tuple[ExportRow, ...]  # what the target may get, oldest number first
    end: int  # confirming the page moves the target to this number
    more: bool  # there may be more rows behind `end`
    unreadable: tuple[int, ...]  # numbers of rows it would have got that cannot be read


class HistoryExportAccess(Protocol):
    """How the plugin context reaches the positions of the export targets."""

    async def read(
        self, target: str, limit: int, sleep: Callable[[float], Awaitable[None]]
    ) -> ExportPage: ...

    async def commit(self, target: str, end: int) -> None: ...

    async def backlog(self, target: str) -> HistoryBacklog: ...
