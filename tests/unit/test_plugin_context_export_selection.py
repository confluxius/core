"""The platform filters what an export plugin sees by the selection of its target."""

import asyncio
from dataclasses import replace
from decimal import Decimal
from typing import ClassVar

import pytest
from test_plugin_context import discovery, make_context
from test_plugin_host import candidate, instance, make_host

from confluxius.core.export_selection import ExportSelection
from confluxius.core.registry import device_uid, entity_uid
from confluxius.plugin_api import ExportIntegration, PluginError, PluginKind

A = device_uid("example_device", "A")
B = device_uid("example_device", "B")


def chosen(new_devices=False, **devices):
    return ExportSelection.from_entry({"new_devices": new_devices, "devices": devices})


ONLY_A_POWER = chosen(**{A: ["power"]})


def export_context(selection=None, kind=PluginKind.EXPORT):
    ctx, registry, *_ = make_context(kind, export_selection=selection)
    return ctx, registry


def measure(ctx, *keys):
    for key in keys:
        ctx.register_device(discovery(device_key=key))
        ctx.publish(key, "power", Decimal(5))
        ctx.publish(key, "energy", Decimal(7))


async def values(feed):
    """Everything the feed has to give right now. A reader that timed out is not reused."""
    got = []
    iterator = aiter(feed)
    while True:
        try:
            got.append(await asyncio.wait_for(anext(iterator), 0.05))
        except TimeoutError:
            return got


async def received(feed):
    return [view.entity_uid for view in await values(feed)]


def seen(ctx):
    return (
        [view.entity_uid for view in ctx.snapshot_states()],
        [info.entity_uid for info in ctx.describe_entities()],
    )


def test_snapshot_feed_and_descriptions_show_the_same_selection():
    ctx, _ = export_context(ONLY_A_POWER)

    async def scenario():
        feed = ctx.subscribe_states()
        measure(ctx, "A", "B")
        only = [entity_uid("example_device", "A", "power")]
        assert seen(ctx) == (only, only)
        assert await received(feed) == only

    asyncio.run(scenario())


def test_without_a_selection_everything_passes():
    ctx, _ = export_context()

    async def scenario():
        feed = ctx.subscribe_states()
        measure(ctx, "A", "B")
        snapshot, described = seen(ctx)
        assert len(snapshot) == len(described) == len(await received(feed)) == 4

    asyncio.run(scenario())


def test_a_device_that_registers_later_follows_the_switch():
    for new_devices, expected in ((False, 0), (True, 2)):
        ctx, _ = export_context(chosen(new_devices, **{A: "all"}))

        async def scenario(ctx=ctx, expected=expected):
            feed = ctx.subscribe_states()
            measure(ctx, "A")
            await received(feed)
            measure(ctx, "C")
            late = [uid for uid in await received(feed) if ":C:" in uid]
            assert len(late) == expected
            snapshot, described = seen(ctx)
            assert len(snapshot) == len(described) == 2 + expected

        asyncio.run(scenario())


def test_a_learning_device_plugin_is_not_filtered():
    ctx, _registry, *_ = make_context(
        PluginKind.DEVICE, export_selection=chosen(), learns_devices=True
    )

    async def scenario():
        feed = ctx.subscribe_states()
        measure(ctx, "A")
        assert len(await received(feed)) == 2

    asyncio.run(scenario())


class Sink(ExportIntegration):
    contexts: ClassVar[list] = []

    async def setup(self, context):
        Sink.contexts.append(context)

    async def run(self):
        await asyncio.Event().wait()


def test_the_instance_gets_the_selection_of_its_entry(monkeypatch):
    monkeypatch.setattr(Sink, "contexts", [])
    config = replace(instance("s1", "sink"), export_selection=ONLY_A_POWER)
    host, clock, *_ = make_host([candidate(Sink)], [config])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        [context] = Sink.contexts
        assert context.export_selection == ONLY_A_POWER
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())


def uid_of(key, point="power"):
    return entity_uid("example_device", key, point)


def test_a_newly_chosen_value_arrives_at_once():
    ctx, _ = export_context(ONLY_A_POWER)

    async def scenario():
        feed = ctx.subscribe_states()
        measure(ctx, "A")
        await received(feed)
        ctx.set_export_selection(chosen(**{A: "all"}))
        assert await received(feed) == [uid_of("A", "energy")]  # without a new publish

    asyncio.run(scenario())


def test_a_newly_chosen_value_wakes_a_reader_that_is_already_waiting():
    ctx, _ = export_context(chosen())

    async def scenario():
        feed = ctx.subscribe_states()
        measure(ctx, "A")
        waiting = asyncio.create_task(anext(aiter(feed)))
        await asyncio.sleep(0.01)
        assert not waiting.done()
        ctx.set_export_selection(ONLY_A_POWER)
        view = await asyncio.wait_for(waiting, 1)
        assert view.entity_uid == uid_of("A")

    asyncio.run(scenario())


