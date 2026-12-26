"""Adding and changing an export target: what it must bring, what the platform sets itself."""

import json

import pytest
from test_integration_exports import DEVICE, OTHER, ExportHooks
from test_integration_service import content_of, scenario, secrets_of, with_one_device

from confluxius.config.secret_store import SecretStore
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.integration_service import (
    ExportAttachment,
    IntegrationService,
    LiveStartError,
)
from confluxius.integrations.homeassistant_mqtt.plugin import HomeAssistantMqtt
from confluxius.integrations.mqtt_export.plugin import MqttExport
from confluxius.plugin_api.schema import Field

SINK_SCHEMA = Field(
    kind="object",
    fields={
        "base_topic": Field(kind="string", default="confluxius"),
        "payload": Field(kind="choice", choices=("value", "json"), default="value"),
        "retain": Field(kind="boolean", default=True),
        "include": Field(kind="any"),
        "exclude": Field(kind="any"),
    },
)
OLD_LINE = "alt: bleibt\n"


class TargetHooks(ExportHooks):
    def is_export(self, plugin):
        return plugin in ("sink", "alien")  # "alien" is an export without a broker attachment

    def broker_adapter(self, plugin):
        return "mqtt" if plugin == "listener" else None


def service_for(versions, hooks, tmp_path):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    secrets = tmp_path / "secrets.yaml"
    if not secrets.exists():
        secrets.write_text(OLD_LINE, encoding="utf-8")
    return IntegrationService(
        versions,
        hooks=hooks,
        settings=lambda: {"language": "en"},
        translator=translator,
        secrets=SecretStore(secrets, lambda path: None),
        secret_settings=lambda plugin: (),
        settings_schema=lambda plugin: SINK_SCHEMA if plugin == "sink" else None,
        export_attachment=lambda plugin: (
            ExportAttachment("broker", "mqtt", "confluxius") if plugin == "sink" else None
        ),
    )


async def prepared(versions, hooks, tmp_path):
    """One device at revision 1, and the service that adds targets."""
    await with_one_device(versions, hooks)
    return service_for(versions, hooks, tmp_path)


def target(iid="keller", plugin="sink", rid=None, selection=..., **changes):
    entry = {
        "id": iid,
        "plugin": plugin,
        "connection": {"resource": rid or f"{iid}_broker"},
        "export_selection": {"new_devices": False} if selection is ... else selection,
    }
    if entry["export_selection"] is None:
        del entry["export_selection"]
    return {**entry, **changes}


def broker(iid="keller", password="geheim-123", **changes):
    entry = {"id": f"{iid}_broker", "kind": "mqtt", "host": "192.168.1.20", "port": 1883}
    if password:
        entry |= {"username": "u", "password": password}
    return {**entry, **changes}


def secrets_text(tmp_path):
    return (tmp_path / "secrets.yaml").read_text(encoding="utf-8")


async def entry_of(versions, revision, section, wanted):
    content = await content_of(versions, revision)
    return next(e for e in content[section] if e["id"] == wanted)


@pytest.mark.parametrize(
    ("settings", "topic"),
    [({}, "confluxius/status"), ({"base_topic": "haus/keller"}, "haus/keller/status")],
)
def test_the_platform_sets_adapter_and_status_topic(tmp_path, settings, topic):
    async def body(versions):
        service = await prepared(versions, TargetHooks(), tmp_path)
        resource = broker(adapter="other", status_topic="x")
        result = await service.add(1, target(settings=settings), resource)
        assert result.ok, result
        saved = await entry_of(versions, result.revision, "resources", "keller_broker")
        assert (saved["adapter"], saved["status_topic"]) == ("mqtt", topic)
        assert "client_id" not in saved

    scenario(tmp_path, body)


def test_every_known_device_gets_an_entry(tmp_path):
    async def body(versions):
        service = await prepared(versions, TargetHooks(), tmp_path)
        selection = {"new_devices": True, "devices": {DEVICE: ["power", "energy"]}}
        result = await service.add(1, target(selection=selection), broker())
        assert result.ok, result
        saved = await entry_of(versions, result.revision, "integrations", "keller")
        assert saved["export_selection"] == {
            "new_devices": True,
            "devices": {DEVICE: ["energy", "power"], OTHER: "all"},
        }

    scenario(tmp_path, body)


