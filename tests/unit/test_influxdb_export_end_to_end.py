"""The InfluxDB export with the running platform against a scripted server on 127.0.0.1."""

import asyncio
import json
import logging
import sys
import time

import pytest
from influx_fakes import Reply, ScriptedInflux
from net import free_port, wait_until
from test_history_export_end_to_end import (
    CALC,
    EXTRA,
    SOURCE,
    SUM,
    VALUES,
    publish,
    stored_targets,
    until_confirmed,
    until_stored,
)
from test_history_export_end_to_end import Setup as PlatformSetup

from confluxius.app import _target_spec
from confluxius.core.export_selection import ExportSelection
from confluxius.core.tool_errors import ToolError
from confluxius.plugin_api.export import Selection
from confluxius.plugin_api.schema import validate
from confluxius.plugins import discovery
from confluxius.setup_service import SetupService

# waits of the plugin, shortened; the module is imported anew by the platform
QUICK = {
    "RETRY_FIRST": 0.1,
    "RETRY_MAX": 0.3,
    "POLL_SECONDS": 0.1,
    "LOGIN_PAUSE": 0.3,
    "REFUSED_PAUSE": 0.05,
}
PASSWORD = "hunter2-geheim"
TOKEN = "t0ken-geheim=="


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    """The plugin's constants, patched each time the platform imports it; a test may add some."""
    wanted = dict(QUICK)
    original = discovery._import_class

    def patched(directory, name, module_name, class_name):
        cls = original(directory, name, module_name, class_name)
        if directory.name == "influxdb_export":
            for constant, value in wanted.items():
                monkeypatch.setattr(sys.modules[cls.__module__], constant, value)
        return cls

    monkeypatch.setattr(discovery, "_import_class", patched)
    return wanted


def target(instance="influx", *, address="a", settings=None, connection=""):
    settings = settings or "version: 1, database: db"
    return (
        f"  - {{id: {instance}, plugin: influxdb_export,"
        f" connection: {{resource: db, address: {address}{connection}}},"
        f" settings: {{{settings}}}}}\n"
    )


class Setup(PlatformSetup):
    """With a second HTTP resource for the InfluxDB."""

    def __init__(self, tmp_path):
        super().__init__(tmp_path)
        self.db_port = free_port()
        self.server = ScriptedInflux(self.db_port)

    def configure(self, *targets, resource=""):
        resources = (
            f"  - {{id: boerse, kind: http, host: 127.0.0.1, port: {self.http_port},"
            " adapter: http}\n"
            f"  - {{id: db, kind: http, host: 127.0.0.1, port: {self.db_port}, adapter: http,"
            f" reopen_initial_seconds: 0.1{resource}}}\n"
        )
        (self.platform.config_dir / "confluxius.yaml").write_text(
            "storage:\n  history:\n    enabled: true\n    bundle_seconds: 1\n"
            "    rules:\n      - {match: {entities: ['*']}, strategy: every}\n"
            f"resources:\n{resources}"
            f"integrations:\n{SOURCE}{VALUES}{''.join(targets)}",
            encoding="utf-8",
        )

    def run(self, body, *, serving=True):
        async def served(app):
            if serving:
                await self.server.start()
            try:
                return await body(app)
            finally:
                await self.server.stop()

        return super().run(served)


def name_of(app):
    return app.registry.entity(EXTRA).entity_id


def shown(app, instance="influx"):
    return app.plugins.facts.describe(instance)


async def until_arrived(setup, app, expected, timeout=15):
    await wait_until(lambda: setup.server.values(name_of(app)) == expected, timeout=timeout)


