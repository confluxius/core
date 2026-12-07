import asyncio
from dataclasses import replace
from decimal import Decimal

import pytest

from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.registry import EntityOverrides, Registry, device_uid, entity_uid
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.plugin_api import Discovery, Flag, PluginError, PluginKind, Quality, ReadGroup
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType
from confluxius.plugins.context import HostContext


def discovery(
    device_key="SN1", points=("energy", "power"), read_groups=(), role_rank=None, unit="W"
):
    entities = []
    for point in points:
        if point == "power":
            extra = {}
            if role_rank is not None:
                extra = {
                    "role": "grid_power",
                    "sign_convention": "positive_import",
                    "source_rank": role_rank,
                }
            entities.append(
                EntityDescription(
                    point="power",
                    name="Power",
                    entity_type=EntityType.SENSOR,
                    measurement_class="power",
                    unit=unit,
                    **extra,
                )
            )
        else:
            entities.append(
                EntityDescription(
                    point="energy",
                    name="Energy",
                    entity_type=EntityType.SENSOR,
                    measurement_class="energy",
                    unit="kWh",
                    value_behavior="total_increasing",
                )
            )
    return Discovery(
        device_key=device_key, name="Device", entities=tuple(entities), read_groups=read_groups
    )


def make_context(kind=PluginKind.DEVICE, connection=None, roles=None, location=None, **extra):
    clock = FakeClock()
    bus = EventBus()
    registry = Registry(default_catalog())
    selector = SourceSelector(clock, bus, hold_seconds=60)
    states = StateManager(clock, bus, observer=selector.observe)
    ctx = HostContext(
        plugin_id="example_device",
        instance_id="dev1",
        settings={},
        profiles=(),
        kind=kind,
        clock=clock,
        bus=bus,
        registry=registry,
        states=states,
        sources=selector,
        connection=connection,
        roles=roles,
        location=location,
        **extra,
    )
    return ctx, registry, states, selector, clock


def test_register_device_creates_entities_and_intervals():
    ctx, registry, states, _sources, clock = make_context()
    uid = ctx.register_device(
        discovery(read_groups=(ReadGroup(name="fast", points=("power",), interval_seconds=10),))
    )
    assert uid == device_uid("example_device", "SN1")
    assert [e.description.point for e in registry.entities(uid)] == ["energy", "power"]

    async def scenario():
        ctx.publish("SN1", "power", Decimal(5))
        await clock.advance(31)
        assert states.get(entity_uid("example_device", "SN1", "power")).quality is Quality.STALE

    asyncio.run(scenario())


def test_new_role_entities_join_source_selection_at_once():
    ctx, _registry, _states, sources, clock = make_context()
    a = entity_uid("example_device", "A", "power")
    b = entity_uid("example_device", "B", "power")
    ctx.register_device(discovery(device_key="A", role_rank=2))
    ctx.publish("A", "power", Decimal(1))
    ctx.register_device(discovery(device_key="B", role_rank=1))
    ctx.publish("B", "power", Decimal(2))
    assert sources.active("grid_power") == a

    async def scenario():
        await clock.advance(30)
        sources.reevaluate()
        assert sources.active("grid_power") == a  # hold time not over yet
        await clock.advance(31)
        sources.reevaluate()
        assert sources.active("grid_power") == b

    asyncio.run(scenario())


def test_publish_rejects_foreign_unknown_and_disabled_points():
    ctx, registry, *_ = make_context()
    ctx.register_device(discovery())
    assert ctx.publish("OTHER", "power", Decimal(1)) is False
    assert ctx.publish("SN1", "nope", Decimal(1)) is False
    uid = entity_uid("example_device", "SN1", "power")
    registry.set_overrides(uid, EntityOverrides(enabled=False))
    assert ctx.publish("SN1", "power", Decimal(1)) is False
    assert ctx.rejected_publishes == 3
    with pytest.raises(TypeError):
        ctx.publish("SN1", "energy", 1.5)


def test_rediscovery_orphans_missing_entities():
    ctx, registry, *_ = make_context()
    ctx.register_device(discovery())
    ctx.register_device(discovery(points=("power",)))
    assert registry.entity(entity_uid("example_device", "SN1", "energy")).orphaned


