"""History export positions with the running platform: a test plugin that writes what it
gets into a file and then confirms it, next to a simulated device as the source."""

import asyncio
import json
import logging
import shutil

import pytest
from net import free_port, wait_until
from plugin_factory import make_plugin
from test_app import RecordingPlatform
from test_awattar_end_to_end import price_body
from test_computed_end_to_end import SOURCE, SUM, computed_line, doubled, entry, valid
from test_plugin_context import discovery

from confluxius.app import App
from confluxius.config.versions import ActiveSource
from confluxius.core.events import Event
from confluxius.core.export_selection import ExportSelection
from confluxius.core.registry import device_uid, entity_uid
from confluxius.platform_connections import PlatformConnections
from confluxius.simulator.http import HttpDevice
from confluxius.simulator.mqtt import MqttBroker

CALC = device_uid("computed", "calc")
EXTRA = entity_uid("computed", "calc", "extra")
VALUES = computed_line(entry(), doubled())

# `run` copies every batch into a file, one line per row, and then confirms it
SINK_BODY = """
import json
from pathlib import Path

from confluxius.plugin_api import Attachment, Field, Setup


async def _copy(plugin):
    context = plugin.context
    feed = context.history_feed()
    out = Path(context.settings["out"])
    with out.open("a", encoding="utf-8") as stream:
        stream.write(json.dumps({"feed": feed is not None}) + "\\n")
    while feed is not None:
        batch = await feed.read()
        with out.open("a", encoding="utf-8") as stream:
            for row in batch.rows:
                found = [row.entity.entity_uid, str(row.value), row.ts_ms]
                stream.write(json.dumps({"row": found}) + "\\n")
        await feed.commit(batch)
        if not batch.more:
            await context.sleep(0.05)
"""

SINK_METHODS = """
    # as a target of the platform needs it: only broker targets can be added there today
    wizard = Setup(
        Attachment(kinds=("broker",), adapter="mqtt", default_port=1883, auth=True),
        steps=("connection", "test", "name"),
    )
    settings_schema = Field(
        kind="object",
        fields={
            "out": Field(kind="string", required=True),
            "base_topic": Field(kind="string", default="sink"),
        },
    )

    async def setup(self, context):
        self.context = context

    async def run(self):
        await _copy(self)
"""


def make_sink(root, plugin_id="sink", **manifest):
    directory = make_plugin(
        root,
        plugin_id,
        "export",
        body=SINK_BODY,
        manifest_changes={"reads_history": True, **manifest},
    )
    source = (directory / "plugin.py").read_text(encoding="utf-8")
    head, _setup = source.split("    async def setup(self, context):")
    (directory / "plugin.py").write_text(head + SINK_METHODS.lstrip("\n"), encoding="utf-8")


class Setup:
    """One configuration directory for as many runs of the platform as a test wants."""

    def __init__(self, tmp_path):
        self.platform = RecordingPlatform(tmp_path)
        self.plugins = tmp_path / "extra_plugins"
        self.plugins.mkdir()
        self.out = tmp_path / "received.jsonl"
        self.http_port = free_port()
        make_sink(self.plugins)

    def configure(self, *targets, history=True):
        resources = (
            f"  - {{id: boerse, kind: http, host: 127.0.0.1, port: {self.http_port},"
            " adapter: http}\n"
        )
        (self.platform.config_dir / "confluxius.yaml").write_text(
            f"plugins:\n  search_paths: [{json.dumps(str(self.plugins))}]\n"
            "storage:\n  history:\n"
            f"    enabled: {'true' if history else 'false'}\n"
            "    bundle_seconds: 1\n"
            "    rules:\n      - {match: {entities: ['*']}, strategy: every}\n"
            f"resources:\n{resources}"
            f"integrations:\n{SOURCE}{VALUES}{''.join(targets)}",
            encoding="utf-8",
        )

    def target(self, plugin="sink", instance="out", enabled=True, selection=None, connection=None):
        entry_ = {
            "id": instance,
            "plugin": plugin,
            "enabled": enabled,
            "settings": {"out": str(self.out)},
        }
        if selection is not None:
            entry_["export_selection"] = selection
        if connection is not None:
            entry_["connection"] = connection
        return f"  - {json.dumps(entry_)}\n"

    def lines(self):
        if not self.out.exists():
            return []
        return [json.loads(x) for x in self.out.read_text(encoding="utf-8").splitlines()]

    def rows(self, uid=None):
        found = [line["row"] for line in self.lines() if "row" in line]
        return [tuple(r) for r in found if uid is None or r[0] == uid]

    def run(self, body):
        async def scenario():
            broker = MqttBroker()
            self.broker_port = await broker.start("127.0.0.1", 0)
            device = HttpDevice(routes={"/v1/marketdata": price_body()})
            server = await device.serve("127.0.0.1", self.http_port)
            # no web interface: its fixed port is taken when another test or an instance runs
            app = App(self.platform, start_web=False)
            events = app.bus.subscribe(Event, name="test")
            task = asyncio.create_task(app.run())
            try:
                await asyncio.wait_for(events.get(), 60)
                await wait_until(lambda: valid(app, SUM, "21"), timeout=15)
                return await body(app)
            finally:
                app.request_stop()
                assert await asyncio.wait_for(task, 60) == 0
                server.close()
                await server.wait_closed()
                await broker.close()

        return asyncio.run(scenario())


