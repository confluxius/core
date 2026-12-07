"""The history feed of an export plugin, as the plugin context gives it out."""

import asyncio
from decimal import Decimal

import pytest
from test_plugin_context import discovery, make_context

from confluxius.core.history import ExportPage, ExportRow, RawPoint
from confluxius.core.registry import device_uid, entity_uid
from confluxius.plugin_api import PluginError, PluginKind, Quality
from confluxius.plugin_api.export import Selection
from confluxius.plugin_api.history import HistoryBacklog, HistoryGap

MINE = entity_uid("example_device", "SN1", "power")
MY_ENERGY = entity_uid("example_device", "SN1", "energy")
FOREIGN = entity_uid("example_device", "OTHER", "power")


def row(seq, uid, value=1):
    return ExportRow(seq, uid, RawPoint(1000 * seq, Decimal(value), Quality.VALID))


def page(*rows, end=None, more=False, unreadable=()):
    return ExportPage(tuple(rows), rows[-1].seq if end is None else end, more, tuple(unreadable))


class FakeAccess:
    def __init__(self, current=None):
        self.current = current or ExportPage((), 0, False, ())
        self.reads, self.committed = [], []

    async def read(self, target, limit, sleep):
        self.reads.append((target, limit))
        return self.current

    async def commit(self, target, end):
        self.committed.append((target, end))

    async def backlog(self, target):
        return HistoryBacklog(123, HistoryGap(1, 2))


def export_context(access, kind=PluginKind.EXPORT, **extra):
    ctx, registry, *_, clock = make_context(
        kind, reads_history=True, history_exports=access, **extra
    )
    ctx.register_device(discovery())  # this instance owns SN1
    return ctx, registry, clock


def add_foreign_device(registry):
    """A device nobody owns yet: its instance has not registered."""
    registry.add_device("example_device", "OTHER", name="Other")
    registry.sync_entities(
        device_uid("example_device", "OTHER"), discovery("OTHER", ("power",)).entities
    )


@pytest.mark.parametrize(
    ("kind", "declared"), [(PluginKind.DEVICE, True), (PluginKind.EXPORT, False)]
)
def test_only_a_declared_export_plugin_gets_a_feed(kind, declared):
    ctx, *_ = make_context(kind, reads_history=declared, history_exports=FakeAccess())

    with pytest.raises(PluginError) as caught:
        ctx.history_feed()

    assert (caught.value.code, caught.value.params) == ("not_allowed", {"reason": "history_feed"})


def test_without_history_there_is_no_feed():
    ctx, _registry, _clock = export_context(None)

    assert ctx.history_feed() is None


def test_rows_carry_the_description_of_their_value():
    access = FakeAccess(page(row(1, MINE, 7), row(2, MY_ENERGY, 8), more=True))
    ctx, registry, _clock = export_context(access)

    batch = asyncio.run(ctx.history_feed().read(50))

    first, second = batch.rows
    assert (first.ts_ms, first.value, first.quality) == (1000, Decimal(7), Quality.VALID)
    assert first.entity.entity_id == registry.entity(MINE).entity_id
    assert (first.entity.unit, first.entity.measurement_class) == ("W", "power")
    assert (second.entity.unit, second.entity.integration) == ("kWh", "dev1")
    assert (batch.end, batch.more, batch.unreadable, batch.unassigned) == (2, True, 0, 0)
    assert access.reads == [("dev1", 50)]


def test_one_value_is_described_once_per_batch():
    access = FakeAccess(page(row(1, MINE), row(2, MINE)))
    ctx, _registry, _clock = export_context(access)

    batch = asyncio.run(ctx.history_feed().read())

    assert batch.rows[0].entity is batch.rows[1].entity
    assert access.reads == [("dev1", 5000)]


def test_commit_hands_the_end_of_the_batch_to_the_platform():
    access = FakeAccess(page(row(1, MINE), end=9))
    ctx, _registry, _clock = export_context(access)

    async def scenario():
        feed = ctx.history_feed()
        await feed.commit(await feed.read())
        return await feed.backlog()

    backlog = asyncio.run(scenario())

    assert access.committed == [("dev1", 9)]
    assert backlog == HistoryBacklog(123, HistoryGap(1, 2))


def test_include_and_exclude_drop_rows():
    access = FakeAccess(page(row(1, MINE), row(2, MY_ENERGY)))
    ctx, registry, _clock = export_context(access)
    selection = Selection.from_settings({}, {"entities": [registry.entity(MINE).entity_id]})

    batch = asyncio.run(ctx.history_feed(selection).read())

    assert [r.entity.entity_uid for r in batch.rows] == [MY_ENERGY]
    assert (batch.end, batch.unassigned) == (2, 0)


def test_without_an_owner_rule_a_row_of_an_unknown_owner_goes_out():
    access = FakeAccess(page(row(1, FOREIGN)))
    ctx, registry, _clock = export_context(access)
    add_foreign_device(registry)

    batch = asyncio.run(ctx.history_feed().read())

    assert [r.entity.integration for r in batch.rows] == [""]


def test_a_batch_ends_before_a_row_whose_owner_is_unknown():
    access = FakeAccess(
        page(row(2, MINE), row(5, FOREIGN), row(6, MINE), end=7, more=True, unreadable=(3, 7))
    )
    ctx, registry, clock = export_context(access)
    add_foreign_device(registry)
    selection = Selection.from_settings({}, {"integrations": ["someone"]})

    async def scenario():
        feed = ctx.history_feed(selection)
        early = await feed.read()
        await clock.advance(299)
        still = await feed.read()
        await clock.advance(1)
        return early, still, await feed.read()

    early, still, late = asyncio.run(scenario())

    for held in (early, still):
        assert [r.ts_ms for r in held.rows] == [2000]
        assert (held.end, held.more, held.unreadable, held.unassigned) == (4, False, 1, 0)
    assert [r.ts_ms for r in late.rows] == [2000, 6000]
    assert (late.end, late.more, late.unreadable, late.unassigned) == (7, True, 2, 1)


def test_include_and_exclude_are_asked_once_per_value():
    asked = []

    class Counting(Selection):
        def owner_needed(self, view):
            asked.append("owner")
            return False

        def selects(self, view):
            asked.append("selects")
            return view.entity_uid == MINE

    access = FakeAccess(page(*(row(n, MINE if n % 2 else MY_ENERGY) for n in range(1, 201))))
    ctx, _registry, _clock = export_context(access)

    batch = asyncio.run(ctx.history_feed(Counting()).read())

    assert len(batch.rows) == 100
    assert len(asked) == 4, len(asked)


def test_the_feed_of_a_closed_context_is_refused():
    ctx, _registry, _clock = export_context(FakeAccess())
    ctx.close()

    with pytest.raises(PluginError) as caught:
        ctx.history_feed()

    assert caught.value.code == "closed"
