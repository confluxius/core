"""Adding and removing a target at an HTTP server (InfluxDB) through the platform."""

import json

import pytest
from test_integration_add_export import OLD_LINE, TargetHooks, secrets_text
from test_integration_exports import DEVICE
from test_integration_service import content_of, scenario, secrets_of, with_one_device

from confluxius.config.secret_store import SecretStore
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.integration_service import ExportAttachment, IntegrationService
from confluxius.integrations.influxdb_export.plugin import InfluxdbExport

PLUGIN = "influxdb_export"
PASSWORD = "hunter2-geheim"
TOKEN = "t0ken-geheim=="
V1 = {"version": 1, "database": "db", "username": "u", "password": PASSWORD}
V2 = {"version": 2, "org": "o", "bucket": "b", "token": TOKEN}


class ServerHooks(TargetHooks):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.live = {}  # resource id -> plugin ids of the running instances on it

    def is_export(self, plugin):
        return plugin in (PLUGIN, "sink")

    def resource_users(self, resource_id):
        found = self.live.get(resource_id)
        return None if found is None else tuple(found)


def service_for(versions, hooks, tmp_path):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    secrets = tmp_path / "secrets.yaml"
    if not secrets.exists():
        secrets.write_text(OLD_LINE, encoding="utf-8")
    schema = InfluxdbExport.settings_schema
    attachments = {
        PLUGIN: ExportAttachment("server", "http", "", 8086),
        "sink": ExportAttachment("broker", "mqtt", "confluxius", 1883),
    }
    return IntegrationService(
        versions,
        hooks=hooks,
        settings=lambda: {"language": "en"},
        translator=translator,
        secrets=SecretStore(secrets, lambda path: None),
        secret_settings=lambda plugin: ("password", "token") if plugin == PLUGIN else (),
        settings_schema=lambda plugin: schema if plugin == PLUGIN else None,
        export_attachment=attachments.get,
    )


async def prepared(versions, hooks, tmp_path):
    await with_one_device(versions, hooks)
    return service_for(versions, hooks, tmp_path)


async def sync(versions, hooks):
    """What the running platform would hold: the resources and users of the active version."""
    content = await content_of(versions, versions.active_revision)
    live = {r["id"]: [] for r in content.get("resources", [])}
    for entry in content.get("integrations", []):
        wanted = (entry.get("connection") or {}).get("resource")
        if wanted in live:
            live[wanted].append(entry["plugin"])
    hooks.live = live


def target(iid="influx", settings=V2, rid=None, **changes):
    entry = {
        "id": iid,
        "plugin": PLUGIN,
        "title": iid,
        "connection": {"resource": rid or f"{iid}_server"},
        "settings": dict(settings),
        "export_selection": {"new_devices": True},
    }
    return {**entry, **changes}


def server(iid="influx", **changes):
    return {"id": f"{iid}_server", "kind": "http", "host": "192.168.1.20", **changes}


async def add(service, versions, hooks, entry, resource):
    result = await service.add(versions.active_revision, entry, resource)
    await sync(versions, hooks)
    return result


async def section(versions, name):
    content = await content_of(versions, versions.active_revision)
    return {e["id"]: e for e in content.get(name, [])}


@pytest.mark.parametrize(
    ("settings", "secrets"),
    [(V2, {"influx_token": TOKEN}), (V1, {"influx_password": PASSWORD})],
    ids=["v2", "v1"],
)
def test_a_server_target_is_added_with_its_secrets_in_secrets_yaml(tmp_path, settings, secrets):
    async def body(versions):
        hooks = ServerHooks()
        service = await prepared(versions, hooks, tmp_path)

        result = await add(service, versions, hooks, target(settings=settings), server())

        assert result.ok, result
        kept = secrets_of(tmp_path)
        for name, text in secrets.items():
            assert kept[name] == text
        content = await content_of(versions, result.revision)
        shown = await service.details("influx")
        assert "geheim" not in json.dumps(content) + json.dumps(shown)

    scenario(tmp_path, body)