async def publish(app, value, uid=EXTRA):
    """A value of the test's own, easy to tell from what the plugins publish."""
    app.states.update(uid, value_of(value))
    await asyncio.sleep(0.01)


def value_of(value):
    from decimal import Decimal

    return Decimal(value)


def values(setup, uid=EXTRA):
    """The values of the test's own that arrived, in order."""
    return [int(r[1]) for r in setup.rows(uid) if r[1].isdigit() and int(r[1]) >= 1000]


async def until_values(setup, expected):
    await wait_until(lambda: values(setup) == expected, timeout=15)


async def until_confirmed(app, *targets, timeout=60):
    """Until the platform has stored that the targets have everything recorded up to now. A
    receiver has a page before that, and a target stopped in between gets it again."""
    end = await app.database.call(
        lambda c: c.execute("SELECT MAX(seq) FROM raw_history").fetchone()[0]
    )
    deadline = asyncio.get_running_loop().time() + timeout
    while True:
        positions = dict(await stored_targets(app))
        if all(positions.get(target, -1) >= end for target in targets):
            return
        assert asyncio.get_running_loop().time() < deadline, (end, positions)
        await asyncio.sleep(0.05)


async def until_stored(app, uid=EXTRA, value=None):
    async def stored():
        found = await app.history_store.read(uid, 0, 2**62, 100_000)
        return found is not None and any(p.value == value_of(value) for p in found.points)

    for _ in range(1200):
        if await stored():
            return
        await asyncio.sleep(0.05)
    raise AssertionError("the value never reached the history")


def test_a_history_target_gets_new_values_and_resumes_after_a_restart(tmp_path):
    setup = Setup(tmp_path)
    setup.configure(setup.target())

    async def first(app):
        await publish(app, 1001)
        await until_values(setup, [1001])
        await until_confirmed(app, "out")
        await publish(app, 1002)  # may only be written by the bundle at the stop

    async def second(app):
        await publish(app, 1003)
        await until_values(setup, [1001, 1002, 1003])
        await asyncio.sleep(0.5)

    setup.run(first)
    setup.run(second)

    assert values(setup) == [1001, 1002, 1003]
    assert len(setup.rows()) == len(set(setup.rows()))  # nothing confirmed came twice


def test_a_new_target_gets_nothing_recorded_before(tmp_path):
    setup = Setup(tmp_path)
    setup.configure()

    async def before(app):
        await publish(app, 1001)
        await until_stored(app, value=1001)

    async def after(app):
        await publish(app, 1002)
        await until_values(setup, [1002])

    setup.run(before)
    setup.configure(setup.target())
    setup.run(after)

    assert values(setup) == [1002]


def test_a_disabled_target_keeps_its_position(tmp_path):
    setup = Setup(tmp_path)

    async def nothing(app):
        await asyncio.sleep(0.1)

    async def while_off(app):
        await publish(app, 1001)
        await until_stored(app, value=1001)

    async def on_again(app):
        await until_values(setup, [1001])

    setup.configure(setup.target())
    setup.run(nothing)
    setup.configure(setup.target(enabled=False))
    setup.run(while_off)
    setup.configure(setup.target())
    setup.run(on_again)


def test_a_target_whose_plugin_is_missing_keeps_its_position(tmp_path):
    setup = Setup(tmp_path)
    setup.configure(setup.target())

    async def nothing(app):
        await asyncio.sleep(0.1)

    async def without_plugin(app):
        await publish(app, 1001)
        await until_stored(app, value=1001)

    async def back(app):
        await until_values(setup, [1001])

    setup.run(nothing)
    (setup.plugins / "sink").rename(tmp_path / "away")
    setup.run(without_plugin)
    (tmp_path / "away").rename(setup.plugins / "sink")
    setup.run(back)