def test_invalid_discovery_raises_plugin_error():
    ctx, *_ = make_context()
    with pytest.raises(PluginError) as caught:
        ctx.register_device(discovery(unit="parsec"))
    assert caught.value.code == "discovery_invalid"


def test_state_feed_for_learning_device_plugins():
    ctx, *_ = make_context(PluginKind.DEVICE)
    with pytest.raises(PluginError) as caught:
        ctx.subscribe_states()
    assert caught.value.code == "not_allowed"
    ctx._learns_devices = True
    ctx.subscribe_states()
    ctx.close()


def test_learning_plugin_feed_holds_only_own_devices():
    ctx, registry, states, *_ = make_context(PluginKind.DEVICE)
    ctx._learns_devices = True
    ctx.register_device(discovery())
    other = HostContext(
        plugin_id="other_plugin",
        instance_id="o1",
        settings={},
        profiles=(),
        kind=PluginKind.DEVICE,
        clock=ctx._clock,
        bus=ctx._bus,
        registry=registry,
        states=states,
        sources=ctx._sources,
    )
    other.register_device(discovery(device_key="OT1"))
    feed = ctx.subscribe_states()

    async def scenario():
        other.publish("OT1", "power", Decimal(1))
        ctx.publish("SN1", "power", Decimal(2))
        view = await asyncio.wait_for(anext(aiter(feed)), 1)
        assert view.value == Decimal(2)
        ctx.close()

    asyncio.run(scenario())


def test_state_feed_for_export_plugins_only():
    service, *_ = make_context(PluginKind.SERVICE)
    with pytest.raises(PluginError) as caught:
        service.subscribe_states()
    assert caught.value.code == "not_allowed"

    ctx, registry, *_ = make_context(PluginKind.EXPORT)
    ctx.register_device(discovery())
    feed = ctx.subscribe_states()
    expected_id = registry.entity(entity_uid("example_device", "SN1", "power")).entity_id

    async def scenario():
        ctx.publish("SN1", "power", Decimal(7))
        view = await anext(aiter(feed))
        assert view.entity_id == expected_id
        assert view.value == Decimal(7)
        assert feed.dropped == 0
        ctx.close()
        assert [v async for v in feed] == []

    asyncio.run(scenario())


def test_closed_context_refuses_publish_and_registration():
    ctx, _registry, states, *_ = make_context()
    ctx.register_device(discovery())
    ctx.close()
    assert ctx.publish("SN1", "power", Decimal(1)) is False
    assert ctx.rejected_publishes == 1
    assert states.get(entity_uid("example_device", "SN1", "power")) is None
    with pytest.raises(PluginError) as raised:
        ctx.register_device(discovery(device_key="SN2"))
    assert raised.value.code == "closed"


def test_orphaned_entities_lose_their_interval():
    ctx, _registry, states, *_ = make_context()
    group = ReadGroup(name="fast", points=("energy", "power"), interval_seconds=5)
    ctx.register_device(discovery(read_groups=(group,)))
    energy = entity_uid("example_device", "SN1", "energy")
    power = entity_uid("example_device", "SN1", "power")
    assert states._intervals[energy] == 5
    ctx.register_device(discovery(points=("power",), read_groups=(group,)))
    assert energy not in states._intervals
    assert states._intervals[power] == 5


def test_float_is_rejected_even_for_unknown_point():
    ctx, *_ = make_context()
    ctx.register_device(discovery())
    with pytest.raises(TypeError):
        ctx.publish("SN1", "unknown", 1.5)
    with pytest.raises(TypeError):
        ctx.publish("OTHER", "power", 1.5)
    assert ctx.rejected_publishes == 0


def test_push_interval_applies_to_points_without_group():
    ctx, _registry, states, *_ = make_context()
    base = discovery(read_groups=(ReadGroup(name="fast", points=("power",), interval_seconds=5),))
    ctx.register_device(replace(base, push_interval_seconds=30))
    assert states._intervals[entity_uid("example_device", "SN1", "power")] == 5
    assert states._intervals[entity_uid("example_device", "SN1", "energy")] == 30


