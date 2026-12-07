"""What an export plugin that sends from the history gets to see."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from confluxius.plugin_api.contracts import EntityInfo, Value
from confluxius.plugin_api.vocabulary import Quality


@dataclass(frozen=True, slots=True)
class HistoryGap:
    """Cleanup deleted rows before the target had confirmed them: something may be missing
    between these times (UTC milliseconds)."""

    first_ms: int
    last_ms: int


@dataclass(frozen=True, slots=True)
class HistoryBacklog:
    """How far a target is behind: the time of the oldest history row it may get and has not
    confirmed (None: up to date), and the latest gap. Where only rows it may not get follow
    for a long stretch, the time of a later row stands for them."""

    oldest_ms: int | None
    gap: HistoryGap | None


@dataclass(frozen=True, slots=True)
class HistoryRow:
    """One recorded value. `entity` describes it as it is when the row is read."""

    entity: EntityInfo
    ts_ms: int  # UTC milliseconds since the epoch
    value: Value
    quality: Quality  # all qualities come; the plugin decides which it sends


@dataclass(frozen=True, slots=True)
class HistoryBatch:
    rows: tuple[HistoryRow, ...]  # in the order they were recorded
    unreadable: int  # rows that cannot be read: count them as refused
    unassigned: int  # rows skipped because no instance claimed their device: likewise
    end: int  # where `commit` moves the target to
    more: bool  # more rows wait behind this batch


class HistoryFeed(Protocol):
    async def read(self, limit: int = 5000) -> HistoryBatch:
        """The next rows after the confirmed position, looking at `limit` rows at most and
        never at more than 5000. It moves nothing: only `commit` does."""
        ...

    async def commit(self, batch: HistoryBatch) -> None:
        """The target has everything of this batch."""
        ...

    async def backlog(self) -> HistoryBacklog: ...
