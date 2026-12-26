"""A button is something to press, not a measured value: it is not read, published, shown,
given a role, exported or used as a source."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal

from test_app import RecordingPlatform, run_app
from test_computed_plugin import value
from test_computed_review import checked
from test_history_export import Rig, run, spec
from test_host_scheduling import PROFILE
from test_host_use_profile import Learner
from test_host_write_points import UID, session
from test_plugin_context import make_context
from test_plugin_context_export_selection import received

from confluxius.computed_review import Reviewer
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.events import StateChanged
from confluxius.core.registry import Registry, device_uid, entity_uid
from confluxius.core.state import State
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.plugin_api import (
    Discovery,
    PluginKind,
    Quality,
    ReadGroup,
    discovery_from_profile,
)
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType
from confluxius.plugins.context import HostContext, RoleOverrides
from confluxius.plugins.source_watch import SourceGraph
from confluxius.storage.database import Database
from confluxius.storage.metadata import MetadataStore
from confluxius.storage.states import StateStore

DEVICE = device_uid("example_device", "SN1")
POWER = entity_uid("example_device", "SN1", "power")
PRESS = entity_uid("example_device", "SN1", "press")

SENSOR = EntityDescription(
    point="power",
    name="Power",
    entity_type=EntityType.SENSOR,
    measurement_class="power",
    unit="W",
)
# with a power unit, so that only its type keeps it out of the display choices
BUTTON = EntityDescription(
    point="press",
    name="Press",
    entity_type=EntityType.BUTTON,
    measurement_class="power",
    unit="W",
)


def with_button(**more):
    return Discovery(device_key="SN1", name="Device", entities=(SENSOR, BUTTON), **more)


def test_a_button_is_not_in_a_read_group():
    point = PROFILE.points["ac_power"]
    button = replace(
        point, entity=replace(point.entity, point="charge_limit", entity_type=EntityType.BUTTON)
    )
    profile = replace(PROFILE, points={**PROFILE.points, "charge_limit": button})

    found = discovery_from_profile(profile, profile.variants["modbus"], device_key="SN1")

    assert "charge_limit" in {entity.point for entity in found.entities}
    assert [group.points for group in found.read_groups] == [("ac_power",)]


def test_a_button_gets_no_availability_interval():
    ctx, _, states, _, clock = make_context()
    ctx.register_device(
        with_button(
            push_interval_seconds=5,
            read_groups=(ReadGroup(name="main", points=("press",), interval_seconds=5),),
        )
    )

    async def scenario():
        ctx.publish("SN1", "power", Decimal(5))
        await clock.advance(3600)

    asyncio.run(scenario())

    assert states._intervals == {POWER: 5}
    assert [(s.entity_uid, s.quality) for s in states.all()] == [(POWER, Quality.STALE)]


def test_a_button_is_not_a_display_choice():
    offered = []

    class Pressing(Learner):
        async def run(self):
            self.context.register_device(with_button())
            await asyncio.Event().wait()

        def display_defaults(self, entities):
            offered.extend(entity.point for entity in entities)
            return ("press", "power")

    (shown,), _ = session(Pressing, lambda host: host.facts.display_of(UID))

    assert shown.available == ("power",)  # one power value only: no sum either
    assert shown.tokens == ("power",)
    assert offered == ["power"]


def test_a_role_set_for_a_button_is_refused():
    # a role the catalog would accept: only the type speaks against it
    ctx, registry, *_ = make_context(roles=RoleOverrides(entity={"press": "pv_production"}))

    ctx.register_device(with_button())

    assert registry.entity(PRESS).description.role == "none"
    assert [(f.point, f.code, f.reason) for f in ctx.role_findings] == [
        ("press", "role_rejected", "not_a_value")
    ]


def test_a_role_the_profile_gives_a_button_is_dropped():
    ctx, registry, *_ = make_context()
    roled = replace(BUTTON, role="pv_production")

    ctx.register_device(replace(with_button(), entities=(SENSOR, roled)))

    assert registry.entity(PRESS).description.role == "none"
    assert ctx.role_findings == []  # nothing the user configured


def test_a_publish_for_a_button_is_rejected():
    ctx, _, states, _, _ = make_context()
    ctx.register_device(with_button())

    async def scenario():
        return ctx.publish("SN1", "press", Decimal(1)), ctx.publish("SN1", "power", Decimal(5))

    assert asyncio.run(scenario()) == (False, True)
    assert ctx.rejected_publishes == 1
    assert states.get(PRESS) is None


def test_an_export_plugin_never_learns_of_a_button():
    ctx, *_ = make_context(PluginKind.EXPORT)
    ctx.register_device(with_button())

    assert [info.entity_uid for info in ctx.describe_entities()] == [POWER]
    assert ctx._seen() == {POWER}


def test_a_history_target_does_not_list_a_button(tmp_path):
    async def body(rig: Rig):
        rig.registry.add_device("example_device", "SN1", name="Device")
        rig.registry.sync_entities(DEVICE, with_button().entities)
        rig.configure(out=spec())
        return [record.uid for record in rig.exports.allowed_records("out")]

    assert run(tmp_path / "db", body) == [POWER]


def test_a_button_cannot_be_a_source_of_a_computed_value():
    ctx, registry, states, *_ = make_context()
    ctx.register_device(with_button())
    graph = SourceGraph(registry)
    reviewer = Reviewer(registry, states, lambda: graph, Translator(CORE_LOCALES), lambda: "de")
    entries = checked(value("v", "a", {"a": PRESS}))

    result = reviewer.review("calc", {"values": entries}, None)

    assert [(f.severity, f.code, f.input) for f in result.findings] == [
        ("hint", "source_missing", 0)
    ]
    assert result.previews["v"].reason == "source_missing"


def seed_button_with_state(platform):
    """What an earlier version left behind: a button that was read like a value."""
    moment = datetime(2026, 11, 21, 12, 0, tzinfo=UTC)

    async def scenario():
        db = Database(platform.data_dir / "confluxius.db")
        await db.open(moment)
        try:
            registry = Registry(default_catalog(), MetadataStore(db))
            registry.add_device("example_device", "SN1", name="Device")
            registry.sync_entities(DEVICE, (SENSOR, BUTTON))
            StateStore(db).save(
                State(
                    entity_uid=uid,
                    value=Decimal(5),
                    measured_at=moment,
                    received_at=moment,
                    quality=Quality.VALID,
                )
                for uid in (POWER, PRESS)
            )
        finally:
            await db.close()

    platform.data_dir.mkdir(parents=True, exist_ok=True)
    asyncio.run(scenario())


def test_a_restored_button_state_never_appears_anywhere(tmp_path):
    platform = RecordingPlatform(tmp_path)
    seed_button_with_state(platform)
    clock = FakeClock()
    found = {}

    async def during(app):
        events = app.bus.subscribe(StateChanged, name="buttons")
        export = HostContext(
            plugin_id="example_export",
            instance_id="out",
            settings={},
            profiles=(),
            kind=PluginKind.EXPORT,
            clock=app.clock,
            bus=app.bus,
            registry=app.registry,
            states=app.states,
            sources=app.sources,
        )
        feed = export.subscribe_states()
        await clock.advance(120)  # past the grace period of restored states
        found["states"] = [state.entity_uid for state in app.states.all()]
        found["bus"] = {event.state.entity_uid for event in events.drain()}
        found["feed"] = set(await received(feed))
        found["snapshot"] = [view.entity_uid for view in export.snapshot_states()]
        app.history_writer.settle()
        found["history"] = await app.database.call(
            lambda conn: [
                uid
                for (uid,) in conn.execute(
                    "SELECT DISTINCT h.entity_uid FROM raw_history r"
                    " JOIN history_entities h ON h.id = r.entity"
                )
            ]
        )

    run_app(platform, during, clock=clock)

    assert found == {
        "states": [POWER],
        "bus": {POWER},
        "feed": {POWER},
        "snapshot": [POWER],
        "history": [POWER],
    }


def as_sensor():
    return replace(with_button(), entities=(SENSOR, replace(BUTTON, entity_type=EntityType.SENSOR)))


def test_a_point_that_becomes_a_button_loses_its_state():
    ctx, _, states, _, _ = make_context()
    ctx.register_device(as_sensor())

    async def scenario():
        ctx.publish("SN1", "press", Decimal(1))
        ctx.register_device(with_button())

    asyncio.run(scenario())

    assert states.get(PRESS) is None
    assert states.all() == []


def test_an_export_plugin_gets_nothing_that_still_waits_for_a_new_button():
    ctx, *_ = make_context(PluginKind.EXPORT)
    ctx.register_device(as_sensor())

    async def scenario():
        feed = ctx.subscribe_states()
        ctx.publish("SN1", "press", Decimal(1))  # queued while the point was a sensor
        ctx.publish("SN1", "power", Decimal(2))
        assert ctx.is_exported(PRESS)
        ctx.register_device(with_button())
        return await received(feed)

    assert asyncio.run(scenario()) == [POWER]
    # asked by the export runner before it sends, and by mqtt_export to retract a topic
    assert not ctx.is_exported(PRESS)


def test_a_history_target_gets_no_old_rows_of_a_button(tmp_path):
    async def body(rig: Rig):
        rig.registry.add_device("example_device", "SN1", name="Device")
        rig.registry.sync_entities(DEVICE, as_sensor().entities)
        rig.configure(out=spec())
        rig.put(PRESS, 1)
        rig.put(POWER, 2)
        rig.registry.sync_entities(DEVICE, with_button().entities)
        return await rig.values()

    assert run(tmp_path / "db", body) == [2]