@pytest.mark.parametrize(
    ("settings", "path", "query"),
    [
        ("version: 1, database: db", "/write", {"db": "db", "precision": "ms"}),
        (
            "version: 2, org: o, bucket: b, token: tok",
            "/api/v2/write",
            {"org": "o", "bucket": "b", "precision": "ms"},
        ),
    ],
    ids=["v1", "v2"],
)
def test_values_arrive_with_entity_unit_and_time(tmp_path, settings, path, query):
    setup = Setup(tmp_path)
    setup.configure(target(settings=settings))

    async def body(app):
        await publish(app, 1001)
        await until_arrived(setup, app, [1001])
        await until_stored(app, value=1001)
        stored = (await app.history_store.read(EXTRA, 0, 2**62, 100_000)).points
        recorded_at = next(p.ts_ms for p in stored if p.value == 1001)
        record = app.registry.entity(EXTRA)
        wanted = f"entity={record.entity_id}"
        line = next(
            x.decode()
            for r in setup.server.accepted
            for x in r.lines
            if wanted.encode() in x and b"value=1001 " in x
        )
        assert line.endswith(f" value=1001 {recorded_at}")
        unit = record.description.unit
        assert (f",unit={unit} " in line) is bool(unit)
        request = setup.server.accepted[-1]
        assert (request.method, request.path, request.query) == ("POST", path, query)
        assert request.headers.get("authorization") == ("Token tok" if path != "/write" else None)

    setup.run(body)


def test_an_outage_leaves_no_hole(tmp_path):
    setup = Setup(tmp_path)
    setup.configure(target())

    async def body(app):
        await publish(app, 1001)
        await until_arrived(setup, app, [1001])
        await setup.server.stop()
        for value in (1002, 1003, 1004):
            await publish(app, value)
        await until_stored(app, value=1004)
        await wait_until(lambda: shown(app)["state"] == "unreachable", timeout=15)
        await setup.server.start()
        await until_arrived(setup, app, [1001, 1002, 1003, 1004])
        await wait_until(lambda: shown(app)["state"] == "ok", timeout=15)

    setup.run(body)


def test_a_restart_in_the_middle_of_a_backlog_leaves_no_hole(tmp_path, waits):
    setup = Setup(tmp_path)
    setup.configure(target())
    wanted = list(range(1001, 1009))
    seen = {}

    async def record(app):
        for value in wanted:
            await publish(app, value)
        await until_stored(app, value=wanted[-1])
        seen["name"] = name_of(app)

    async def part(app):
        await wait_until(lambda: setup.server.values(seen["name"]) != [], timeout=15)

    async def rest(app):
        await until_arrived(setup, app, wanted)

    setup.run(record, serving=False)
    waits.update(BATCH_ROWS=2, BATCH_PAUSE=0.3)
    setup.run(part)
    assert 0 < len(setup.server.values(seen["name"])) < len(wanted)  # stopped in the middle
    waits.update(BATCH_ROWS=1000, BATCH_PAUSE=1.0)
    setup.run(rest)


def test_a_list_of_the_yaml_file_taken_back_sends_nothing_from_its_time(tmp_path):
    """The rule names an instance: the platform has to know who registered the device."""
    setup = Setup(tmp_path)
    setup.configure(target(settings="version: 1, database: db, exclude: {integrations: [calc]}"))
    seen = {}

    async def left_out(app):
        await publish(app, 1001)
        await until_stored(app, value=1001)
        await wait_until(lambda: shown(app)["state"] == "unreachable", timeout=15)  # behind
        seen["name"] = name_of(app)

    setup.run(left_out, serving=False)
    setup.configure(target())

    async def taken_back(app):
        await wait_until(lambda: setup.server.accepted != [], timeout=15)
        await publish(app, 1002)
        await wait_until(lambda: 1002 in setup.server.values(seen["name"]), timeout=15)
        assert 1001 not in setup.server.values(seen["name"])

    setup.run(taken_back)


@pytest.mark.parametrize(
    ("settings", "wanted"),
    [
        ({}, None),
        ({"include": {}, "exclude": {}}, None),
        ({"exclude": {"entities": ["a*"]}}, Selection.from_settings({}, {"entities": ["a*"]})),
        (
            {"include": {"integrations": ["x"], "devices": ["x/1"]}},
            Selection.from_settings({"integrations": ["x"], "devices": ["x/1"]}, {}),
        ),
        # a line left empty in the file counts as if it were not there, as for the plugin
        (
            {"include": None, "exclude": {"entities": ["a*"]}},
            Selection.from_settings({}, {"entities": ["a*"]}),
        ),
        (
            {"exclude": {"entities": ["a*"], "devices": None}},
            Selection.from_settings({}, {"entities": ["a*"]}),
        ),
        # another plugin may give these names another meaning: then they are none of ours
        ({"include": ["a"]}, None),
        ({"exclude": {"names": ["a"]}}, None),
        ({"exclude": {"entities": "a*"}}, None),
        ({"exclude": {"entities": [1]}}, None),
        ({"exclude": None}, None),
    ],
)
def test_the_positions_take_include_and_exclude_of_an_entry(settings, wanted):
    assert _target_spec({"plugin": "p", "settings": settings}).lists == wanted


