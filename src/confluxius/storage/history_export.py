"""Where each export target that reads the history stands, and what it may get.

A target's position is the running number of the last history row it has confirmed. Per target
the values it must not get are kept, all of them, also those it never had: when one of them may
go out again, it does so only from the number reached then. So nothing older is ever resent,
and nothing depends on the clock. All changes are queued behind the history writes made so far.

A value may go out if the registry knows it, it is not switched off, the user has not removed
its device, the selection of the target allows it and so do `include` and `exclude` of the
YAML file. Where those ask which instance registered a device and none has yet in this run,
nothing changes: the stored state counts, and the feed of the plugin holds the rows back. That a device merely stops reporting a
value does not stop its stored rows (a meter can send a short telegram after a restart).
"""

from __future__ import annotations

import logging
import sqlite3
import time
from collections import deque
from collections.abc import Awaitable, Callable, Collection, Mapping
from dataclasses import dataclass, field, replace

from confluxius.core.export_selection import ExportSelection
from confluxius.core.history import ExportPage, ExportRow, RawPoint
from confluxius.core.outputs import is_value
from confluxius.core.registry import EntityRecord, Registry, RegistryError
from confluxius.plugin_api.export import Selection
from confluxius.plugin_api.history import HistoryBacklog, HistoryGap
from confluxius.storage.database import Database, transaction
from confluxius.storage.history import LAST_NUMBER, PENDING_ROWS, _decode

log = logging.getLogger(__name__)

MAX_ROWS = 5000  # rows one read looks at, whatever a plugin asks for
PAGE_ROWS = 500  # rows one database call reads for a target
PAGE_PAUSE = 0.05  # between two pages: decoding takes processor time
RETRY_SECONDS = 60.0  # between two tries to store what the database refused

_SET_ENTITY = (
    "INSERT OR REPLACE INTO export_entities (target, entity_uid, excluded, start_seq)"
    " VALUES (?, ?, ?, ?)"
)


@dataclass(frozen=True, slots=True)
class _Listed:
    """What `include` and `exclude` look at."""

    entity_id: str
    integration: str
    device_key: str


@dataclass(frozen=True, slots=True)
class TargetSpec:
    binding: str  # a stored position is only taken over by a target with the same binding
    selection: ExportSelection | None  # None: everything
    lists: Selection | None = None  # `include` and `exclude` of the YAML file


@dataclass(slots=True, eq=False)
class _Target:
    binding: str
    excluded: set[str] = field(default_factory=set)  # what it must not get right now
    # what the database refused to store; each is tried again every RETRY_SECONDS
    # may go out again, but the number to start from is not stored: stays left out
    unstored: set[str] = field(default_factory=set)
    # left out, but that is not stored: after a restart nothing would say so
    unsaved: set[str] = field(default_factory=set)
    # its position is not stored: it reads nothing, the stored one may belong to another
    unstarted: bool = False
    retry_at: float = 0.0
    selection: ExportSelection | None = None
    lists: Selection | None = None
    configured: bool = False  # False: only stored; its selection is unknown
    generation: int = 0  # rises with every change of what it may get