def test_the_platform_sets_adapter_port_connections_and_address(tmp_path):
    async def body(versions):
        hooks = ServerHooks()
        service = await prepared(versions, hooks, tmp_path)
        entry = target(connection={"resource": "influx_server", "address": "mine"})

        result = await add(service, versions, hooks, entry, server())

        assert result.ok, result
        resource = (await section(versions, "resources"))["influx_server"]
        assert resource == {
            "id": "influx_server",
            "kind": "http",
            "host": "192.168.1.20",
            "port": 8086,
            "adapter": "http",
            "connections": 2,
        }
        saved = (await section(versions, "integrations"))["influx"]
        assert saved["connection"] == {"resource": "influx_server", "address": "influx"}
        assert saved["export_selection"]["new_devices"] is True
        assert DEVICE in saved["export_selection"]["devices"]
        assert hooks.calls[-1] == ("start", "influx_server", "influx")

    scenario(tmp_path, body)


def refused_add(tmp_path, entry, resource, field):
    async def body(versions):
        hooks = ServerHooks()
        service = await prepared(versions, hooks, tmp_path)
        calls = list(hooks.calls)

        result = await service.add(1, entry, resource)

        assert (result.ok, result.code, result.field) == (False, "invalid_parameter", field)
        assert versions.active_revision == 1 and len(await versions.list()) == 1
        assert secrets_text(tmp_path) == OLD_LINE and hooks.calls == calls

    scenario(tmp_path, body)


@pytest.mark.parametrize(
    "extra",
    [
        {"username": "u"},
        {"password": PASSWORD},
        {"tls": True},
        {"adapter": "http"},
        {"connections": 9},
        {"response_timeout_seconds": 99},
    ],
)
def test_username_password_tls_or_adapter_from_the_client_are_refused(tmp_path, extra):
    refused_add(tmp_path, target(), server(**extra), "resource")


@pytest.mark.parametrize(
    ("entry", "resource"),
    [
        (target(), server(kind="mqtt")),
        (target(), None),
        (target(connection={"resource": "ir"}), None),
        (target(connection={"resource": "other"}), server()),
        (target(connection={"resource": "influx_server", "min_pause_seconds": 1}), server()),
        (target("keller", plugin="sink", settings={}), server("keller")),
    ],
)
def test_a_broker_resource_for_a_server_target_and_the_reverse_are_refused(
    tmp_path, entry, resource
):
    refused_add(tmp_path, entry, resource, "resource")


@pytest.mark.parametrize("name", ["include", "exclude"])
def test_include_and_exclude_are_refused(tmp_path, name):
    entry = target(settings={**V2, name: {"entities": ["*"]}})
    refused_add(tmp_path, entry, server(), f"integration.settings.{name}")


@pytest.mark.parametrize(
    ("settings", "field", "code"),
    [
        ({"version": 1, "password": PASSWORD}, "database", "required"),
        ({**V2, "token": TOKEN + " "}, "token", "pattern_mismatch"),
        ({"version": 2, "org": "o", "bucket": "b"}, "token", "required"),
        ({**V2, "token": {"$secret": "alt"}}, "token", "wrong_type"),
        ({**V1, "nonsense": 1}, "nonsense", "unknown_key"),
    ],
)
def test_a_wrong_setting_is_named_at_its_field_and_leaves_no_secret(
    tmp_path, settings, field, code
):
    async def body(versions):
        hooks = ServerHooks()
        service = await prepared(versions, hooks, tmp_path)

        result = await service.add(1, target(settings=settings), server())

        assert (result.ok, result.code) == (False, "invalid"), result
        found = [(list(i.path), i.code) for i in result.issues]
        assert (["integrations", 1, "settings", field], code) in found
        assert "geheim" not in str(result)
        assert secrets_text(tmp_path) == OLD_LINE and versions.active_revision == 1

    scenario(tmp_path, body)


def test_fields_of_the_other_version_are_not_kept(tmp_path):
    async def body(versions):
        hooks = ServerHooks()
        service = await prepared(versions, hooks, tmp_path)
        mixed = {**V2, "database": "db", "username": "u", "password": PASSWORD}

        result = await add(service, versions, hooks, target(settings=mixed), server())

        assert result.ok, result
        saved = (await section(versions, "integrations"))["influx"]["settings"]
        assert set(saved) == {"version", "org", "bucket", "token"}
        assert PASSWORD not in secrets_text(tmp_path)
        assert "influx_password" not in secrets_of(tmp_path)

    scenario(tmp_path, body)