def test_an_answer_after_three_seconds_is_waited_for(tmp_path):
    setup = Setup(tmp_path)
    setup.configure(target(), resource=", response_timeout_seconds: 1")
    setup.server.respond = lambda _request: Reply(delay=3.0)

    async def body(app):
        await publish(app, 1001)
        await until_arrived(setup, app, [1001], timeout=20)
        needle = f"entity={name_of(app)}".encode()
        carrying = [
            r
            for r in setup.server.requests
            if any(needle in x and b"value=1001 " in x for x in r.lines)
        ]
        assert len(carrying) == 1
        assert app.export_status("influx")["counters"]["send_errors"] == 0

    setup.run(body)


def test_an_answer_in_two_parts_past_the_old_limit_arrives(tmp_path):
    setup = Setup(tmp_path)
    # the longest transaction of this resource was 1 s: both parts come after it
    setup.configure(target(), resource=", response_timeout_seconds: 1, max_requests: 1")
    setup.server.respond = lambda _request: Reply(401, b'{"error":"no"}', delay=1.5, pause=1.0)

    async def body(app):
        await wait_until(lambda: shown(app).get("state") not in (None, "starting"), timeout=20)
        assert (shown(app)["state"], shown(app)["cause"]) == ("login_refused", "auth")

    setup.run(body)


def test_many_failures_do_not_block_the_target(tmp_path):
    setup = Setup(tmp_path)
    setup.configure(target(connection=", response_timeout_seconds: 0.3"))
    # 503: the server still writes a late answer, which must not count as accepted
    slow = [Reply(503, delay=1.0)] * 5
    setup.server.respond = lambda _request: slow.pop() if slow else Reply()

    async def body(app):
        await publish(app, 1001)
        # a blocked device would stay silent for 10 s at least
        await until_arrived(setup, app, [1001], timeout=8)
        assert not slow
        assert app.export_status("influx")["counters"]["send_errors"] >= 5

    setup.run(body)


def test_the_status_of_a_history_target_has_no_broker_connection(tmp_path):
    setup = Setup(tmp_path)
    setup.configure(target())

    async def body(app):
        service = app._integration_service()
        added = await service.add(
            app.config_versions.active_revision,
            {
                "id": "keller",
                "plugin": "mqtt_export",
                "connection": {"resource": "keller"},
                "settings": {"base_topic": "keller"},
                "export_selection": {"new_devices": True, "devices": {}},
            },
            {
                "id": "keller",
                "kind": "mqtt",
                "host": "127.0.0.1",
                "port": setup.broker_port,
                "adapter": "mqtt",
                "status_topic": "keller/status",
            },
        )
        assert added.ok, added
        await publish(app, 1001)
        await until_arrived(setup, app, [1001])
        status = app.export_status("influx")
        assert (status["state"], status["connected"]) == ("running", None)
        assert str(setup.db_port) in status["peer"]

        async def listed():
            _revision, items = await service.exports()
            return {item["id"]: item for item in items}

        await wait_until(lambda: app.export_status("keller")["connected"] is True, timeout=15)
        # counted once the confirmation is stored, which is after the server has the page
        await wait_until(lambda: app.export_status("influx")["counters"]["sent"] > 0, timeout=15)
        items = await listed()
        assert (items["influx"]["connection"], items["influx"]["editable"]) == (None, False)
        assert items["influx"]["counters"]["sent"] > 0
        assert items["keller"]["delivery"] is None  # it does not send from the history
        assert app.resource_instances("db") == ("influx",)
        assert app.resource_instances("nowhere") is None
        assert items["influx"]["delivery"]["peer"] == status["peer"]
        assert items["keller"]["connection"] == {
            "peer": f"127.0.0.1:{setup.broker_port}",
            "connected": True,
        }

    setup.run(body)