def refused_add(tmp_path, entry, resource, field):
    async def body(versions):
        hooks = TargetHooks()
        service = await prepared(versions, hooks, tmp_path)
        calls = list(hooks.calls)
        result = await service.add(1, entry, resource)
        assert (result.ok, result.code, result.field) == (False, "invalid_parameter", field)
        assert versions.active_revision == 1 and len(await versions.list()) == 1
        assert secrets_text(tmp_path) == OLD_LINE and hooks.calls == calls

    scenario(tmp_path, body)


@pytest.mark.parametrize(
    ("entry", "resource", "field"),
    [
        (target(selection=None), broker(), "integration.export_selection"),
        (target(selection={"devices": {}}), broker(), "integration.export_selection"),
        (target(selection="all"), broker(), "integration.export_selection"),
        (
            target(selection={"new_devices": True, "devices": {"meter:XX": "none"}}),
            broker(),
            "integration.export_selection.devices",
        ),
        (target(plugin="alien"), broker(), "integration.plugin"),
        (target(), None, "resource"),
        (target(), broker(kind="http"), "resource"),
        (target(rid="somewhere_else"), broker(), "resource"),
        (target(connection="keller_broker"), broker(), "resource"),
        (target(settings={"include": {}}), broker(), "integration.settings.include"),
        (
            target(settings={"exclude": {"entities": ["a"]}}),
            broker(),
            "integration.settings.exclude",
        ),
    ],
)
def test_what_an_export_must_bring(tmp_path, entry, resource, field):
    refused_add(tmp_path, entry, resource, field)


@pytest.mark.parametrize(
    ("entry", "resource", "field"),
    [
        (
            target(plugin="meter", rid="r9"),
            {"id": "r9", "kind": "serial_stream", "device": "/dev/ttyUSB9"},
            "integration.export_selection",
        ),
        (target(plugin="meter", selection=None), broker(), "resource"),
    ],
)
def test_what_a_device_must_not_bring(tmp_path, entry, resource, field):
    refused_add(tmp_path, entry, resource, field)


def test_a_device_that_reads_a_broker_brings_its_connection(tmp_path):
    async def body(versions):
        service = await prepared(versions, TargetHooks(), tmp_path)
        entry = target("wp", plugin="listener", selection=None)
        result = await service.add(1, entry, broker("wp", adapter="other"))
        assert result.ok, result
        saved = await entry_of(versions, result.revision, "resources", "wp_broker")
        assert saved["adapter"] == "mqtt"
        assert not saved.get("status_topic")
        assert "geheim-123" not in str(saved)
        assert "geheim-123" in secrets_text(tmp_path)

    scenario(tmp_path, body)


def test_a_broker_connection_must_be_the_one_the_device_names(tmp_path):
    entry = target("wp", plugin="listener", selection=None, rid="elsewhere")
    refused_add(tmp_path, entry, broker("wp"), "resource")


def test_a_taken_base_topic_names_the_field_and_keeps_nothing(tmp_path):
    async def body(versions):
        service = await prepared(versions, TargetHooks(), tmp_path)
        assert (await service.add(1, target("eins"), broker("eins"))).ok
        before = secrets_text(tmp_path)
        result = await service.add(2, target("zwei"), broker("zwei", password="anderes-456"))
        assert (result.ok, result.code) == (False, "invalid"), result
        assert [(i.code, i.path) for i in result.issues] == [
            ("base_topic_taken", ("integrations", 2, "settings", "base_topic"))
        ]
        issue = result.issues[0]
        assert issue.message and issue.hint and "config." not in issue.message + issue.hint
        assert secrets_text(tmp_path) == before and versions.active_revision == 2
        again = target("zwei", settings={"base_topic": "zweites"})
        assert (await service.add(2, again, broker("zwei", password="anderes-456"))).ok

    scenario(tmp_path, body)


def test_a_failed_start_keeps_no_password(tmp_path):
    async def body(versions):
        hooks = TargetHooks()
        service = await prepared(versions, hooks, tmp_path)

        async def failing(resource_id, integration_id):
            raise LiveStartError("start_failed")

        hooks.start = failing
        result = await service.add(1, target(), broker())
        assert (result.ok, result.code, result.rolled_back) == (False, "start_failed", True)
        assert secrets_text(tmp_path) == OLD_LINE

    scenario(tmp_path, body)