def _starts_again(setup, between_lines):
    """One run with the target, one with `between_lines` instead (1001 is recorded), then
    the target again: it must not get 1001."""

    async def nothing(app):
        await asyncio.sleep(0.1)

    async def between(app):
        await publish(app, 1001)
        await until_stored(app, value=1001)

    async def back(app):
        await publish(app, 1002)
        await until_values(setup, [1002])
        await asyncio.sleep(0.5)

    setup.configure(setup.target())
    setup.run(nothing)
    setup.configure(*between_lines)
    setup.run(between)
    setup.out.unlink(missing_ok=True)
    setup.configure(setup.target())
    setup.run(back)
    assert values(setup) == [1002]


def test_a_target_removed_from_the_file_starts_again(tmp_path):
    _starts_again(Setup(tmp_path), ())


def test_another_plugin_under_the_same_id_starts_again(tmp_path):
    setup = Setup(tmp_path)
    make_sink(setup.plugins, "other_sink")
    _starts_again(setup, (setup.target(plugin="other_sink"),))


def test_a_configuration_from_a_backup_forgets_no_target(tmp_path, monkeypatch):
    setup = Setup(tmp_path)
    setup.configure(setup.target())
    original = App.read_config

    def from_backup(self, **kwargs):
        result = original(self, **kwargs)
        self._active_source = ActiveSource(None, "backup", None)
        self.log_active_source = lambda: None
        return result

    async def nothing(app):
        await asyncio.sleep(0.1)

    async def without_target(app):
        await publish(app, 1001)
        await until_stored(app, value=1001)

    async def back(app):
        await until_values(setup, [1001])

    setup.run(nothing)
    setup.configure()
    monkeypatch.setattr(App, "read_config", from_backup)
    setup.run(without_target)
    monkeypatch.setattr(App, "read_config", original)
    setup.configure(setup.target())
    setup.run(back)


def test_without_history_the_plugin_gets_no_feed(tmp_path):
    setup = Setup(tmp_path)
    setup.configure(setup.target(), history=False)

    async def body(app):
        await wait_until(lambda: setup.lines() != [], timeout=15)
        assert app.history_exports is None

    setup.run(body)

    assert setup.lines() == [{"feed": False}]


def test_a_failing_start_of_the_positions_leaves_the_platform_running(
    tmp_path, monkeypatch, caplog
):
    from confluxius.storage.history_export import HistoryExports

    def broken(self, *args):
        raise ValueError("with a secret in it")

    monkeypatch.setattr(HistoryExports, "configure", broken)
    setup = Setup(tmp_path)
    setup.configure(setup.target())

    async def body(app):
        await wait_until(lambda: setup.lines() != [], timeout=15)
        assert app.mode.value == "normal"
        assert app.history_exports is None

    setup.run(body)

    assert setup.lines() == [{"feed": False}]
    messages = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert any("history export" in m and "ValueError" in m for m in messages)
    assert not any("secret" in m for m in messages)


async def add_through_the_platform(app, setup, instance="out"):
    resource = {"id": f"{instance}_broker", "kind": "mqtt", "host": "127.0.0.1"}
    result = await app._integration_service().add(
        app.config_versions.active_revision,
        {
            "id": instance,
            "plugin": "sink",
            "connection": {"resource": f"{instance}_broker"},
            "settings": {"out": str(setup.out)},
            "export_selection": {"new_devices": True, "devices": {}},
        },
        {**resource, "port": setup.broker_port},
    )
    assert result.ok, result


async def stored_targets(app):
    return await app.database.call(
        lambda c: c.execute("SELECT target, position FROM export_targets").fetchall()
    )


def test_all_values_of_a_removed_device_count_as_removed(tmp_path):
    """Also one the device had stopped reporting before: the user removed the device."""
    app = App(RecordingPlatform(tmp_path))
    app.registry.add_device("sim", "A", name="A")
    uid = device_uid("sim", "A")
    app.registry.sync_entities(uid, discovery("A", ("energy", "power")).entities)
    app.registry.sync_entities(uid, discovery("A", ("energy",)).entities)  # power: silent
    removed = []

    class Positions:
        def entities_removed(self, entity_uids):
            assert all(app.registry.entity(u).orphaned for u in entity_uids)
            removed.extend(entity_uids)

    app.history_exports = Positions()

    app.orphan_devices((uid,))

    assert sorted(removed) == [entity_uid("sim", "A", p) for p in ("energy", "power")]