def test_the_wizard_offers_the_influx_target_with_its_form(tmp_path):
    setup = Setup(tmp_path)
    setup.configure()

    async def body(app):
        service = SetupService(
            candidates=app.plugins.candidates,
            ports=list,
            settings=lambda: app.settings,
            clock=app.clock,
            platform=app.platform,
            translator=app.translator,
            listening=lambda: False,
            own_ports=set,
            broker=lambda name, wanted: None,
        )
        offered = {p["id"]: p for p in service.plugins("de", kind="export")}
        assert "mqtt_export" in offered
        influx = offered["influxdb_export"]
        assert influx["setup"]["attachment"]["kinds"] == ["server"]
        assert [step["title"] for step in influx["form"]] == ["InfluxDB", "Erweitert"]

    setup.run(body)


def test_a_value_deselected_during_an_outage_never_arrives(tmp_path):
    setup = Setup(tmp_path)
    setup.configure(target())

    async def body(app):
        await publish(app, 1001)
        await until_arrived(setup, app, [1001])
        await setup.server.stop()
        await publish(app, 1002)
        await until_stored(app, value=1002)
        await wait_until(lambda: shown(app)["state"] == "unreachable", timeout=15)
        app.live_hooks().set_export_selection(
            "influx",
            ExportSelection.from_entry({"new_devices": True, "devices": {CALC: ["both"]}}),
        )
        before = len(setup.server.accepted)
        await setup.server.start()
        await publish(app, 2002, SUM)  # still chosen: it shows that the target sends again
        await wait_until(lambda: len(setup.server.accepted) > before, timeout=15)
        await asyncio.sleep(1.5)
        assert setup.server.values(name_of(app)) == [1001]

    setup.run(body)


def test_two_targets_on_one_resource_keep_their_own_position(tmp_path):
    setup = Setup(tmp_path)
    setup.configure(
        target("refused", address="a", settings="version: 1, database: a"),
        target("working", address="b", settings="version: 1, database: b"),
    )
    setup.server.respond = lambda r: Reply(401) if r.query["db"] == "a" else Reply()

    async def body(app):
        await publish(app, 1001)
        await until_arrived(setup, app, [1001])
        await wait_until(lambda: shown(app, "refused")["state"] == "login_refused", timeout=15)
        assert {r.query["db"] for r in setup.server.accepted} == {"b"}
        # the server has a page before the platform has stored its confirmation
        deadline = time.monotonic() + 15
        while True:
            positions = dict(await stored_targets(app))
            if positions["working"] > positions["refused"] or time.monotonic() > deadline:
                break
            await asyncio.sleep(0.05)
        assert positions["working"] > positions["refused"]

    setup.run(body)


