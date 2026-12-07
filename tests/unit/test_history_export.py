"""Positions of export targets that read the history: what they get, from where on."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from test_history_cleaner import cleaner
from test_history_writer import NoSink
from test_plugin_context import discovery

from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.export_selection import ExportSelection
from confluxius.core.registry import EntityOverrides, Registry, device_uid, entity_uid
from confluxius.core.state import State
from confluxius.plugin_api.export import Selection
from confluxius.plugin_api.history import HistoryBacklog, HistoryGap
from confluxius.plugin_api.vocabulary import Quality
from confluxius.storage import history_export
from confluxius.storage.database import Database
from confluxius.storage.history import HistoryStore, raw_row
from confluxius.storage.history_export import RETRY_SECONDS, HistoryExports, TargetSpec

NOW = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)
A = device_uid("sim", "A")
B = device_uid("sim", "B")
A_POWER = entity_uid("sim", "A", "power")
A_ENERGY = entity_uid("sim", "A", "energy")
B_POWER = entity_uid("sim", "B", "power")
YEAR_2026 = 1_795_000_000_000
YEAR_2030 = 1_900_000_000_000


def chosen(new_devices=False, **devices):
    named = {device_uid("sim", key): value for key, value in devices.items()}
    return ExportSelection.from_entry({"new_devices": new_devices, "devices": named})


def spec(selection=None, binding="plugin", **lists):
    made = TargetSpec(binding, selection)
    if lists:  # include= and exclude=, as in the YAML file
        made = replace(
            made, lists=Selection.from_settings(lists.get("include", {}), lists.get("exclude", {}))
        )
    return made


class Rig:
    """A real database, history store and registry; the writer is a list of waiting rows."""

    def __init__(self, path, page_rows=500):
        self.path, self.page_rows = path, page_rows
        self.registry = Registry(default_catalog(), NoSink())
        self.waiting, self.flushes, self.pauses = [], 0, []
        self.clock_ms = YEAR_2026
        self.seconds = 0.0  # the monotonic clock of the service
        self.owners = {}  # the instance that registered a device in this run

    async def __aenter__(self):
        self.db = Database(self.path)
        await self.db.open(NOW)
        self.store = HistoryStore(self.db)
        await self.restart()
        return self

    async def __aexit__(self, *exc):
        await self.db.close()

    async def restart(self):
        """A new service over the same database, as after a program start."""
        self.exports = HistoryExports(
            self.db,
            self.registry,
            self.flush,
            self.page_rows,
            monotonic=lambda: self.seconds,
            owner=self.owners.get,
        )
        await self.exports.load()

    def configure(self, missing=None, forget=True, **targets):
        self.exports.configure(targets, missing or {}, forget)

    def device(self, key="A", points=("energy", "power")):
        uid = device_uid("sim", key)
        if uid not in {d.uid for d in self.registry.devices()}:
            self.registry.add_device("sim", key, name=f"Device {key}")
        self.registry.sync_entities(uid, discovery(key, points).entities)
        return uid

    def wait(self, uid, value, ms=None):
        """A row that waits for the next bundle."""
        if ms is None:
            self.clock_ms += 1000
            ms = self.clock_ms
        moment = datetime.fromtimestamp(ms / 1000, UTC)
        state = State(
            entity_uid=uid,
            value=Decimal(value),
            measured_at=moment,
            received_at=moment,
            quality=Quality.VALID,
        )
        self.waiting.append(raw_row(state, ms))

    def put(self, uid, value, ms=None):
        self.wait(uid, value, ms)
        self.write()

    def write(self):
        rows, self.waiting = self.waiting, []
        self.store.write(rows)

    def flush(self):
        self.flushes += 1
        self.write()

    async def sleep(self, seconds):
        self.pauses.append(seconds)

    async def page(self, target="out", limit=5000):
        return await self.exports.read(target, limit, self.sleep)

    async def values(self, target="out", limit=5000):
        page = await self.page(target, limit)
        return [int(row.point.value) for row in page.rows]

    async def take(self, target="out", limit=5000):
        """Read, remember what came and confirm it."""
        page = await self.page(target, limit)
        await self.exports.commit(target, page.end)
        return [int(row.point.value) for row in page.rows]


def run(path, body, **kwargs):
    async def main():
        async with Rig(path, **kwargs) as rig:
            return await body(rig)

    return asyncio.run(main())


def test_a_new_target_gets_nothing_older(tmp_path):
    async def body(rig):
        rig.device()
        rig.put(A_POWER, 1)
        rig.wait(A_POWER, 2)  # still waiting for its bundle when the target is made
        rig.exports.add("out", spec())
        rig.put(A_POWER, 3)
        return await rig.values()

    assert run(tmp_path / "db", body) == [3]


def test_a_clock_ahead_at_creation_loses_nothing(tmp_path):
    async def body(rig):
        rig.device()
        rig.put(A_POWER, 1, YEAR_2030)
        rig.exports.add("out", spec())
        rig.put(A_POWER, 2, YEAR_2026)
        rig.put(A_POWER, 3, YEAR_2026 + 1000)
        return await rig.values()

    assert run(tmp_path / "db", body) == [2, 3]


def test_commit_moves_forward_only_and_survives_a_restart(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec())
        rig.put(A_POWER, 1)
        early = await rig.page()
        rig.put(A_POWER, 2)
        first = await rig.take()
        await rig.exports.commit("out", early.end)  # a stale confirmation
        rig.put(A_POWER, 3)
        await rig.restart()
        rig.configure(out=spec())
        return first, await rig.values()

    assert run(tmp_path / "db", body) == ([1, 2], [3])


def test_a_restart_keeps_the_backlog(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec())
        rig.put(A_POWER, 1)
        stored = rig.registry.devices(), rig.registry.entities()
        rig.registry = Registry(default_catalog(), NoSink())
        rig.registry.load(*stored)  # as a program start builds it
        await rig.restart()
        rig.configure(out=spec())
        return await rig.values()

    assert run(tmp_path / "db", body) == [1]


def test_read_without_commit_gives_the_same_rows(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec())
        rig.put(A_POWER, 1)
        return await rig.values(), await rig.values()

    assert run(tmp_path / "db", body) == ([1], [1])


def test_a_deselected_value_leaves_the_backlog(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec(chosen(A="all")))
        rig.put(A_POWER, 1)
        rig.put(A_ENERGY, 2)
        before = await rig.values()
        rig.exports.set_selection("out", chosen(A=["energy"]))
        return before, await rig.values()

    assert run(tmp_path / "db", body) == ([1, 2], [2])


def test_a_reselected_value_gets_nothing_older(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec(chosen(A="all")))
        rig.put(A_POWER, 1)
        rig.exports.set_selection("out", chosen(A=["energy"]))
        rig.put(A_POWER, 2)
        rig.wait(A_POWER, 3)  # waiting when the value is chosen again
        rig.exports.set_selection("out", chosen(A="all"))
        rig.exports.set_selection("out", chosen(A="none"))
        rig.exports.set_selection("out", chosen(A="all"))
        rig.put(A_POWER, 4)
        return await rig.values()

    assert run(tmp_path / "db", body) == [4]


def test_a_never_selected_value_chosen_during_a_backlog_gets_nothing_older(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec(chosen(A=["energy"])))
        rig.put(A_POWER, 1)
        rig.put(A_ENERGY, 2)
        rig.exports.set_selection("out", chosen(A="all"))
        rig.put(A_POWER, 3)
        return await rig.values()

    assert run(tmp_path / "db", body) == [2, 3]


def test_a_change_while_stopped_counts_like_a_live_change(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec(chosen(A=["energy"])))
        rig.put(A_POWER, 1)
        rig.put(A_ENERGY, 2)
        await rig.restart()
        rig.configure(out=spec(chosen(A="all")))
        rig.put(A_POWER, 3)
        return await rig.values()

    assert run(tmp_path / "db", body) == [2, 3]


def test_a_new_device_that_may_go_out_starts_with_its_first_row(tmp_path):
    async def body(rig):
        rig.configure(out=spec(chosen(new_devices=True)))
        rig.device("B")
        rig.exports.reconcile()
        rig.put(B_POWER, 1)
        rig.put(B_POWER, 2)
        return await rig.values()

    assert run(tmp_path / "db", body) == [1, 2]


def test_a_new_device_left_out_starts_when_chosen(tmp_path):
    async def body(rig):
        rig.configure(out=spec(chosen()))
        rig.device("B")
        rig.exports.reconcile()
        rig.put(B_POWER, 1)
        rig.exports.set_selection("out", chosen(B="all"))
        rig.put(B_POWER, 2)
        return await rig.values()

    assert run(tmp_path / "db", body) == [2]


@pytest.mark.parametrize("restarted", [False, True])
def test_a_removed_device_is_not_sent_and_gets_nothing_older_when_it_returns(tmp_path, restarted):
    async def body(rig):
        rig.device()
        rig.configure(out=spec())
        rig.put(A_POWER, 1)  # in the backlog when the device is removed
        orphaned = rig.registry.orphan_device(A)
        rig.exports.entities_removed(orphaned)
        removed = await rig.values()
        rig.put(A_POWER, 2)
        if restarted:
            await rig.restart()
            rig.configure(out=spec())
        stopped = await rig.values()
        rig.device()  # set up again
        rig.exports.reconcile()
        rig.put(A_POWER, 3)
        return removed, stopped, await rig.values()

    assert run(tmp_path / "db", body) == ([], [], [3])


def test_a_value_a_device_stops_reporting_keeps_its_backlog(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec())
        rig.put(A_POWER, 1)
        rig.device(points=("energy",))  # a short telegram: power is orphaned
        rig.exports.reconcile()
        during = await rig.values()
        rig.device()
        rig.exports.reconcile()
        return during, await rig.values()

    assert run(tmp_path / "db", body) == ([1], [1])


def test_a_switched_off_value_is_not_sent(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec())
        rig.put(A_POWER, 1)
        rig.registry.set_overrides(A_POWER, EntityOverrides(enabled=False))
        return await rig.values()

    assert run(tmp_path / "db", body) == []


@pytest.mark.parametrize("after_call", [1, 2])
def test_a_reselection_right_after_a_database_call_brings_nothing_older(tmp_path, after_call):
    """Call 1 is the page of rows, call 2 reads the start numbers."""

    async def body(rig):
        rig.device()
        rig.configure(out=spec(chosen(A="all")))
        rig.put(A_POWER, 1)
        rig.put(A_ENERGY, 2)
        original, calls = rig.db.call, []

        async def call(work):
            result = await original(work)
            calls.append(work)
            if len(calls) == after_call + 1:  # the first call of a read asks for the position
                rig.exports.set_selection("out", chosen(A=["energy"]))
                rig.exports.set_selection("out", chosen(A="all"))
            return result

        rig.db.call = call
        try:
            return await rig.values()
        finally:
            rig.db.call = original

    assert run(tmp_path / "db", body) == [2]


def test_a_value_the_registry_does_not_know_is_refused(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec())
        rig.put(A_POWER, 1)
        rig.put("sim:A:ghost", 2)
        page = await rig.page()
        return [int(r.point.value) for r in page.rows], page.end

    assert run(tmp_path / "db", body) == ([1], 2)


def test_a_backlog_of_refused_rows_is_passed(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec(chosen(A=["energy"])))
        for number in range(1200):
            rig.wait(A_POWER, number)
        rig.write()
        found = []
        for _ in range(3):
            page = await rig.page(limit=500)
            await rig.exports.commit("out", page.end)
            found.append((len(page.rows), page.end, page.more))
        return found

    assert run(tmp_path / "db", body) == [(0, 500, True), (0, 1000, True), (0, 1200, False)]


def test_a_selection_change_during_a_read_applies_to_its_result(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec(chosen(A="all")))
        for number in range(4):
            rig.put(A_POWER, number)
            rig.put(A_ENERGY, 100 + number)

        async def sleep(seconds):
            rig.exports.set_selection("out", chosen(A=["energy"]))

        page = await rig.exports.read("out", 5000, sleep)
        return [int(r.point.value) for r in page.rows]

    assert run(tmp_path / "db", body, page_rows=3) == [100, 101, 102, 103]


def test_pages_are_bounded_and_pause(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec())
        for number in range(10):
            rig.put(A_POWER, number)
        return await rig.values(), rig.pauses

    assert run(tmp_path / "db", body, page_rows=3) == (list(range(10)), [0.05] * 3)


def test_nothing_is_flushed_without_a_transition(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec(chosen(A=["energy"])))
        before = rig.flushes
        rig.exports.reconcile()
        rig.exports.set_selection("out", chosen(A=["energy"]))
        await rig.page()
        return rig.flushes - before

    assert run(tmp_path / "db", body) == 0


@pytest.mark.parametrize(("binding", "expected"), [("plugin", [1, 9, 2]), ("another", [2])])
def test_a_position_is_bound_to_its_plugin(tmp_path, binding, expected):
    async def body(rig):
        rig.device()
        rig.configure(out=spec())
        rig.put(A_POWER, 1)
        await rig.restart()
        rig.wait(A_POWER, 9)
        rig.write()
        rig.configure(out=spec(binding=binding))
        rig.put(A_POWER, 2)
        return await rig.values()

    assert run(tmp_path / "db", body) == expected


@pytest.mark.parametrize(
    ("missing", "forget", "expected"),
    [
        (None, True, [2]),  # gone from the configuration, or no history reader any more
        (None, False, [1, 2]),  # a configuration that may be incomplete forgets nothing
        ("plugin", True, [1, 2]),  # still there, only its plugin was not found
        ("another", True, [2]),  # another plugin under the same id, even a missing one
        ("another", False, [1, 2]),
    ],
)
def test_a_target_absent_from_the_configuration_is_forgotten(tmp_path, missing, forget, expected):
    async def body(rig):
        rig.device()
        rig.configure(out=spec())
        rig.put(A_POWER, 1)
        await rig.restart()
        # a start at which the target has no usable plugin
        rig.exports.configure({}, {} if missing is None else {"out": spec(binding=missing)}, forget)
        await rig.restart()
        rig.configure(out=spec())
        rig.put(A_POWER, 2)
        return await rig.values()

    assert run(tmp_path / "db", body) == expected


def test_a_selection_counts_while_the_plugin_is_missing(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec(chosen(A="all")))
        rig.put(A_POWER, 1)
        await rig.restart()
        rig.configure(missing={"out": spec(chosen(A=["energy"]))})  # power is left out
        rig.put(A_POWER, 2)
        await rig.restart()
        rig.configure(out=spec(chosen(A="all")))
        rig.put(A_POWER, 3)
        return await rig.values()

    assert run(tmp_path / "db", body) == [3]


def test_a_missing_plugin_alone_makes_no_target(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(missing={"out": spec()})
        rig.put(A_POWER, 1)
        return await rig.db.call(
            lambda c: c.execute("SELECT COUNT(*) FROM export_targets").fetchone()[0]
        )

    assert run(tmp_path / "db", body) == 0


def test_one_read_looks_at_5000_rows_at_most(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec())
        for number in range(5010):
            rig.wait(A_POWER, number)
        rig.write()
        page = await rig.page(limit=10**9)
        return len(page.rows), page.end, page.more

    assert run(tmp_path / "db", body) == (5000, 5000, True)


def test_filtering_asks_the_selection_once_per_value(tmp_path):
    """The filter runs on the event loop without a pause: its cost per row has to be small."""
    asked = []

    class Counting:
        def allows(self, device_uid_, point):
            asked.append(point)
            return True

    async def body(rig):
        rig.device()
        rig.configure(out=spec(Counting()))
        for number in range(200):
            rig.wait(A_POWER, number)
            rig.wait(A_ENERGY, number)
        rig.write()
        asked.clear()
        return len((await rig.page()).rows)

    assert run(tmp_path / "db", body) == 400
    assert len(asked) <= 12, len(asked)  # a few rounds over the two values, not one per row


def test_commit_does_not_bring_back_a_removed_target(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec())
        rig.put(A_POWER, 1)
        page = await rig.page()
        rig.exports.remove("out")
        await rig.exports.commit("out", page.end)
        stored = await rig.db.call(
            lambda c: c.execute("SELECT COUNT(*) FROM export_targets").fetchone()[0]
        )
        return stored, (await rig.page()).rows

    assert run(tmp_path / "db", body) == (0, ())


def test_calls_for_an_unknown_target_do_nothing(tmp_path):
    async def body(rig):
        rig.device()
        before = rig.flushes
        rig.exports.set_selection("mqtt", chosen(A="all"))
        rig.exports.remove("mqtt")
        return rig.flushes - before, (await rig.page("mqtt")).rows

    assert run(tmp_path / "db", body) == (0, ())


def test_unreadable_rows_are_counted(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec(chosen(A=["power"])))
        rig.put(A_POWER, 1)
        rig.put(A_ENERGY, 2)
        rig.put(A_POWER, 3)
        await rig.db.call(
            lambda c: c.execute("UPDATE raw_history SET value = 'broken' WHERE seq IN (1, 2)")
        )
        page = await rig.page()
        return [int(r.point.value) for r in page.rows], page.unreadable, page.end

    assert run(tmp_path / "db", body) == ([3], (1,), 3)


def test_two_targets_keep_their_own_positions(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec(), two=spec())
        rig.put(A_POWER, 1)
        first = await rig.take("out")
        return first, await rig.values("out"), await rig.values("two")

    assert run(tmp_path / "db", body) == ([1], [], [1])


def test_the_backlog_names_the_oldest_unsent_row(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec())
        rig.put(A_POWER, 1, YEAR_2026 + 7)
        rig.put(A_POWER, 2, YEAR_2026 + 9)
        before = await rig.exports.backlog("out")
        await rig.take()
        after = await rig.exports.backlog("out")
        return before.oldest_ms, before.gap, after.oldest_ms

    assert run(tmp_path / "db", body) == (YEAR_2026 + 7, None, None)


@pytest.mark.parametrize("why", ["left out", "switched off", "chosen again"])
def test_the_backlog_does_not_count_rows_the_target_never_gets(tmp_path, why):
    async def body(rig):
        rig.device()
        rig.configure(out=spec(chosen(A="all")))
        if why == "switched off":
            rig.registry.set_overrides(A_POWER, EntityOverrides(enabled=False))
        else:
            rig.exports.set_selection("out", chosen(A=["energy"]))
        rig.put(A_POWER, 1, YEAR_2026 + 7)
        if why == "chosen again":
            rig.exports.set_selection("out", chosen(A="all"))
        nothing = await rig.exports.backlog("out")
        rig.put(A_ENERGY, 2, YEAR_2026 + 9)
        return nothing.oldest_ms, (await rig.exports.backlog("out")).oldest_ms

    assert run(tmp_path / "db", body) == (None, YEAR_2026 + 9)


def test_the_backlog_looks_at_a_bounded_number_of_rows(tmp_path, monkeypatch):
    monkeypatch.setattr(history_export, "MAX_ROWS", 3)

    async def body(rig):
        rig.device()
        rig.configure(out=spec(chosen(A=["energy"])))
        for number in range(1, 5):
            rig.put(A_POWER, number, YEAR_2026 + number)
        rig.put(A_ENERGY, 5, YEAR_2026 + 5)
        beyond = (await rig.exports.backlog("out")).oldest_ms
        await rig.take(limit=2)
        return beyond, (await rig.exports.backlog("out")).oldest_ms

    # beyond what it looks at, the age of the first row not looked at: never "up to date"
    assert run(tmp_path / "db", body) == (YEAR_2026 + 4, YEAR_2026 + 5)


# --- a start number that cannot be stored ----------------------------------------------

FAIL_STARTS = (
    "CREATE TRIGGER disk_full BEFORE INSERT ON export_entities WHEN NEW.excluded = 0"
    " BEGIN SELECT RAISE(ABORT, 'disk full'); END"
)


async def disk_fails(rig, failing=True):
    statement = FAIL_STARTS if failing else "DROP TRIGGER disk_full"
    await rig.db.call(lambda conn: conn.execute(statement))


async def left_out_with_old_rows(rig):
    """A target with a backlog: 1 may go out, 2 was recorded while its value was left out."""
    rig.device()
    rig.configure(out=spec(chosen(A="all")))
    rig.put(A_ENERGY, 1)
    rig.exports.set_selection("out", chosen(A=["energy"]))
    rig.put(A_POWER, 2)


def test_a_start_that_is_not_stored_lets_nothing_older_out(tmp_path):
    async def body(rig):
        await left_out_with_old_rows(rig)
        await disk_fails(rig)
        rig.exports.set_selection("out", chosen(A="all"))
        rig.put(A_POWER, 3)
        broken = await rig.values()  # neither the old row nor one without a stored start
        tries = rig.db.failed_writes
        again = await rig.values()
        rig.exports.reconcile()
        soon = rig.db.failed_writes - tries
        rig.seconds += RETRY_SECONDS
        await rig.values()
        await rig.values()
        a_minute_later = rig.db.failed_writes - tries
        await disk_fails(rig, False)
        rig.seconds += RETRY_SECONDS
        while_repairing = await rig.values()  # this read stores the start: from here on
        rig.put(A_POWER, 4)
        return broken, again, (soon, a_minute_later), while_repairing, await rig.values()

    broken, again, tries, while_repairing, healed = run(tmp_path / "db", body)

    assert (broken, again) == ([1], [1])
    assert tries == (0, 1)  # one try a minute: no loop, and not a line in the log per read
    assert (while_repairing, healed) == ([1], [1, 4])


def test_a_change_taken_over_outside_the_event_loop_is_stored_too(tmp_path):
    """The platform checks the targets directly when no loop runs."""

    async def body(rig):
        await left_out_with_old_rows(rig)
        await asyncio.to_thread(rig.exports.set_selection, "out", chosen(A="all"))
        rig.put(A_POWER, 3)
        return await rig.values()

    assert run(tmp_path / "db", body) == [1, 3]


def test_a_start_that_is_not_stored_survives_a_restart(tmp_path):
    async def body(rig):
        await left_out_with_old_rows(rig)
        await disk_fails(rig)
        rig.exports.set_selection("out", chosen(A="all"))
        await rig.values()
        await disk_fails(rig, False)
        await rig.restart()
        rig.configure(out=spec(chosen(A="all")))
        rig.put(A_POWER, 5)
        return await rig.values()

    assert run(tmp_path / "db", body) == [1, 5]


def test_a_value_left_out_again_after_a_failed_start_stays_out(tmp_path):
    async def body(rig):
        await left_out_with_old_rows(rig)
        await disk_fails(rig)
        rig.exports.set_selection("out", chosen(A="all"))
        await rig.values()
        rig.exports.set_selection("out", chosen(A=["energy"]))
        await disk_fails(rig, False)
        rig.put(A_POWER, 3)
        left_out = await rig.values()
        rig.exports.set_selection("out", chosen(A="all"))
        rig.put(A_POWER, 4)
        return left_out, await rig.values()

    assert run(tmp_path / "db", body) == ([1], [1, 4])


FAIL_LEAVING_OUT = (
    "CREATE TRIGGER disk_full BEFORE INSERT ON export_entities WHEN NEW.excluded = 1"
    " BEGIN SELECT RAISE(ABORT, 'disk full'); END"
)
FAIL_TARGETS = (
    "CREATE TRIGGER disk_full BEFORE INSERT ON export_targets"
    " BEGIN SELECT RAISE(ABORT, 'disk full'); END"
)


async def execute(rig, statement):
    await rig.db.call(lambda conn: conn.execute(statement))


def test_leaving_out_that_is_not_stored_is_stored_later(tmp_path):
    """Otherwise a restart with the value allowed would send what was recorded while it
    was left out."""

    async def body(rig):
        rig.device()
        rig.configure(out=spec(chosen(A="all")))
        rig.put(A_ENERGY, 1)  # a backlog: the target is behind
        await execute(rig, FAIL_LEAVING_OUT)
        rig.exports.set_selection("out", chosen(A=["energy"]))
        rig.put(A_POWER, 2)
        broken = await rig.values()
        await execute(rig, "DROP TRIGGER disk_full")
        rig.seconds += RETRY_SECONDS
        await rig.values()  # the next try
        await rig.restart()
        rig.configure(out=spec(chosen(A="all")))  # allowed again, say by the YAML file
        rig.put(A_POWER, 3)
        return broken, await rig.values()

    assert run(tmp_path / "db", body) == ([1], [1, 3])


def test_leaving_out_that_keeps_failing_is_tried_once_a_minute(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec(chosen(A="all")))
        await execute(rig, FAIL_LEAVING_OUT)
        rig.exports.set_selection("out", chosen(A=["energy"]))
        await rig.values()
        first = rig.db.failed_writes
        for _ in range(5):
            await rig.values()
        soon = rig.db.failed_writes - first
        rig.seconds += RETRY_SECONDS
        await rig.values()
        await rig.values()
        return first, soon, rig.db.failed_writes - first

    assert run(tmp_path / "db", body) == (1, 0, 1)


def test_a_value_chosen_again_before_the_next_try_is_not_left_out_by_it(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec(chosen(A="all")))
        await execute(rig, FAIL_LEAVING_OUT)
        rig.exports.set_selection("out", chosen(A=["energy"]))
        await rig.values()
        await execute(rig, "DROP TRIGGER disk_full")
        rig.exports.set_selection("out", chosen(A="all"))
        rig.seconds += RETRY_SECONDS
        rig.put(A_POWER, 3)
        first = await rig.values()
        await rig.restart()
        rig.configure(out=spec(chosen(A="all")))
        return first, await rig.values()

    assert run(tmp_path / "db", body) == ([3], [3])


def test_a_target_bound_anew_reads_nothing_until_that_is_stored(tmp_path):
    """The stored position still is the one of the plugin before: reading from it would
    send rows older than the new target."""

    async def body(rig):
        rig.device()
        rig.configure(out=spec())
        rig.put(A_POWER, 1)  # waits for the plugin before
        await execute(rig, FAIL_TARGETS)
        rig.configure(out=spec(binding="other"))
        rig.put(A_POWER, 2)
        broken = await rig.values()
        waiting = await rig.exports.backlog("out")
        await execute(rig, "DROP TRIGGER disk_full")
        soon = await rig.values()  # the next try waits for its minute
        rig.seconds += RETRY_SECONDS
        stored = await rig.values()  # from here on
        rig.put(A_POWER, 3)
        return broken, waiting, soon, stored, await rig.values()

    broken, waiting, soon, stored, healed = run(tmp_path / "db", body)

    assert (broken, soon, stored, healed) == ([], [], [], [3])
    assert waiting == HistoryBacklog(None, None)


def test_a_new_target_whose_position_is_not_stored_starts_once_it_is(tmp_path):
    async def body(rig):
        rig.device()
        await execute(rig, FAIL_TARGETS)
        rig.configure(out=spec())
        rig.put(A_POWER, 1)
        broken = await rig.values()
        await execute(rig, "DROP TRIGGER disk_full")
        rig.seconds += RETRY_SECONDS
        stored = await rig.values()
        rig.put(A_POWER, 2)
        sent = await rig.values()
        await rig.restart()
        rig.configure(out=spec())
        return broken, stored, sent, await rig.values()

    assert run(tmp_path / "db", body) == ([], [], [2], [2])


POWER = {"entities": ["*power*"]}
OF_SIM = {"integrations": ["sim_1"]}  # needs to know which instance registered the device


def test_a_value_taken_off_the_exclude_list_gets_nothing_from_that_time(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec(exclude=POWER))
        rig.put(A_ENERGY, 1)  # a backlog: the target is behind
        rig.put(A_POWER, 2)
        listed = await rig.values()
        waiting = await rig.exports.backlog("out")
        await rig.restart()  # the YAML file was changed: nothing is excluded any more
        rig.configure(out=spec())
        rig.put(A_POWER, 3)
        return listed, waiting.oldest_ms is not None, await rig.values()

    assert run(tmp_path / "db", body) == ([1], True, [1, 3])


def test_what_the_lists_leave_out_is_no_backlog(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec(exclude=POWER))
        rig.put(A_POWER, 1)
        return await rig.exports.backlog("out")

    assert run(tmp_path / "db", body) == HistoryBacklog(None, None)


def test_a_rule_that_waits_for_the_owner_keeps_the_backlog_over_a_restart(tmp_path):
    """Right after a start no instance has registered its devices yet. That must not count
    as left out: coming back from it would drop what waits."""

    async def body(rig):
        rig.device()
        rig.owners[A] = "sim_1"
        rig.configure(out=spec(include=OF_SIM))
        rig.put(A_POWER, 1)
        await rig.restart()
        rig.owners.clear()
        rig.configure(out=spec(include=OF_SIM))
        await rig.values()  # the plugin itself holds these back until the owner is known
        rig.owners[A] = "sim_1"
        return await rig.values()

    assert run(tmp_path / "db", body) == [1]


def test_a_value_the_lists_left_out_stays_out_while_the_owner_is_unknown(tmp_path):
    async def body(rig):
        rig.device()
        rig.owners[A] = "sim_1"
        rig.configure(out=spec(exclude=OF_SIM))
        rig.put(A_POWER, 1)
        await rig.values()
        await rig.restart()
        rig.owners.clear()
        rig.configure(out=spec(exclude={"integrations": ["other"]}))
        unknown = await rig.values()
        rig.owners[A] = "sim_1"
        known = await rig.values()  # allowed from now on
        rig.put(A_POWER, 2)
        return unknown, known, await rig.values()

    assert run(tmp_path / "db", body) == ([], [], [2])


def test_a_failed_start_keeps_the_lists_for_the_next_try(tmp_path):
    async def body(rig):
        rig.device()
        await execute(rig, FAIL_TARGETS)
        rig.configure(out=spec(exclude=POWER))
        await rig.values()
        await execute(rig, "DROP TRIGGER disk_full")
        rig.seconds += RETRY_SECONDS
        await rig.values()
        rig.put(A_POWER, 1)
        rig.put(A_ENERGY, 2)
        return await rig.values()

    assert run(tmp_path / "db", body) == [2]


def test_a_closed_database_does_not_break_a_late_change(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec())
        await rig.db.close()
        rig.exports.set_selection("out", chosen(A="none"))  # a change while stopping
        rig.exports.reconcile()

    run(tmp_path / "db", body)


# --- cleanup before a target has its rows ----------------------------------------------

LATE = 2**62


async def gap(rig, target="out"):
    return (await rig.exports.backlog(target)).gap


def test_deleting_unsent_rows_is_noted_as_a_gap(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec())
        for number, ms in enumerate((100, 200, 300)):
            rig.put(A_POWER, number, ms)
        await rig.store.delete_older(A_POWER, 250, 100)
        return await gap(rig)

    assert run(tmp_path / "db", body) == HistoryGap(100, 200)


def test_deleting_sent_rows_is_no_gap(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec())
        rig.put(A_POWER, 1, 100)
        await rig.take()
        deleted = await rig.store.delete_older(A_POWER, LATE, 100)
        return deleted, await gap(rig)

    assert run(tmp_path / "db", body) == (1, None)


@pytest.mark.parametrize("why", ["deselected", "removed", "before the start number"])
def test_deleting_rows_of_a_refused_value_is_no_gap(tmp_path, why):
    async def body(rig):
        rig.device()
        rig.configure(out=spec(chosen(A=["energy"]) if why != "removed" else None))
        rig.put(A_POWER, 1, 100)
        if why == "removed":
            rig.exports.entities_removed(rig.registry.orphan_device(A))
        if why == "before the start number":
            rig.exports.set_selection("out", chosen(A="all"))
        deleted = await rig.store.delete_older(A_POWER, LATE, 100)
        return deleted, await gap(rig)

    assert run(tmp_path / "db", body) == (1, None)


def test_portions_of_one_cleanup_make_one_gap(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec())
        for number in range(7):
            rig.put(A_POWER, number, 100 + number)
        clean = cleaner(FakeClock(NOW), rig.store, keep=lambda uid: 0, portion_rows=2)
        await clean.clean_once()
        return clean.counters()["deleted_expired"], await gap(rig)

    assert run(tmp_path / "db", body) == (7, HistoryGap(100, 106))


def test_a_later_gap_replaces_one_already_passed(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec())
        rig.put(A_POWER, 1, 100)
        await rig.store.delete_older(A_POWER, LATE, 100)
        rig.put(A_POWER, 2, 500)
        await rig.take()  # the position passes the first gap
        kept = await gap(rig)
        rig.put(A_POWER, 3, 900)
        await rig.store.delete_older(A_POWER, LATE, 100)
        return kept, await gap(rig)

    assert run(tmp_path / "db", body) == (HistoryGap(100, 100), HistoryGap(900, 900))


def test_each_target_gets_its_own_gap(tmp_path):
    async def body(rig):
        rig.device()
        rig.configure(out=spec(), two=spec())
        rig.put(A_POWER, 1, 100)
        await rig.take("two")
        await rig.store.delete_older(A_POWER, LATE, 100)
        return await gap(rig, "out"), await gap(rig, "two")

    assert run(tmp_path / "db", body) == (HistoryGap(100, 100), None)


def test_numberless_rows_are_no_gap(tmp_path):
    async def body(rig):
        rig.device()
        rig.put(A_POWER, 1, 100)
        await rig.db.call(lambda c: c.execute("UPDATE raw_history SET seq = NULL"))
        rig.configure(out=spec())
        deleted = await rig.store.delete_older(A_POWER, LATE, 100)
        return deleted, await gap(rig)

    assert run(tmp_path / "db", body) == (1, None)
