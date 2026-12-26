import asyncio
import json
import sys
from decimal import Decimal
from pathlib import Path

import pytest
from test_compat import env

from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.registry import Registry, entity_uid
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.i18n import Translator
from confluxius.plugin_api import PluginError, Quality
from confluxius.plugin_api.forms import check_form
from confluxius.plugins.context import HostContext
from confluxius.plugins.discovery import check_plugins, find_plugins, load_plugins
from confluxius.plugins.host import PluginHost
from confluxius.plugins.instances import HostSettings, InstanceConfig

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "plugins"


@pytest.fixture(autouse=True)
def forget_plugin_modules():
    yield
    for key in [k for k in sys.modules if k.startswith("confluxius_plugins")]:
        del sys.modules[key]


def loaded():
    candidates = find_plugins([EXAMPLES])
    adapters = frozenset({"modbus", "modbus_rtu", "modbus_tcp", "http", "mqtt"})
    check_plugins(candidates, env(adapters=adapters))
    load_plugins(candidates, Translator(), default_catalog(), allow_unverified=False)
    return {c.manifest.id: c for c in candidates}


def parts():
    clock = FakeClock()
    bus = EventBus()
    registry = Registry(default_catalog())
    sources = SourceSelector(clock, bus, hold_seconds=60)
    states = StateManager(clock, bus, observer=sources.observe)
    return clock, bus, registry, states, sources


def host_for(*pairs):
    """A host with one instance per (candidate, settings) pair, ids are the plugin ids."""
    clock, bus, registry, states, sources = parts()
    host = PluginHost(
        clock=clock,
        bus=bus,
        registry=registry,
        states=states,
        sources=sources,
        settings=HostSettings(),
    )
    configs = [
        InstanceConfig(
            id=c.manifest.id,
            plugin=c.manifest.id,
            enabled=True,
            settings=settings,
            path=("integrations", index),
        )
        for index, (c, settings) in enumerate(pairs)
    ]
    host.prepare([c for c, _ in pairs], configs)
    return host, clock, states


def test_all_examples_are_accepted():
    found = loaded()
    assert sorted(found) == [
        "bus_load",
        "example_device",
        "example_export",
        "example_protocol",
        "example_service",
        "http_load",
        "mqtt_load",
        "stall_test",
    ]
    assert all(c.accepted and not c.warnings for c in found.values())


def test_example_plugins_list_includes_http_load_with_the_http_adapter():
    candidate = loaded()["http_load"]
    assert candidate.manifest.adapters == ("http",) or list(candidate.manifest.adapters) == ["http"]
    settings = candidate.plugin_class.settings_schema.fields
    assert (settings["path"].default, settings["field"].default) == ("/status", "power_w")
    assert (settings["interval_seconds"].minimum, settings["interval_seconds"].maximum) == (1, 3600)
    assert settings["interval_seconds"].default == 5


def test_example_plugins_list_includes_mqtt_load_with_the_mqtt_adapter():
    candidate = loaded()["mqtt_load"]
    assert list(candidate.manifest.adapters) == ["mqtt"]
    settings = candidate.plugin_class.settings_schema.fields
    assert settings["subscribe"].required
    assert settings["publish_topic"].default == ""
    assert settings["interval_seconds"].default == 5


def mqtt_load_setup(settings):
    candidate = loaded()["mqtt_load"]
    clock, bus, registry, states, sources = parts()
    context = HostContext(
        instance_id="ml",
        plugin_id="mqtt_load",
        settings={"interval_seconds": 5, **settings},
        profiles=candidate.profiles,
        kind=candidate.manifest.kind,
        clock=clock,
        bus=bus,
        registry=registry,
        states=states,
        sources=sources,
    )
    return asyncio.run(candidate.plugin_class().setup(context))


@pytest.mark.parametrize(
    ("settings", "code"),
    [
        ({"subscribe": ""}, "invalid_subscribe"),
        ({"subscribe": "a/#/b"}, "invalid_subscribe"),
        ({"subscribe": "a+/b"}, "invalid_subscribe"),
        ({"subscribe": "a", "publish_topic": "a/+"}, "invalid_publish_topic"),
        ({"subscribe": "a", "publish_topic": "a/#"}, "invalid_publish_topic"),
    ],
)
def test_mqtt_load_rejects_invalid_topics_in_setup(settings, code):
    with pytest.raises(PluginError) as raised:
        mqtt_load_setup(settings)
    assert raised.value.code == code


def test_mqtt_load_accepts_valid_topics_in_setup():
    mqtt_load_setup({"subscribe": "load/#", "publish_topic": "load/count"})
    mqtt_load_setup({"subscribe": "+/a/+"})  # no publication


@pytest.fixture
def host_context_factory():
    """Builds a HostContext for an example plugin, with an optional profile and variant."""

    def build(*, plugin, settings, profile=None, variant=None, candidate=None):
        candidate = candidate or loaded()[plugin]
        chosen = next((p for p in candidate.profiles if p.key == profile), None)
        clock, bus, registry, states, sources = parts()
        return HostContext(
            instance_id="dev",
            plugin_id=plugin,
            settings=settings,
            profiles=candidate.profiles,
            profile=chosen,
            variant=chosen.variants[variant] if chosen is not None and variant else None,
            kind=candidate.manifest.kind,
            clock=clock,
            bus=bus,
            registry=registry,
            states=states,
            sources=sources,
        )

    return build