async def two(versions, hooks, tmp_path, second_host="192.168.1.20"):
    service = await prepared(versions, hooks, tmp_path)
    first = await add(service, versions, hooks, target("eins"), server("eins"))
    assert first.ok, first
    second = await add(service, versions, hooks, target("zwei"), server("zwei", host=second_host))
    return service, second


@pytest.mark.parametrize("host", ["192.168.1.20", "192.168.1.20."])
def test_a_second_target_at_the_same_server_shares_the_connection(tmp_path, host):
    async def body(versions):
        hooks = ServerHooks()

        _service, second = await two(versions, hooks, tmp_path, host)

        assert second.ok, second
        resources = await section(versions, "resources")
        assert [r for r in resources if r.endswith("_server")] == ["eins_server"]
        saved = (await section(versions, "integrations"))["zwei"]
        assert saved["connection"] == {"resource": "eins_server", "address": "zwei"}
        assert hooks.calls[-1] == ("start", None, "zwei")

    scenario(tmp_path, body)


@pytest.mark.parametrize("host", ["InfluxDB.lan", "influxdb.lan."])
def test_the_spelling_of_the_host_does_not_matter_for_sharing(tmp_path, host):
    async def body(versions):
        hooks = ServerHooks()
        service = await prepared(versions, hooks, tmp_path)
        first = target("eins")
        assert (await add(service, versions, hooks, first, server("eins", host="influxdb.lan"))).ok

        second = await add(service, versions, hooks, target("zwei"), server("zwei", host=host))

        assert second.ok, second
        assert "zwei_server" not in await section(versions, "resources")

    scenario(tmp_path, body)


def test_another_port_gets_a_connection_of_its_own(tmp_path):
    async def body(versions):
        hooks = ServerHooks()
        service = await prepared(versions, hooks, tmp_path)
        assert (await add(service, versions, hooks, target("eins"), server("eins"))).ok

        second = await add(service, versions, hooks, target("zwei"), server("zwei", port=9999))

        assert second.ok, second
        assert (await section(versions, "resources"))["zwei_server"]["port"] == 9999

    scenario(tmp_path, body)


@pytest.mark.parametrize(
    "case", ["device", "login", "tls", "one_connection", "other_user_in_yaml", "not_running"]
)
def test_a_connection_of_a_device_or_with_login_or_tls_or_only_in_yaml_is_not_shared(
    tmp_path, case
):
    async def body(versions):
        hooks = ServerHooks()
        service = await prepared(versions, hooks, tmp_path)
        assert (await add(service, versions, hooks, target("eins"), server("eins"))).ok
        content = await content_of(versions, versions.active_revision)
        resource = next(r for r in content["resources"] if r["id"] == "eins_server")
        if case == "device":
            content["integrations"][0]["connection"] = {"resource": "eins_server", "address": "9"}
        if case == "login":
            resource["username"] = "admin"
        if case == "tls":
            resource["tls"] = True
        if case == "one_connection":
            resource["connections"] = 1
        saved = await versions.save_draft(content, versions.active_revision, origin="ui")
        assert saved.ok, saved
        assert (await versions.activate(saved.revision, versions.active_revision)).ok
        await sync(versions, hooks)
        if case == "other_user_in_yaml":
            hooks.live["eins_server"].append("shelly")
        if case == "not_running":
            del hooks.live["eins_server"]
        before, kept = versions.active_revision, secrets_text(tmp_path)

        second = await service.add(before, target("zwei"), server("zwei"))

        assert (second.ok, second.code) == (False, "resource_busy"), second
        assert versions.active_revision == before and secrets_text(tmp_path) == kept

    scenario(tmp_path, body)