class HistoryExports:
    def __init__(
        self,
        db: Database,
        registry: Registry,
        flush: Callable[[], None],
        page_rows: int = PAGE_ROWS,
        monotonic: Callable[[], float] = time.monotonic,
        owner: Callable[[str], str | None] = lambda device_uid: None,
    ) -> None:
        self._db = db
        self._registry = registry
        self._flush = flush  # queues every history row published so far
        self._page_rows = page_rows
        self._monotonic = monotonic
        self._owner = owner  # the instance that registered a device in this run
        self._targets: dict[str, _Target] = {}
        self._removed: set[str] = set()  # values of devices the user removed
        # writes the database refused: which, of whom, for which values; filled by its thread
        self._failed: deque[tuple[str, _Target, set[str], float]] = deque()

    async def load(self) -> None:
        def work(conn: sqlite3.Connection) -> tuple[list, list, list]:
            return (
                conn.execute("SELECT target, binding FROM export_targets").fetchall(),
                conn.execute(
                    "SELECT target, entity_uid FROM export_entities WHERE excluded = 1"
                ).fetchall(),
                conn.execute("SELECT entity_uid FROM export_removed").fetchall(),
            )

        targets, excluded, removed = await self._db.call(work)
        self._targets = {name: _Target(binding) for name, binding in targets}
        for name, uid in excluded:
            if name in self._targets:
                self._targets[name].excluded.add(uid)
        self._removed = {uid for (uid,) in removed}

    # --- which targets there are -------------------------------------------------------

    def configure(
        self,
        targets: Mapping[str, TargetSpec],
        missing: Mapping[str, TargetSpec],
        forget: bool,
    ) -> None:
        """Take over the targets of the configuration. `targets` send from the history;
        `missing` are entries whose plugin was not found. Such an entry makes no target, but
        one that has a position of the same plugin keeps it and its selection counts: a value
        left out now must not get what was recorded meanwhile. With `forget`, every other
        stored target is deleted."""
        kept = {
            name: spec
            for name, spec in missing.items()
            if (known := self._targets.get(name)) is not None and known.binding == spec.binding
        }
        current = {**kept, **targets}
        if forget:
            for name in [name for name in self._targets if name not in current]:
                log.info("history export %s is not configured any more: position deleted", name)
                self.remove(name)
        for name, spec in current.items():
            self.add(name, spec)

    def add(self, target: str, spec: TargetSpec) -> None:
        known = self._targets.get(target)
        if known is None or known.binding != spec.binding:
            self._start(target, spec)
            return
        known.selection, known.lists, known.configured = spec.selection, spec.lists, True
        known.generation += 1
        self.reconcile()

    def _start(self, name: str, spec: TargetSpec) -> None:
        """A target without a position: it gets what is written from now on."""
        self._restore_removed()
        target = _Target(spec.binding, selection=spec.selection, lists=spec.lists, configured=True)
        target.excluded = self._refused(target)
        self._targets[name] = target
        excluded = [(name, uid, 1, None) for uid in sorted(target.excluded)]

        def work(conn: sqlite3.Connection) -> None:
            conn.execute("DELETE FROM export_entities WHERE target = ?", (name,))
            conn.execute(
                "INSERT OR REPLACE INTO export_targets (target, binding, position)"
                f" VALUES (?, ?, ({LAST_NUMBER}))",
                (name, spec.binding),
            )
            conn.executemany(_SET_ENTITY, excluded)

        self._submit(work, flush=True, done=self._outcome({"start": (target, set())}))
        log.warning(
            "history export %s has no stored position: it sends what is recorded from now on,"
            " nothing older",
            name,
        )

    def remove(self, target: str) -> None:
        if self._targets.pop(target, None) is None:
            return

        def work(conn: sqlite3.Connection) -> None:
            conn.execute("DELETE FROM export_targets WHERE target = ?", (target,))
            conn.execute("DELETE FROM export_entities WHERE target = ?", (target,))

        self._submit(work)

    # --- what they may get -------------------------------------------------------------

    def stamp(self, target: str) -> object:
        """Another one whenever what the target may get has changed or it was made anew."""
        known = self._targets.get(target)
        return None if known is None else (known, known.generation)

    def allowed_records(self, target: str) -> list[EntityRecord]:
        """The registered values the target may get."""
        known = self._targets.get(target)
        if known is None or not known.configured:
            return []
        return [
            r
            for r in self._registry.entities()
            if is_value(r.description)
            and self._allowed(known, r)
            and self._listed(known, r) is not False
        ]

    def set_selection(self, target: str, selection: ExportSelection | None) -> None:
        known = self._targets.get(target)
        if known is None or not known.configured:
            return
        known.selection = selection
        known.generation += 1
        self.reconcile()

    def entities_removed(self, entity_uids: Collection[str]) -> None:
        """The user removed the device of these values. Call it once the registry has them
        orphaned; they count as removed until the registry has them without that mark."""
        uids = sorted(set(entity_uids) - self._removed)
        if uids:
            self._removed.update(uids)
            self._submit(
                lambda conn: conn.executemany(
                    "INSERT OR IGNORE INTO export_removed VALUES (?)", [(uid,) for uid in uids]
                )
            )
        self.reconcile()

    def reconcile(self) -> None:
        """Take over every change of what a target may get. A value that may go out again does
        so from the number reached now; without such a change nothing is written."""
        self._take_over_failures()
        self._restore_removed()
        now = self._monotonic()
        for name, target in list(self._targets.items()):
            if not target.configured:
                continue
            due = now >= target.retry_at
            if target.unstarted:
                if due:  # from the number reached now: nothing older
                    self._start(name, TargetSpec(target.binding, target.selection, target.lists))
                continue
            if due:
                target.unstored.clear()
            self._reconcile(name, target)
            if due and target.unsaved:
                self._save_left_out(name, target)

    def _reconcile(self, name: str, target: _Target) -> None:
        refused = self._refused(target)
        target.unstored -= refused  # left out in any case: choosing it again is a new try
        newly = refused - target.excluded
        again = {
            uid
            for uid in target.excluded - refused - target.unstored
            if (record := self._record(uid)) is not None
            and self._listed(target, record) is not None
        }
        if not newly and not again:
            return
        target.excluded = (target.excluded | newly) - again
        target.unsaved -= again  # the start number says it all
        target.generation += 1
        out = [(name, uid, 1, None) for uid in sorted(newly)]
        back = [(name, uid) for uid in sorted(again)]

        def work(conn: sqlite3.Connection) -> None:
            conn.executemany(_SET_ENTITY, out)
            conn.executemany(
                "INSERT OR REPLACE INTO export_entities"
                f" (target, entity_uid, excluded, start_seq) VALUES (?, ?, 0, ({LAST_NUMBER}))",
                back,
            )

        failed = {}
        if newly:
            failed["out"] = (target, newly)
        if again:
            failed["back"] = (target, again)
        # what was published before a value may go out again must get a lower number
        self._submit(work, flush=bool(again), done=self._outcome(failed))

    def _save_left_out(self, name: str, target: _Target) -> None:
        uids = target.unsaved & target.excluded
        target.unsaved = set()
        rows = [(name, uid, 1, None) for uid in sorted(uids)]
        if rows:
            self._submit(
                lambda conn: conn.executemany(_SET_ENTITY, rows),
                done=self._outcome({"out": (target, uids)}),
            )

    def _outcome(
        self, failed: Mapping[str, tuple[_Target, set[str]]]
    ) -> Callable[[BaseException | None], None]:
        def done(error: BaseException | None) -> None:
            # in the database thread, and before the answer to any later database call
            if error is not None:
                now = self._monotonic()
                self._failed.extend(
                    (kind, target, uids, now) for kind, (target, uids) in failed.items()
                )

        return done

    def _take_over_failures(self) -> None:
        """What the database refused to store must not count as stored."""
        while self._failed:
            kind, target, uids, failed_at = self._failed.popleft()
            target.retry_at = failed_at + RETRY_SECONDS
            target.generation += 1
            if kind == "start":
                target.unstarted = True
            elif kind == "out":
                target.unsaved |= uids
            else:
                # without a stored start number nothing would hold the older rows of these
                # values back; and it is open whether leaving them out ever was stored
                target.excluded |= uids
                target.unstored |= uids
                target.unsaved |= uids

    def _restore_removed(self) -> None:
        back = sorted(
            uid
            for uid in self._removed
            if (record := self._record(uid)) is not None and not record.orphaned
        )
        if back:  # the device was set up again
            self._removed.difference_update(back)
            self._submit(
                lambda conn: conn.executemany(
                    "DELETE FROM export_removed WHERE entity_uid = ?", [(uid,) for uid in back]
                )
            )

    def _record(self, uid: str) -> EntityRecord | None:
        try:
            return self._registry.entity(uid)
        except RegistryError:
            return None

    def _allowed(self, target: _Target, record: EntityRecord) -> bool:
        return (
            record.overrides.enabled
            and record.uid not in self._removed
            and (
                target.selection is None
                or target.selection.allows(record.device_uid, record.description.point)
            )
        )

    def _listed(self, target: _Target, record: EntityRecord) -> bool | None:
        """What `include` and `exclude` of the YAML file say; None: no verdict yet."""
        lists = target.lists
        if lists is None:
            return True
        view = _Listed(record.entity_id, self._owner(record.device_uid) or "", "")
        if lists.owner_needed(view):
            return None
        try:
            key = self._registry.device(record.device_uid).device_key
        except RegistryError:
            key = ""
        return lists.selects(replace(view, device_key=key))

    def _passes_lists(self, target: _Target, record: EntityRecord) -> bool:
        listed = self._listed(target, record)
        # no verdict yet: what was left out stays out, the rest the feed holds back
        return record.uid not in target.excluded if listed is None else listed

    def _refused(self, target: _Target) -> set[str]:
        return {
            r.uid
            for r in self._registry.entities()
            if not self._allowed(target, r) or self._listed(target, r) is False
        }

    def _submit(
        self,
        work: Callable[[sqlite3.Connection], object],
        *,
        flush: bool = False,
        done: Callable[[BaseException | None], None] | None = None,
    ) -> None:
        try:
            if flush:
                self._flush()
            self._db.submit(work, done=done)
        except RuntimeError as error:  # the database is closed: the platform is stopping
            log.warning("history export: a change was not stored: %s", type(error).__name__)

    # --- reading -----------------------------------------------------------------------

    async def read(
        self, target: str, limit: int, sleep: Callable[[float], Awaitable[None]]
    ) -> ExportPage:
        """The rows behind the position that the target may get, looking at `limit` rows at
        most, never more than MAX_ROWS. Nothing moves: only `commit` does."""
        limit = min(limit, MAX_ROWS)
        nothing = ExportPage((), 0, False, ())
        known = self._targets.get(target)
        if known is None or not known.configured:
            return nothing
        self.reconcile()
        position = await self._db.call(lambda conn: self._position(conn, target))
        if position is None:
            return nothing

        found, after, more = await self._read_pages(position, limit, sleep)

        # A database call hands over control after its work is done: a value could be left
        # out and chosen again in that moment. So the start numbers are read until nothing
        # changed meanwhile, and the rows are filtered without any await after that.
        while True:
            self.reconcile()
            generation = known.generation
            starts = await self._db.call(lambda conn: self._starts(conn, target))
            self.reconcile()
            if self._targets.get(target) is not known:
                return nothing  # removed or started anew meanwhile
            if known.generation == generation:
                break
        if known.unstarted:
            return nothing  # the position read above may belong to another plugin
        rows, unreadable = self._sendable(found, known, starts)
        return ExportPage(tuple(rows), after, more, tuple(unreadable))

    async def _read_pages(
        self, position: int, limit: int, sleep: Callable[[float], Awaitable[None]]
    ) -> tuple[list[tuple[int, str, RawPoint | None]], int, bool]:
        """Up to `limit` rows behind `position`, page by page with a pause between; also the
        last row number looked at and whether there are more."""
        found: list[tuple[int, str, RawPoint | None]] = []
        after, more = position, False
        while len(found) < limit:
            size = min(self._page_rows, limit - len(found))
            page = await self._db.call(
                lambda conn, after=after, size=size: self._page(conn, after, size)
            )
            found += page
            more = len(page) == size
            if page:
                after = page[-1][0]
            if not more or len(found) >= limit:
                break
            await sleep(PAGE_PAUSE)
        return found, after, more

    def _sendable(
        self,
        found: list[tuple[int, str, RawPoint | None]],
        known: _Target,
        starts: Mapping[str, int],
    ) -> tuple[list[ExportRow], list[int]]:
        """The rows the target may get and the numbers of the unreadable ones among them."""
        rows: list[ExportRow] = []
        unreadable: list[int] = []
        # asked once per value, not per row: this runs on the event loop without a pause
        allowed: dict[str, bool] = {}
        for seq, uid, point in found:
            may = allowed.get(uid)
            if may is None:
                may = allowed[uid] = self._may_send(known, uid)
            if not may or seq <= starts.get(uid, 0):
                continue
            if point is None:
                unreadable.append(seq)
            else:
                rows.append(ExportRow(seq, uid, point))
        return rows, unreadable

    def _may_send(self, known: _Target, uid: str) -> bool:
        record = self._record(uid)
        return (
            record is not None
            and is_value(record.description)  # old rows of what is a button now
            and uid not in known.unstored
            and self._allowed(known, record)
            and self._passes_lists(known, record)
        )

    @staticmethod
    def _oldest(conn: sqlite3.Connection, target: str, position: int) -> int | None:
        blocked = {
            uid: (excluded, start)
            for uid, excluded, start in conn.execute(
                "SELECT entity_uid, excluded, start_seq FROM export_entities WHERE target = ?",
                (target,),
            )
        }
        waiting = conn.execute(
            "SELECT r.seq, h.entity_uid, r.ts"
            " FROM raw_history r INDEXED BY raw_history_seq CROSS JOIN history_entities h"
            " WHERE h.id = r.entity AND r.seq > ? ORDER BY r.seq LIMIT ?",
            (position, MAX_ROWS + 1),
        )
        try:
            for looked, (seq, uid, ts) in enumerate(waiting):
                excluded, start = blocked.get(uid, (0, None))
                if looked == MAX_ROWS or (not excluded and seq > (start or 0)):
                    return ts
            return None
        finally:
            waiting.close()  # an open statement would keep its read of the database

    @staticmethod
    def _position(conn: sqlite3.Connection, target: str) -> int | None:
        found = conn.execute(
            "SELECT position FROM export_targets WHERE target = ?", (target,)
        ).fetchone()
        return None if found is None else found[0]

    @staticmethod
    def _page(conn: sqlite3.Connection, after: int, size: int) -> list:
        # decoded here, in the database thread: on the event loop it would stall everything
        return [
            (seq, uid, _decode(uid, tuple(row)))
            for seq, uid, *row in conn.execute(PENDING_ROWS, (after, size)).fetchall()
        ]

    @staticmethod
    def _starts(conn: sqlite3.Connection, target: str) -> dict[str, int]:
        return dict(
            conn.execute(
                "SELECT entity_uid, start_seq FROM export_entities"
                " WHERE target = ? AND excluded = 0",
                (target,),
            ).fetchall()
        )

    async def commit(self, target: str, end: int) -> None:
        """The target has everything up to `end`. The position only moves forward, and a
        removed target does not come back."""

        def work(conn: sqlite3.Connection) -> None:
            conn.execute(
                "UPDATE export_targets SET position = ? WHERE target = ? AND position < ?",
                (end, target, end),
            )
            conn.execute(
                "DELETE FROM export_entities WHERE target = ? AND excluded = 0 AND start_seq <= ?",
                (target, end),
            )

        await self._db.call(transaction(work))

    async def backlog(self, target: str) -> HistoryBacklog:
        """Rows the target may never get do not count. At most MAX_ROWS are looked at: if
        none of them counts and more wait, the first one not looked at stands for the rest,
        so a backlog is never taken for none. What only the plugin leaves out (invalid
        values) still counts until it is confirmed."""
        self.reconcile()  # a value that is new to the registry gets its verdict

        def work(conn: sqlite3.Connection) -> HistoryBacklog:
            found = conn.execute(
                "SELECT position, gap_first_ms, gap_last_ms FROM export_targets WHERE target = ?",
                (target,),
            ).fetchone()
            if found is None:
                return HistoryBacklog(None, None)
            position, first, last = found
            gap = None if first is None else HistoryGap(first, last)
            return HistoryBacklog(self._oldest(conn, target, position), gap)

        found = await self._db.call(work)
        self._take_over_failures()
        known = self._targets.get(target)
        if known is not None and known.unstarted:
            return HistoryBacklog(None, None)
        return found