def test_overflowing_state_feed_counts_dropped():
    ctx, *_ = make_context(PluginKind.EXPORT)
    ctx.register_device(discovery())
    feed = ctx.subscribe_states(maxsize=2)

    async def scenario():
        for value in range(5):
            ctx.publish("SN1", "power", Decimal(value))
        assert feed.dropped == 3

    asyncio.run(scenario())


def test_connection_without_configuration_is_a_plugin_error():
    context, *_ = make_context()
    with pytest.raises(PluginError) as raised:
        context.connection()
    assert raised.value.code == "no_connection"


def test_connection_is_handed_out_until_closed():
    marker = object()
    context, *_ = make_context(connection=marker)
    assert context.connection() is marker
    context.close()
    with pytest.raises(PluginError) as raised:
        context.connection()
    assert raised.value.code == "closed"


def test_publish_passes_flags_to_the_state():
    ctx, _, states, *_ = make_context()
    ctx.register_device(discovery())
    assert ctx.publish("SN1", "power", Decimal(1), flags=frozenset({Flag.TIME_UNCERTAIN}))
    state = states.get(entity_uid("example_device", "SN1", "power"))
    assert (state.quality, state.flags) == (Quality.VALID, {Flag.TIME_UNCERTAIN})


def test_state_view_carries_unit_integration_and_device():
    ctx, *_ = make_context(PluginKind.EXPORT)
    ctx.register_device(discovery())
    feed = ctx.subscribe_states()

    async def scenario():
        ctx.publish("SN1", "power", Decimal(7))
        view = await anext(aiter(feed))
        assert (view.unit, view.integration, view.device_key) == ("W", "dev1", "SN1")
        ctx.close()

    asyncio.run(scenario())


def test_snapshot_states_lists_active_entities_with_state():
    ctx, registry, *_ = make_context(PluginKind.EXPORT)
    ctx.register_device(discovery(points=("energy", "power")))
    ctx.register_device(discovery(device_key="SN2", points=("power",)))
    ctx.publish("SN1", "power", Decimal(3))
    ctx.publish("SN1", "energy", Decimal(9))
    disabled = entity_uid("example_device", "SN1", "energy")
    registry.set_overrides(disabled, EntityOverrides(enabled=False))
    [view] = ctx.snapshot_states()  # SN2 has no state yet, SN1 energy is disabled
    assert view.entity_uid == entity_uid("example_device", "SN1", "power")
    assert view.value == Decimal(3)
    assert (view.unit, view.integration, view.device_key) == ("W", "dev1", "SN1")


def test_snapshot_states_only_for_export_plugins():
    ctx, *_ = make_context(PluginKind.DEVICE)
    with pytest.raises(PluginError) as caught:
        ctx.snapshot_states()
    assert caught.value.code == "not_allowed"


def test_unknown_owner_gives_an_empty_integration():
    ctx, *_ = make_context(PluginKind.EXPORT)
    ctx.register_device(discovery())
    ctx.publish("SN1", "power", Decimal(1))
    ctx._owner = lambda uid: None  # the device instance has not registered yet
    [view] = ctx.snapshot_states()
    assert (view.integration, view.device_key) == ("", "SN1")


def _describe_context(kind=PluginKind.EXPORT):
    ctx, registry, *_ = make_context(kind)
    ctx._entity_name = lambda record: record.overrides.name or f"de:{record.description.name}"
    return ctx, registry


def test_describe_entities_gives_names_classes_device_and_owner():
    ctx, registry = _describe_context()
    uid = ctx.register_device(discovery(points=("energy", "power")))
    registry.update_device(uid, manufacturer="Schüco", model="SGI", firmware="1.2")
    energy = entity_uid("example_device", "SN1", "energy")
    power_uid = entity_uid("example_device", "SN1", "power")
    registry.set_overrides(energy, EntityOverrides(name="Ertrag"))
    ctx.register_device(discovery(device_key="SN2", points=("power",)))
    registry.set_overrides(
        entity_uid("example_device", "SN2", "power"), EntityOverrides(enabled=False)
    )
    infos = ctx.describe_entities()
    assert [info.entity_uid for info in infos] == [energy, power_uid]  # sorted by entity id
    first, second = infos
    assert first.name == "Ertrag"
    assert second.name == "de:Power"
    assert (first.entity_type, first.measurement_class, first.unit, first.value_behavior) == (
        "sensor",
        "energy",
        "kWh",
        "total_increasing",
    )
    assert (second.integration, second.device_key) == ("dev1", "SN1")
    assert second.entity_id == registry.entity(power_uid).entity_id
    device = second.device
    assert (device.uid, device.name, device.manufacturer, device.model, device.firmware) == (
        uid,
        "Device",
        "Schüco",
        "SGI",
        "1.2",
    )