def test_example_device_discovers_from_selected_profile(host_context_factory):
    context = host_context_factory(
        plugin="example_device",
        profile="ex_1000",
        variant="modbus",
        settings={"serial": "sn1", "interval_seconds": 5},
    )
    plugin = loaded()["example_device"].plugin_class()
    asyncio.run(plugin.setup(context))
    discovery = asyncio.run(plugin.discover())
    assert discovery.read_groups[0].interval_seconds == 5


def test_example_device_without_profile_or_variant_has_no_read_groups(host_context_factory):
    plugin_class = loaded()["example_device"].plugin_class
    for profile, variant in ((None, None), ("ex_1000", None)):
        context = host_context_factory(
            plugin="example_device", profile=profile, variant=variant, settings={"serial": "s"}
        )
        plugin = plugin_class()
        asyncio.run(plugin.setup(context))
        discovery = asyncio.run(plugin.discover())
        assert discovery.device_key == "s" and discovery.read_groups == ()


def test_example_device_interval_setting_has_a_default_of_ten_seconds():
    field = loaded()["example_device"].plugin_class.settings_schema.fields["interval_seconds"]
    assert (field.default, field.minimum, field.maximum) == (10, 1, 86400)


def test_example_device_discovers_from_its_profile(host_context_factory):
    context = host_context_factory(
        plugin="example_device",
        profile="ex_1000",
        variant="modbus",
        settings={"serial": "SN1"},
    )
    plugin = loaded()["example_device"].plugin_class()

    async def scenario():
        await plugin.setup(context)
        return await plugin.discover()

    discovery = asyncio.run(scenario())
    assert discovery.device_key == "SN1"
    assert {e.point for e in discovery.entities} == {"ac_power", "charge_limit"}
    (group,) = discovery.read_groups
    assert group.name == "main" and group.interval_seconds == 10
    assert set(group.points) == {"ac_power", "charge_limit"}
    assert [w.point for w in discovery.write_points] == ["charge_limit"]
    (capability,) = discovery.capabilities
    assert (capability.key, capability.point) == ("charge_power_settable", "charge_limit")
    context.register_device(discovery)  # the registry accepts what the plugin describes


def test_example_service_publishes_values():
    host, clock, states = host_for((loaded()["example_service"], {"interval_seconds": 1}))

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(3)
        await host.stop(clock.monotonic() + 5)
        task.cancel()

    asyncio.run(scenario())
    state = states.get(entity_uid("example_service", "virtual", "outdoor_temperature"))
    assert state is not None and state.quality is Quality.VALID
    assert isinstance(state.value, Decimal)
    assert state.value == state.value.quantize(Decimal("0.1"))


def test_example_export_receives_states():
    found = loaded()
    host, clock, _states = host_for(
        (found["example_export"], {}), (found["example_service"], {"interval_seconds": 1})
    )

    async def scenario():
        task = asyncio.create_task(host.run())
        await clock.advance(3)
        received = host._instances["example_export"].plugin.received
        await host.stop(clock.monotonic() + 5)
        task.cancel()
        return received

    assert asyncio.run(scenario()) >= 1


def test_example_service_form_is_consistent():
    plugin_class = loaded()["example_service"].plugin_class
    assert check_form(plugin_class.form, plugin_class.settings_schema) == []


def test_example_texts_cover_every_used_key():
    for candidate in loaded().values():
        directory = candidate.directory / "locales"
        en = json.loads((directory / "en.json").read_text(encoding="utf-8"))
        de = json.loads((directory / "de.json").read_text(encoding="utf-8"))
        assert set(en) == set(de)
        used = {"name", "description"}
        schema = candidate.plugin_class.settings_schema
        for field in schema.fields.values():
            used |= {k for k in (field.label_key, field.help_key) if k}
        form = candidate.plugin_class.form
        if form is not None:
            used |= {step.title_key for step in form.steps}
        for profile in candidate.profiles:
            used |= {p.entity.name for p in profile.points.values() if p.entity is not None}
        if candidate.manifest.id == "example_service":
            used.add("entity.outdoor_temperature")
        assert used <= set(en), (candidate.manifest.id, used - set(en))


def test_example_device_with_unverified_profile_declares_no_writes(tmp_path, host_context_factory):
    import shutil

    shutil.copytree(EXAMPLES / "example_device", tmp_path / "example_device")
    profile = tmp_path / "example_device" / "profiles" / "ex_1000.yaml"
    profile.write_text(
        profile.read_text(encoding="utf-8").replace(
            "verification: field_tested", "verification: unverified"
        ),
        encoding="utf-8",
    )
    candidates = find_plugins([tmp_path])
    check_plugins(candidates, env(adapters=frozenset({"modbus_rtu", "modbus_tcp"})))
    load_plugins(candidates, Translator(), default_catalog(), allow_unverified=True)
    candidate = next(c for c in candidates if c.manifest.id == "example_device")
    assert candidate.accepted and candidate.profiles
    assert all(point.write is None for point in candidate.profiles[0].points.values())
    context = host_context_factory(
        plugin="example_device",
        candidate=candidate,
        profile="ex_1000",
        variant="modbus",
        settings={"serial": "SN1"},
    )
    plugin = candidate.plugin_class()

    async def scenario():
        await plugin.setup(context)
        return await plugin.discover()

    discovery = asyncio.run(scenario())
    assert discovery.write_points == ()
    assert discovery.capabilities == ()