def test_a_resource_id_of_the_yaml_file_is_not_taken_over(tmp_path):
    """The platform runs a resource of that name which the version does not hold."""

    async def body(versions):
        hooks = ServerHooks()
        service = await prepared(versions, hooks, tmp_path)
        hooks.live = {"aus_yaml": [PLUGIN]}

        result = await service.add(1, target(rid="aus_yaml"), server(id="aus_yaml"))

        assert result.ok, result
        assert "aus_yaml_2" in await section(versions, "resources")

    scenario(tmp_path, body)


def test_a_failed_second_add_leaves_the_first_running_and_no_secret(tmp_path):
    async def body(versions):
        hooks = ServerHooks()
        service = await prepared(versions, hooks, tmp_path)
        assert (await add(service, versions, hooks, target("eins"), server("eins"))).ok
        before = await content_of(versions, versions.active_revision)
        kept = secrets_text(tmp_path)
        hooks.fail = "start_failed"

        result = await service.add(versions.active_revision, target("zwei"), server("zwei"))

        assert not result.ok and result.rolled_back, result
        assert await content_of(versions, versions.active_revision) == before
        assert secrets_text(tmp_path) == kept
        assert hooks.calls[-1] == ("stop", None, "zwei")

    scenario(tmp_path, body)


def test_removing_one_of_two_keeps_the_connection_and_removing_both_drops_it_and_the_secrets(
    tmp_path,
):
    async def body(versions):
        hooks = ServerHooks()
        service, second = await two(versions, hooks, tmp_path)
        assert second.ok, second

        first = await service.remove(versions.active_revision, "eins")

        assert first.ok, first
        assert hooks.calls[-1] == ("stop", None, "eins")
        assert "eins_server" in await section(versions, "resources")
        assert set(secrets_of(tmp_path)) >= {"zwei_token"}
        assert "eins_token" not in secrets_of(tmp_path)
        await sync(versions, hooks)

        last = await service.remove(versions.active_revision, "zwei")

        assert last.ok, last
        assert hooks.calls[-1] == ("stop", "eins_server", "zwei")
        assert "eins_server" not in await section(versions, "resources")
        assert secrets_text(tmp_path).strip() == OLD_LINE.strip()

    scenario(tmp_path, body)


def test_the_last_target_leaves_its_connection_to_what_else_runs_on_it(tmp_path):
    async def body(versions):
        hooks = ServerHooks()
        service = await prepared(versions, hooks, tmp_path)
        added = await add(service, versions, hooks, target("eins"), server("eins"))
        assert added.ok, added
        hooks.on_resource["eins_server"] = ["eins", "from_the_file"]

        removed = await service.remove(versions.active_revision, "eins")

        assert removed.ok, removed
        assert hooks.calls[-1] == ("stop", None, "eins")
        assert "eins_server" in await section(versions, "resources")
        assert "eins_token" not in secrets_of(tmp_path)  # that one was the target's own

    scenario(tmp_path, body)


def test_a_taken_resource_id_gets_the_next_free_one(tmp_path):
    async def body(versions):
        hooks = ServerHooks()
        service, second = await two(versions, hooks, tmp_path)
        assert second.ok
        assert (await service.remove(versions.active_revision, "eins")).ok
        await sync(versions, hooks)

        # the name of the first target again, at another server: its old connection lives on
        again = await add(
            service, versions, hooks, target("eins"), server("eins", host="192.168.1.30")
        )

        assert again.ok, again
        saved = (await section(versions, "integrations"))["eins"]
        assert saved["connection"]["resource"] == "eins_server_2"
        assert (await section(versions, "resources"))["eins_server_2"]["host"] == "192.168.1.30"

    scenario(tmp_path, body)


def test_the_address_of_a_server_target_cannot_be_patched(tmp_path):
    async def body(versions):
        hooks = ServerHooks()
        service = await prepared(versions, hooks, tmp_path)
        assert (await add(service, versions, hooks, target(), server())).ok
        before = versions.active_revision

        result = await service.update(before, "influx", {"address": "andere"})

        assert (result.ok, result.code, result.field) == (
            False,
            "invalid_parameter",
            "changes.address",
        )
        assert versions.active_revision == before

    scenario(tmp_path, body)