def test_describe_entities_without_a_known_owner():
    ctx, _registry = _describe_context()
    ctx.register_device(discovery(points=("power",)))
    ctx._owner = lambda uid: None
    [info] = ctx.describe_entities()
    assert (info.integration, info.device_key) == ("", "SN1")


def test_describe_entities_is_for_export_plugins_only():
    ctx, _registry = _describe_context(PluginKind.DEVICE)
    with pytest.raises(PluginError) as caught:
        ctx.describe_entities()
    assert caught.value.code == "not_allowed"
    with pytest.raises(PluginError) as caught:
        asyncio.run(ctx.wait_registry_change())
    assert caught.value.code == "not_allowed"


def test_wait_registry_change_returns_after_a_rename():
    async def scenario():
        ctx, registry = _describe_context()
        ctx.register_device(discovery(points=("power",)))
        now = registry.revision
        waiting = asyncio.ensure_future(ctx.wait_registry_change(now))
        await asyncio.sleep(0)
        assert not waiting.done()
        registry.rename(entity_uid("example_device", "SN1", "power"), "sensor.renamed")
        assert await asyncio.wait_for(waiting, 1) == now + 1

    asyncio.run(scenario())


def _role(registry, point, key="SN1"):
    return registry.entity(entity_uid("example_device", key, point)).description.role


def test_configured_roles_replace_the_profile_role_device_first():
    from confluxius.plugins.context import RoleOverrides

    roles = RoleOverrides(
        entity={"energy": "grid_export", "power": "none"},
        device={"SN1": {"energy": "grid_import"}},
    )
    ctx, registry, *_ = make_context(roles=roles)
    ctx.register_device(discovery(role_rank=1))
    ctx.register_device(discovery(device_key="SN2", role_rank=1))
    assert _role(registry, "energy") == "grid_import"  # the device wins
    assert _role(registry, "power") == "none"  # the profile role removed
    assert _role(registry, "energy", "SN2") == "grid_export"
    assert ctx.role_findings == []


def test_a_role_that_does_not_fit_is_dropped_with_a_finding():
    from confluxius.plugins.context import RoleFinding, RoleOverrides

    roles = RoleOverrides(entity={"power": "grid_power", "missing": "grid_import"}, device={})
    ctx, registry, *_ = make_context(roles=roles)
    ctx.register_device(discovery())  # power without a sign convention
    assert _role(registry, "power") == "none"
    assert ctx.role_findings == [
        RoleFinding("dev1", "SN1", "power", "role_rejected", "sign_convention_mismatch"),
        RoleFinding("dev1", "SN1", "missing", "role_point_unknown", ""),
    ]
    ctx.register_device(discovery())  # registering again reports nothing twice
    assert len(ctx.role_findings) == 2


def test_a_role_for_a_device_that_did_not_register_is_reported():
    from confluxius.plugins.context import RoleFinding, RoleOverrides

    roles = RoleOverrides(entity={}, device={"SN9": {"energy": "grid_import"}})
    ctx, *_ = make_context(roles=roles)
    ctx.register_device(discovery())
    assert ctx.unseen_role_devices() == [RoleFinding("dev1", "SN9", "", "role_device_unknown", "")]
    ctx.register_device(discovery(device_key="SN9"))
    assert ctx.unseen_role_devices() == []


def test_a_configured_title_names_the_device_instead_of_the_plugin_text():
    ctx, registry, *_ = make_context()
    ctx._title = "Wärmepumpe"
    uid = ctx.register_device(discovery())
    assert registry.device(uid).name == "Wärmepumpe"


def test_without_a_title_the_device_keeps_the_name_the_plugin_gave():
    ctx, registry, *_ = make_context()
    uid = ctx.register_device(discovery())
    assert registry.device(uid).name == "Device"