def test_a_login_in_the_resource_sends_nothing(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    setup = Setup(tmp_path)
    setup.configure(target(), resource=f", username: u, password: {PASSWORD}")

    async def body(app):
        await wait_until(lambda: shown(app).get("state") == "resource_credentials", timeout=15)
        await asyncio.sleep(1)
        assert setup.server.requests == []
        assert app.export_status("influx")["state"] == "running"
        # nothing fails in the plugin or its host (the resource may log that it is not
        # reachable yet)
        assert not [
            r
            for r in caplog.records
            if r.levelno >= logging.ERROR and r.name != "confluxius.core.resources"
        ]

    setup.run(body)
    assert PASSWORD not in caplog.text


@pytest.mark.parametrize(
    ("settings", "secret", "header"),
    [
        (
            "version: 1, database: db, username: u, password: !secret influx",
            PASSWORD,
            "Basic dTpodW50ZXIyLWdlaGVpbQ==",
        ),
        ("version: 2, org: o, bucket: b, token: !secret influx", TOKEN, f"Token {TOKEN}"),
    ],
    ids=["password", "token"],
)
def test_no_secret_in_log_status_or_api(tmp_path, caplog, settings, secret, header):
    caplog.set_level(logging.DEBUG)
    setup = Setup(tmp_path)
    (setup.platform.config_dir / "secrets.yaml").write_text(
        f"influx: {json.dumps(secret)}\n", encoding="utf-8"
    )
    setup.configure(target(settings=settings))
    answers = [Reply(401, b'{"error":"authorization failed"}')]
    setup.server.respond = lambda _request: answers.pop() if answers else Reply()
    told = []

    async def body(app):
        await publish(app, 1001)
        await until_arrived(setup, app, [1001])
        # the secret itself went out as it is
        assert setup.server.accepted[-1].headers["authorization"] == header
        _revision, items = await app._integration_service().exports()
        told.append(json.dumps(items))
        told.append(json.dumps(app.export_status("influx")))
        told.append(json.dumps(shown(app)))
        told.append(repr(app.plugins.facts.status()))
        for revision in range(1, (app.config_versions.active_revision or 0) + 1):
            told.append(repr(await app.config_versions.get(revision)))
        told.append(repr(list(app.log_ring.records())))

    setup.run(body)

    everything = "".join(told) + caplog.text
    for forbidden in (secret, header.split()[1]):
        assert forbidden not in everything


# --- the connection test with the running platform ----------------------------------------------


def test_the_probe_names_the_typed_host_and_stays_out_of_the_platform_resources(tmp_path):
    setup = Setup(tmp_path)
    setup.configure()
    setup.server.respond = lambda _request: Reply(headers=(("X-Influxdb-Version", "1.8.10"),))

    async def body(app):
        plugin = next(
            c.plugin_class
            for c in app.plugins.candidates()
            if c.manifest is not None and c.manifest.id == "influxdb_export"
        )
        wanted, _ = validate(plugin.settings_schema, {"version": 1, "database": "db"})
        before = list(app.resources.info())
        # the same address and port as the platform's own resource "db"
        async with app._connections.probe_server(
            "http", "127.0.0.1", setup.db_port, "influx.lan"
        ) as probe:
            assert await plugin.check_target(wanted, probe) is None
            assert [r.id for r in app.resources.info()] == [r.id for r in before]
        request = setup.server.requests[-1]
        assert request.headers["host"] == f"influx.lan:{setup.db_port}"
        assert (request.path, request.lines) == ("/write", (b"",))
        await setup.server.stop()
        async with app._connections.probe_server(
            "http", "127.0.0.1", setup.db_port, "influx.lan"
        ) as probe:
            assert await plugin.check_target(wanted, probe) == "unreachable"

    setup.run(body)


def test_without_the_http_adapter_there_is_no_probe(tmp_path):
    setup = Setup(tmp_path)
    setup.configure()

    async def body(app):
        kept = app.adapters.pop("http")
        try:
            with pytest.raises(ToolError) as caught:
                async with app._connections.probe_server("http", "127.0.0.1", 1, "x"):
                    raise AssertionError("opened")
            assert caught.value.code == "setup_unavailable"
        finally:
            app.adapters["http"] = kept

    setup.run(body)


# --- targets added through the platform, as the interface does it --------------------------------


def without_the_db_resource(setup):
    """The targets get their connection from the platform: none for them in the YAML file."""
    setup.configure()
    path = setup.platform.config_dir / "confluxius.yaml"
    kept = [
        line
        for line in path.read_text(encoding="utf-8").splitlines(keepends=True)
        if not line.startswith("  - {id: db, ")
    ]
    path.write_text("".join(kept), encoding="utf-8")


async def add_target(app, setup, instance, device, database):
    service = app._integration_service()
    result = await service.add(
        app.config_versions.active_revision,
        {
            "id": instance,
            "plugin": "influxdb_export",
            "title": instance,
            "connection": {"resource": f"{instance}_server"},
            "settings": {"version": 1, "database": database},
            "export_selection": {"new_devices": False, "devices": {device: "all"}},
        },
        {
            "id": f"{instance}_server",
            "kind": "http",
            "host": "127.0.0.1",
            "port": setup.db_port,
        },
    )
    assert result.ok, result
    return result


def arrived_in(setup, database, entity):
    found = []
    for request in setup.server.accepted:
        if request.query.get("db") == database:
            for line in request.lines:
                if f"entity={entity},".encode() in line or f"entity={entity} ".encode() in line:
                    found.append(
                        int(float(line.split(b" value=")[1].split(b" ")[0].split(b",")[0]))
                    )
    return found


def sent_to(setup, database, entity):
    """(value, time in ms) of every line of one value that the server took for a database."""
    return [
        (
            int(float(line.split(b" value=")[1].split(b" ")[0].split(b",")[0])),
            int(line.rsplit(b" ", 1)[1]),
        )
        for request in setup.server.accepted
        if request.query.get("db") == database
        for line in request.lines
        if f"entity={entity},".encode() in line or f"entity={entity} ".encode() in line
    ]


def now_ms():
    return time.time_ns() // 1_000_000


def test_a_target_added_through_the_api_sends_only_what_was_selected(tmp_path):
    setup = Setup(tmp_path)
    without_the_db_resource(setup)

    async def body(app):
        await publish(app, 1000)
        await until_stored(app, value=1000)
        entity = name_of(app)
        device = app.registry.entity(EXTRA).device_uid
        assert setup.server.requests == []

        await add_target(app, setup, "influx", device, "db")
        await publish(app, 1001)
        await wait_until(lambda: arrived_in(setup, "db", entity) == [1001], timeout=15)

        selected = {e.entity_id for e in app.registry.entities() if e.device_uid == device}
        others = {e.entity_id for e in app.registry.entities()} - selected
        assert others, "the setup needs a second device"
        sent = b"\n".join(line for r in setup.server.requests for line in r.lines)
        assert not [name for name in others if f"entity={name},".encode() in sent]

    setup.run(body)


def test_two_targets_added_through_the_api_send_independently_and_survive_a_restart(tmp_path):
    setup = Setup(tmp_path)
    without_the_db_resource(setup)
    moments = {}

    async def first(app):
        entity = name_of(app)
        device = app.registry.entity(EXTRA).device_uid
        await add_target(app, setup, "eins", device, "db1")
        await publish(app, 1001)
        await wait_until(lambda: arrived_in(setup, "db1", entity) == [1001], timeout=15)

        moments["zwei"] = now_ms()
        await add_target(app, setup, "zwei", device, "db2")
        assert [r.id for r in app.resources.info() if r.id.endswith("_server")] == ["eins_server"]
        await publish(app, 1002)
        await wait_until(lambda: arrived_in(setup, "db1", entity) == [1001, 1002], timeout=15)
        await wait_until(lambda: arrived_in(setup, "db2", entity) == [1002], timeout=15)
        await until_confirmed(app, "eins", "zwei")  # else the restart sends the page again

    async def second(app):
        entity = name_of(app)
        await publish(app, 1003)
        await wait_until(lambda: 1003 in arrived_in(setup, "db1", entity), timeout=15)
        await wait_until(lambda: 1003 in arrived_in(setup, "db2", entity), timeout=15)
        first_run = [(v, at) for v, at in sent_to(setup, "db2", entity) if at < moments["restart"]]
        assert [v for v, _at in first_run] == [1002]
        # after the restart the computed value is reported anew, from the simulated source;
        # both targets get it, recorded after the restart: it is not an old row
        for database in ("db1", "db2"):
            after = [
                (v, at) for v, at in sent_to(setup, database, entity) if at >= moments["restart"]
            ]
            assert [v for v, _at in after] == [20, 1003], (database, after)
        assert all(at >= moments["zwei"] for _v, at in sent_to(setup, "db2", entity))

    setup.run(first)
    moments["restart"] = now_ms()
    setup.run(second)


def test_a_server_with_a_connection_in_the_yaml_file_is_busy(tmp_path):
    setup = Setup(tmp_path)
    setup.configure()  # holds the resource "db" at the server

    async def body(app):
        device = app.registry.entity(EXTRA).device_uid
        with pytest.raises(AssertionError, match="resource_busy"):
            await add_target(app, setup, "influx", device, "db")

    setup.run(body)


def test_the_exports_list_tells_state_backlog_and_never_recorded(tmp_path):
    setup = Setup(tmp_path)
    setup.configure(target())
    path = setup.platform.config_dir / "confluxius.yaml"
    text = path.read_text(encoding="utf-8")
    rule = "      - {match: {entities: ['*']}, strategy: every}\n"
    assert rule in text

    async def delivery(app):
        _revision, items = await app._integration_service().exports()
        return next(item for item in items if item["id"] == "influx")["delivery"]

    async def first(app):
        await publish(app, 1001)
        await until_arrived(setup, app, [1001])
        await wait_until(lambda: shown(app)["state"] == "ok", timeout=15)
        found = await delivery(app)
        assert (found["state"], found["cause"], found["backlog_age_seconds"], found["gap"]) == (
            "ok",
            "",
            None,
            None,
        )
        assert found["last_success"] is not None
        assert (found["never_recorded"], found["never_recorded_total"]) == ([], 0)

        await setup.server.stop()
        await publish(app, 1002)
        await until_stored(app, value=1002)
        await wait_until(lambda: shown(app)["state"] == "unreachable", timeout=15)
        await asyncio.sleep(1.1)
        found = await delivery(app)
        assert found["state"] == "unreachable" and found["backlog_age_seconds"] > 0

        await setup.server.start()
        await until_arrived(setup, app, [1001, 1002])
        await wait_until(lambda: shown(app)["backlog_since"] is None, timeout=15)
        assert (await delivery(app))["backlog_age_seconds"] is None
        entity = name_of(app)
        path.write_text(
            text.replace(
                rule, f"      - {{match: {{entities: ['{entity}']}}, strategy: never}}\n" + rule
            ),
            encoding="utf-8",
        )

    async def second(app):
        found = await delivery(app)
        assert found["never_recorded"] == [
            {"uid": EXTRA, "name": found["never_recorded"][0]["name"]}
        ]
        assert found["never_recorded"][0]["name"] and found["never_recorded_total"] == 1

    setup.run(first)
    setup.run(second)


NOT_RUNNING = {
    "state": None,
    "cause": "",
    "last_success": None,
    "backlog_age_seconds": None,
    "gap": None,
    "peer": "",
    "never_recorded": [],
    "never_recorded_total": 0,
}


def test_a_target_that_waits_for_the_restart_says_nothing_but_is_told_apart(tmp_path):
    setup = Setup(tmp_path)
    setup.configure(target())

    async def body(app):
        assert app.export_delivery("later", "influxdb_export") == NOT_RUNNING

    setup.run(body)


def test_a_target_that_does_not_read_the_history_has_no_delivery(tmp_path):
    setup = Setup(tmp_path)
    setup.configure(target())

    async def body(app):
        assert app.export_delivery("later", "mqtt_export") is None
        assert app.export_delivery("later", "nowhere") is None
        assert app.export_delivery("influx", "mqtt_export") is None

    setup.run(body)


def test_a_running_instance_of_another_plugin_lends_nothing(tmp_path):
    setup = Setup(tmp_path)
    setup.configure(target())

    async def body(app):
        await publish(app, 1001)
        await until_arrived(setup, app, [1001])
        # the state and the counter follow the stored confirmation
        await wait_until(
            lambda: (
                app.export_delivery("influx", "influxdb_export")["state"] == "ok"
                and app.export_status("influx", "influxdb_export")["counters"]["sent"] > 0
            ),
            timeout=15,
        )
        # as if the version waiting for the restart had this plugin under the id of another
        running = app.integration_entries["influx"]
        app.integration_entries["influx"] = {**running, "plugin": "meter"}
        try:
            assert app.export_delivery("influx", "influxdb_export") == NOT_RUNNING
            # neither its counters nor its connection stand for the asked target
            assert app.export_status("influx", "influxdb_export") == {
                "state": None,
                "counters": {},
                "peer": "",
                "connected": None,
            }
        finally:
            app.integration_entries["influx"] = running
        assert app.export_delivery("influx", "influxdb_export")["state"] == "ok"
        assert app.export_status("influx", "influxdb_export")["counters"]["sent"] > 0

    setup.run(body)
