"""The history feed of one export instance: the rows its target may get, described."""

from __future__ import annotations

from collections.abc import Awaitable, Callable

from confluxius.core.history import HistoryExportAccess
from confluxius.plugin_api import EntityInfo
from confluxius.plugin_api.export import Selection
from confluxius.plugin_api.history import HistoryBacklog, HistoryBatch, HistoryRow

OWNER_GRACE = 300.0  # seconds an instance gets to register the devices it owns

_SELECTED, _LEFT_OUT, _OWNER_UNKNOWN = "selected", "left out", "owner unknown"


class PlatformHistoryFeed:
    """Implements HistoryFeed. `describe` gives the description of a value as it is now."""

    def __init__(
        self,
        access: HistoryExportAccess,
        target: str,
        selection: Selection | None,
        describe: Callable[[str], EntityInfo | None],
        sleep: Callable[[float], Awaitable[None]],
        monotonic: Callable[[], float],
    ) -> None:
        self._access = access
        self._target = target
        self._selection = selection
        self._describe = describe
        self._sleep = sleep
        self._monotonic = monotonic
        self._created = monotonic()

    async def read(self, limit: int = 5000) -> HistoryBatch:
        page = await self._access.read(self._target, limit, self._sleep)
        owners_overdue = self._monotonic() - self._created >= OWNER_GRACE
        infos: dict[str, EntityInfo | None] = {}
        verdicts: dict[str, str] = {}  # per value: this runs on the event loop in one piece
        rows: list[HistoryRow] = []
        unassigned, end, more = 0, page.end, page.more
        for row in page.rows:
            if row.entity_uid not in infos:
                infos[row.entity_uid] = self._describe(row.entity_uid)
            info = infos[row.entity_uid]
            if info is None:
                continue
            verdict = verdicts.get(row.entity_uid)
            if verdict is None:
                verdict = verdicts[row.entity_uid] = self._verdict(info)
            if verdict == _OWNER_UNKNOWN:
                if owners_overdue:
                    unassigned += 1
                    continue
                # the batch ends before this row, so that confirming it does not skip it
                end, more = row.seq - 1, False
                break
            if verdict != _SELECTED:
                continue
            point = row.point
            rows.append(HistoryRow(info, point.ts_ms, point.value, point.quality))
        unreadable = sum(1 for seq in page.unreadable if seq <= end)
        return HistoryBatch(tuple(rows), unreadable, unassigned, end, more)

    def _verdict(self, info: EntityInfo) -> str:
        if self._selection is None:
            return _SELECTED
        if self._selection.owner_needed(info):
            return _OWNER_UNKNOWN
        return _SELECTED if self._selection.selects(info) else _LEFT_OUT

    async def commit(self, batch: HistoryBatch) -> None:
        await self._access.commit(self._target, batch.end)

    async def backlog(self) -> HistoryBacklog:
        return await self._access.backlog(self._target)