def test_a_removed_device_leaves_the_backlog(tmp_path):
    setup = Setup(tmp_path)
    setup.configure()

    async def body(app):
        service = app._integration_service()
        added = await service.add(
            app.config_versions.active_revision,
            {
                "id": "more",
                "plugin": "computed",
                "settings": {"values": [entry("mine", "a", "Eigen", a=SUM)]},
            },
            None,
        )
        assert added.ok, added
        mine = entity_uid("computed", "more", "mine")
        await wait_until(lambda: app.states.get(mine) is not None, timeout=15)
        await add_through_the_platform(app, setup)
        await wait_until(lambda: setup.lines() != [], timeout=15)
        # the target stands still, so that a backlog of both values collects
        hooks = app.live_hooks()
        await hooks.stop(None, "out")
        await publish(app, 1001, mine)
        await publish(app, 1002)
        await until_stored(app, uid=mine, value=1001)
        await until_stored(app, value=1002)
        removed = await service.remove(app.config_versions.active_revision, "more")
        assert removed.ok, removed
        await hooks.start(None, "out")
        await until_values(setup, [1002])
        await asyncio.sleep(0.5)
        assert values(setup, mine) == []

    setup.run(body)


def test_a_live_selection_change_reaches_the_history_feed(tmp_path):
    setup = Setup(tmp_path)
    setup.configure()

    async def body(app):
        await add_through_the_platform(app, setup)
        await publish(app, 1001)
        await until_values(setup, [1001])
        app.live_hooks().set_export_selection(
            "out", ExportSelection.from_entry({"new_devices": False, "devices": {CALC: "none"}})
        )
        await publish(app, 1002)
        await until_stored(app, value=1002)
        await asyncio.sleep(0.5)
        app.live_hooks().set_export_selection("out", None)
        await publish(app, 1003)
        await until_values(setup, [1001, 1003])

    setup.run(body)


def test_removing_a_target_forgets_its_position_but_changing_it_does_not(tmp_path):
    setup = Setup(tmp_path)
    setup.configure()

    async def body(app):
        service = app._integration_service()
        await add_through_the_platform(app, setup)
        await publish(app, 1001)
        await until_values(setup, [1001])
        await until_confirmed(app, "out")
        hooks = app.live_hooks()  # a change of a target stops and starts its instance
        await hooks.stop(None, "out")
        await publish(app, 1002)
        await until_stored(app, value=1002)
        await hooks.start(None, "out")
        await until_values(setup, [1001, 1002])
        gone = await service.remove(app.config_versions.active_revision, "out")
        assert gone.ok, gone
        assert await stored_targets(app) == []

    setup.run(body)


def test_a_deselection_made_while_the_plugin_is_missing_counts(tmp_path):
    setup = Setup(tmp_path)
    everything = {"new_devices": True, "devices": {}}
    without = {"new_devices": True, "devices": {CALC: "none"}}

    async def nothing(app):
        await asyncio.sleep(0.1)

    async def missing(app):
        await publish(app, 1001)
        await until_stored(app, value=1001)

    async def back(app):
        await publish(app, 1002)
        await until_values(setup, [1002])
        await asyncio.sleep(0.5)

    setup.configure(setup.target(selection=everything))
    setup.run(nothing)
    (setup.plugins / "sink").rename(tmp_path / "away")
    setup.configure(setup.target(selection=without))
    setup.run(missing)
    (tmp_path / "away").rename(setup.plugins / "sink")
    setup.configure(setup.target(selection=everything))
    setup.run(back)

    assert values(setup) == [1002]


def _timings(setup, monkeypatch):
    """The response timeout of the connection each instance got."""
    found = {}
    original = PlatformConnections.connection_for

    def noting(app, entry, known):
        connection = original(app, entry, known)
        found[entry["id"]] = None if connection is None else connection.response_timeout
        return connection

    monkeypatch.setattr(PlatformConnections, "connection_for", noting)
    return found


@pytest.mark.parametrize(("own", "expected"), [(None, 15.0), (2.5, 2.5)])
def test_a_history_target_waits_longer_for_an_answer(tmp_path, monkeypatch, own, expected):
    setup = Setup(tmp_path)
    shutil.rmtree(setup.plugins / "sink")
    make_sink(setup.plugins, adapters=["http"])
    connection = {"resource": "boerse", "address": "sink"}
    if own is not None:
        connection["response_timeout_seconds"] = own
    found = _timings(setup, monkeypatch)
    setup.configure(setup.target(connection=connection))

    async def nothing(app):
        await asyncio.sleep(0.05)

    setup.run(nothing)

    assert found["out"] == expected


def test_another_plugin_keeps_the_timeout_of_its_resource(tmp_path, monkeypatch):
    setup = Setup(tmp_path)
    found = _timings(setup, monkeypatch)
    setup.configure(setup.target())

    async def nothing(app):
        await asyncio.sleep(0.05)

    setup.run(nothing)

    others = {name: value for name, value in found.items() if value is not None}
    assert others == {} and len(found) >= 2