def test_the_password_is_stored_as_a_secret_only(tmp_path):
    async def body(versions):
        service = await prepared(versions, TargetHooks(), tmp_path)
        (tmp_path / "secrets.yaml").write_text("keller_password: von-hand\n", encoding="utf-8")
        result = await service.add(1, target(), broker())
        assert result.ok, result
        saved = await entry_of(versions, result.revision, "resources", "keller_broker")
        assert saved["password"] == {"$secret": "keller_password_2"}
        for revision in range(1, result.revision + 1):
            assert "geheim-123" not in json.dumps(await content_of(versions, revision))
        assert secrets_of(tmp_path) == {
            "keller_password": "von-hand",
            "keller_password_2": "geheim-123",
        }

    scenario(tmp_path, body)


@pytest.mark.parametrize("name", ["base_topic", "include", "exclude"])
def test_the_base_topic_and_lists_of_a_target_cannot_be_changed(tmp_path, name):
    async def body(versions):
        service = await prepared(versions, TargetHooks(), tmp_path)
        assert (await service.add(1, target(), broker())).ok
        result = await service.update(2, "keller", {"settings": {name: "x", "retain": False}})
        assert (result.ok, result.code, result.field) == (
            False,
            "not_changeable",
            f"changes.settings.{name}",
        )
        assert versions.active_revision == 2

    scenario(tmp_path, body)


def test_other_settings_of_a_target_can_be_changed(tmp_path):
    async def body(versions):
        service = await prepared(versions, TargetHooks(), tmp_path)
        assert (await service.add(1, target(), broker())).ok
        patch = {"settings": {"payload": "json", "retain": False}}
        result = await service.update(2, "keller", patch)
        assert result.ok, result

    scenario(tmp_path, body)


@pytest.mark.parametrize("typed", ["haus/keller/", "a/#", "x" * 300, "", 5, ["a"], {"a": 1}])
def test_a_wrong_base_topic_is_reported_at_its_field(tmp_path, typed):
    # with the schema of the real plugin; a target with the default topic exists already
    async def body(versions):
        hooks = TargetHooks()
        service = await prepared(versions, hooks, tmp_path)
        assert (await service.add(1, target("eins"), broker("eins"))).ok
        service._checks._settings_schema = lambda plugin: MqttExport.settings_schema
        before, calls = secrets_text(tmp_path), list(hooks.calls)
        entry = target("zwei", settings={"base_topic": typed})
        result = await service.add(2, entry, broker("zwei"))
        assert (result.ok, result.code) == (False, "invalid"), result
        assert [i.path for i in result.issues] == [("integrations", 2, "settings", "base_topic")]
        assert result.issues[0].code != "base_topic_taken"
        assert secrets_text(tmp_path) == before and hooks.calls == calls
        assert versions.active_revision == 2 and len(await versions.list()) == 2

    scenario(tmp_path, body)


@pytest.mark.parametrize(
    ("plugin_class", "settings"),
    [
        # Home Assistant says "online" there itself, whatever kind of target ours is
        (MqttExport, {"base_topic": "homeassistant"}),
        (HomeAssistantMqtt, {"base_topic": "homeassistant"}),
        # with a prefix or a birth message of one's own, its topics are the foreign ones
        (HomeAssistantMqtt, {"base_topic": "ha", "discovery_prefix": "ha"}),
        (HomeAssistantMqtt, {"base_topic": "haus/ha", "birth_topic": "haus/ha/status"}),
    ],
)
def test_a_status_topic_of_home_assistant_is_never_taken(tmp_path, plugin_class, settings):
    async def body(versions):
        hooks = TargetHooks()
        service = await prepared(versions, hooks, tmp_path)
        service._checks._settings_schema = lambda plugin: plugin_class.settings_schema
        calls = list(hooks.calls)
        result = await service.add(1, target(settings=settings), broker())
        assert (result.ok, result.code) == (False, "invalid"), result
        assert [(i.code, i.path) for i in result.issues] == [
            ("base_topic_reserved", ("integrations", 1, "settings", "base_topic"))
        ]
        issue = result.issues[0]
        assert issue.message and issue.hint and "config." not in issue.message + issue.hint
        assert secrets_text(tmp_path) == OLD_LINE and hooks.calls == calls
        assert versions.active_revision == 1 and len(await versions.list()) == 1

    scenario(tmp_path, body)


@pytest.mark.parametrize("base_topic", ["confluxius/ha", "homeassistant/confluxius"])
def test_a_base_topic_beside_those_of_home_assistant_is_fine(tmp_path, base_topic):
    async def body(versions):
        service = await prepared(versions, TargetHooks(), tmp_path)
        service._checks._settings_schema = lambda plugin: HomeAssistantMqtt.settings_schema
        result = await service.add(1, target(settings={"base_topic": base_topic}), broker())
        assert result.ok, result

    scenario(tmp_path, body)