def test_a_value_injected_never_overtakes_a_newer_one():
    ctx, _ = export_context(chosen())

    async def scenario():
        feed = ctx.subscribe_states()
        measure(ctx, "A")
        assert await received(feed) == []  # the events of the first values are consumed
        ctx.set_export_selection(ONLY_A_POWER)  # injects the value 5 ...
        ctx.publish("A", "power", Decimal(6))  # ... which this event must not be followed by
        got = [view.value for view in await values(feed)]
        assert got and got[-1] == Decimal(6)
        assert Decimal(5) not in got

    asyncio.run(scenario())


def test_a_value_deselected_before_its_delivery_stays_in():
    ctx, _ = export_context(chosen())

    async def scenario():
        feed = ctx.subscribe_states()
        measure(ctx, "A")
        ctx.set_export_selection(ONLY_A_POWER)
        ctx.set_export_selection(chosen())
        assert await received(feed) == []

    asyncio.run(scenario())


def test_closing_ends_a_waiting_feed():
    ctx, _ = export_context(chosen())

    async def scenario():
        feed = ctx.subscribe_states()

        async def read():
            return [view async for view in feed]

        task = asyncio.create_task(read())
        await asyncio.sleep(0.01)
        ctx.close()
        assert await asyncio.wait_for(task, 1) == []

    asyncio.run(scenario())


def test_a_change_of_the_selection_wakes_the_registry_wait():
    ctx, _ = export_context(ONLY_A_POWER)

    async def scenario():
        measure(ctx, "A")
        before = await ctx.wait_registry_change(0)
        waiting = asyncio.create_task(ctx.wait_registry_change(before))
        await asyncio.sleep(0.01)
        ctx.set_export_selection(chosen(**{A: ["power"]}))  # the same values
        await asyncio.sleep(0.01)
        assert not waiting.done()
        ctx.set_export_selection(chosen(**{A: "all"}))
        assert await asyncio.wait_for(waiting, 1) > before

    asyncio.run(scenario())


def test_a_registry_change_after_a_selection_change_still_wakes():
    ctx, _ = export_context(chosen(True))

    async def scenario():
        measure(ctx, "A")
        before = await ctx.wait_registry_change(0)
        ctx.set_export_selection(chosen(**{A: "all"}))
        ctx.set_export_selection(chosen(**{A: ["power"]}))
        number = await asyncio.wait_for(ctx.wait_registry_change(before), 1)
        measure(ctx, "C")
        later = await asyncio.wait_for(ctx.wait_registry_change(number), 1)
        assert later > number
        waiting = asyncio.create_task(ctx.wait_registry_change(later))
        await asyncio.sleep(0.01)
        assert not waiting.done()
        measure(ctx, "D")
        assert await asyncio.wait_for(waiting, 1) > later

    asyncio.run(scenario())


def test_is_exported_follows_the_current_selection():
    ctx, _ = export_context(ONLY_A_POWER)
    measure(ctx, "A")
    assert ctx.is_exported(uid_of("A")) and not ctx.is_exported(uid_of("A", "energy"))
    ctx.set_export_selection(None)
    assert ctx.is_exported(uid_of("A", "energy"))
    ctx.set_export_selection(chosen())
    assert not ctx.is_exported(uid_of("A"))
    assert ctx.is_exported("unknown:device:point")  # not deselected, only unknown


def test_is_exported_only_for_export_plugins():
    ctx, _ = export_context(kind=PluginKind.DEVICE)
    with pytest.raises(PluginError) as raised:
        ctx.is_exported("a:b:c")
    assert raised.value.code == "not_allowed"


class Fragile(ExportIntegration):
    contexts: ClassVar[list] = []
    crash: ClassVar[list] = []

    async def setup(self, context):
        Fragile.contexts.append(context)
        Fragile.crash.append(asyncio.Event())

    async def run(self):
        await Fragile.crash[-1].wait()
        raise RuntimeError("crash")


def test_a_restarted_instance_keeps_the_changed_selection():
    Fragile.contexts.clear()
    Fragile.crash.clear()
    config = replace(instance("s1", "fragile"), export_selection=chosen())
    host, clock, *_ = make_host([candidate(Fragile)], [config])

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(0)
        host.set_export_selection("s1", ONLY_A_POWER)
        host.set_export_selection("nobody", None)  # ignored
        assert Fragile.contexts[0].export_selection == ONLY_A_POWER
        Fragile.crash[0].set()
        for _ in range(20):
            await clock.advance(5)
            if len(Fragile.contexts) > 1:
                break
        assert Fragile.contexts[-1] is not Fragile.contexts[0]
        assert Fragile.contexts[-1].export_selection == ONLY_A_POWER
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())
