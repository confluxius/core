"""What the platform learns about a plugin by its id, also when two candidates share one."""

from types import SimpleNamespace

from confluxius.integrations.influxdb_export.plugin import InfluxdbExport
from confluxius.integrations.mqtt_export.plugin import MqttExport
from confluxius.plugin_api import PluginKind
from confluxius.plugin_facts import PluginFacts


def candidate(plugin_class=None, *, plugin="p", kind=PluginKind.DEVICE, adapters=()):
    manifest = SimpleNamespace(id=plugin, kind=kind, adapters=adapters)
    return SimpleNamespace(manifest=manifest, plugin_class=plugin_class)


def facts_of(*candidates):
    return PluginFacts(lambda: SimpleNamespace(candidates=lambda: candidates))


def test_without_a_host_nothing_is_known():
    facts = PluginFacts(lambda: None)
    assert facts.manifest("p") is None and facts.settings_schema("p") is None
    assert facts.secret_settings("p") is None  # not "no secrets": nobody can tell
    assert facts.is_export("p") is False and facts.broker_adapter("p") is None
    assert facts.multicast_group("p") is None and facts.export_attachment("p") is None


def test_the_first_candidate_tells_the_settings_and_any_of_them_the_kind():
    facts = facts_of(
        SimpleNamespace(manifest=None, plugin_class=MqttExport),
        candidate(None),
        candidate(MqttExport, kind=PluginKind.EXPORT, adapters=("mqtt",)),
    )
    assert facts.settings_schema("p") is None and facts.export_attachment("p") is None
    assert facts.is_export("p") and facts.broker_adapter("p") == "mqtt"
    assert not facts.is_export("other")


def test_how_an_export_target_is_connected():
    facts = facts_of(candidate(MqttExport, plugin="m"), candidate(InfluxdbExport, plugin="i"))
    broker, server = facts.export_attachment("m"), facts.export_attachment("i")
    assert broker is not None and server is not None
    assert (broker.kind, broker.adapter, server.kind, server.adapter) == (
        "broker",
        "mqtt",
        "server",
        "http",
    )
    assert "password" in (facts.secret_settings("i") or ())
