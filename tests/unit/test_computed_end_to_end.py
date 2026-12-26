"""Computed values end to end: a real platform with aWATTar as the source of the values, the
bundled plugin `computed` and both MQTT exporters."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from net import free_port, wait_until
from test_app import RecordingPlatform
from test_awattar_end_to_end import price_body

from confluxius.app import App
from confluxius.core.events import Event, StateChanged
from confluxius.core.registry import entity_uid
from confluxius.core.tool_errors import ToolError
from confluxius.plugin_api import Quality
from confluxius.simulator.http import HttpDevice
from confluxius.simulator.mqtt import MqttBroker
from confluxius.status import AppStatus
from confluxius.web.serialize import entity_json

NOW = entity_uid("awattar", "prices", "price_now")  # 10 ct/kWh in `price_body`
NEXT = entity_uid("awattar", "prices", "price_next")  # 11 ct/kWh
SUM = entity_uid("computed", "calc", "both")
SOURCE = "  - {id: strom, plugin: awattar, connection: {resource: boerse}}\n"


def entry(key="both", formula="a + b", name="Beide Preise", **inputs):
    inputs = inputs or {"a": NOW, "b": NEXT}
    return {
        "key": key,
        "name": name,
        "measurement_class": "price",
        "unit": "ct/kWh",
        "formula": formula,
        "inputs": [{"name": n, "source": s} for n, s in inputs.items()],
    }


def computed_line(*entries, instance="calc"):
    settings = json.dumps({"values": list(entries)})  # JSON is YAML
    return f"  - {{id: {instance}, plugin: computed, settings: {settings}}}\n"


def write_config(platform, http_port, *lines, mqtt_port=None):
    resources = (
        f"  - {{id: boerse, kind: http, host: 127.0.0.1, port: {http_port}, adapter: http}}\n"
    )
    if mqtt_port is not None:
        for name, base in (("plain", "confluxius"), ("ha", "confluxius/ha")):
            resources += (
                f"  - {{id: {name}, kind: mqtt, host: 127.0.0.1, port: {mqtt_port},"
                f" adapter: mqtt, status_topic: {base}/status}}\n"
            )
    (platform.config_dir / "confluxius.yaml").write_text(
        f"resources:\n{resources}integrations:\n{''.join(lines)}", encoding="utf-8"
    )


def run_platform(tmp_path, body, *lines, mqtt=False, http=True):
    """Start the platform, run `body(app, broker)`, stop it."""
    platform = RecordingPlatform(tmp_path)
    http_port, mqtt_port = free_port(), free_port() if mqtt else None
    write_config(platform, http_port, *lines, mqtt_port=mqtt_port)

    async def scenario():
        broker = server = None
        if mqtt:
            broker = MqttBroker()
            await broker.start("127.0.0.1", mqtt_port)
        if http:
            device = HttpDevice(routes={"/v1/marketdata": price_body()})
            server = await device.serve("127.0.0.1", http_port)
        app = App(platform)
        events = app.bus.subscribe(Event, name="test")
        task = asyncio.create_task(app.run())
        try:
            await asyncio.wait_for(events.get(), 60)
            await body(app, broker)
            app.request_stop()
            return await asyncio.wait_for(task, 60)
        finally:
            if not task.done():
                app.request_stop()
                await asyncio.wait_for(task, 60)
            if server is not None:
                server.close()
                await server.wait_closed()
            if broker is not None:
                await broker.close()

    assert asyncio.run(scenario()) == 0
    return platform


def valid(app, uid, value):
    state = app.states.get(uid)
    return state is not None and state.quality is Quality.VALID and state.value == Decimal(value)


def unavailable(app, uid):
    state = app.states.get(uid)
    return state is not None and state.quality is Quality.UNAVAILABLE


def status_of(app, instance):
    return next(i for i in app.plugins.facts.status() if i.instance_id == instance)


def test_a_computed_value_reaches_api_history_and_both_exports(tmp_path):
    seen = {}

    def retained(broker, topic):
        return broker.retained.get(topic, (b"", 0))[0]

    def ha_payload(broker, entity_id):
        configs = {
            topic: json.loads(payload)
            for topic, (payload, _qos) in broker.retained.items()
            if topic.startswith("homeassistant/") and payload
        }
        for config in configs.values():
            payload = retained(broker, config["state_topic"])
            if config["name"] == "Beide Preise" and payload:
                return json.loads(payload)
        return {}

    async def body(app, broker):
        await wait_until(lambda: valid(app, SUM, "21"), timeout=15)
        record = app.registry.entity(SUM)
        seen["api"] = entity_json(record, app.translator, "computed", language="de")
        seen["devices"] = sorted(d.name for d in AppStatus(app).devices())
        await wait_until(
            lambda: any(
                record.entity_id.split(".")[1] in t and p == b"21"
                for t, (p, _q) in broker.retained.items()
            ),
            timeout=15,
        )
        await wait_until(
            lambda: ha_payload(broker, record.entity_id).get("available") == "online", timeout=15
        )
        app.states.mark_unavailable(NEXT)
        await wait_until(lambda: unavailable(app, SUM), timeout=10)
        await wait_until(
            lambda: ha_payload(broker, record.entity_id).get("available") == "offline", timeout=15
        )

    platform = run_platform(
        tmp_path,
        body,
        SOURCE,
        computed_line(entry()),
        "  - {id: out, plugin: mqtt_export, connection: {resource: plain}}\n",
        "  - {id: hass, plugin: homeassistant_mqtt, connection: {resource: ha}}\n",
        mqtt=True,
    )
    assert seen["api"]["name_text"] == "Beide Preise"
    assert seen["api"]["unit"] == "ct/kWh"
    assert "Berechnete Werte" in seen["devices"]

    async def history(app, _broker):
        start = datetime.now(UTC) - timedelta(hours=1)
        result = await AppStatus(app).history(SUM, start, start + timedelta(hours=2), 100)
        seen["history"] = [point.value for point in result.points]

    write_config(platform, free_port(), SOURCE, computed_line(entry()))
    run_again(platform, history)
    assert Decimal(21) in seen["history"]


def run_again(platform, body):
    """A second run on the same data, without anything to fetch from."""

    async def scenario():
        app = App(platform)
        events = app.bus.subscribe(Event, name="test")
        task = asyncio.create_task(app.run())
        try:
            await asyncio.wait_for(events.get(), 60)
            await body(app, None)
        finally:
            app.request_stop()
            await asyncio.wait_for(task, 60)

    asyncio.run(scenario())


def test_after_a_restart_a_restored_source_does_not_count(tmp_path):
    async def first(app, _broker):
        await wait_until(lambda: valid(app, SUM, "21"), timeout=15)

    platform = run_platform(tmp_path, first, SOURCE, computed_line(entry()))
    seen = {}

    async def second(app, _broker):
        await wait_until(lambda: status_of(app, "calc").state.value == "running", timeout=15)
        await wait_until(lambda: unavailable(app, SUM), timeout=10)
        seen["source"] = app.states.get(NOW).quality

    write_config(platform, free_port(), SOURCE, computed_line(entry()))
    run_again(platform, second)
    assert seen["source"] is Quality.STALE  # restored, and not used


def test_a_cycle_and_a_faulty_value_in_the_yaml_do_not_stop_the_start(tmp_path):
    other = entity_uid("computed", "two", "y")
    seen = {}

    async def body(app, _broker):
        await wait_until(lambda: valid(app, SUM, "21"), timeout=15)
        await wait_until(
            lambda: (
                unavailable(app, entity_uid("computed", "one", "x")) and unavailable(app, other)
            ),
            timeout=10,
        )
        seen["states"] = {i.instance_id: i.state.value for i in app.plugins.facts.status()}

    run_platform(
        tmp_path,
        body,
        SOURCE,
        computed_line(entry(), entry("broken", "a +", a=NOW)),
        computed_line(entry("x", "sum(a, b)", a=other, b=NOW), instance="one"),
        computed_line(entry("y", "a", a=entity_uid("computed", "one", "x")), instance="two"),
    )
    assert seen["states"] == dict.fromkeys(("strom", "calc", "one", "two"), "running")


def test_an_instance_with_unusable_settings_fails_alone(tmp_path):
    async def body(app, _broker):
        await wait_until(lambda: valid(app, SUM, "21"), timeout=15)
        await wait_until(lambda: status_of(app, "empty").state.value == "failed", timeout=10)
        assert status_of(app, "empty").problem.code == "invalid_settings"

    run_platform(tmp_path, body, SOURCE, computed_line(entry()), computed_line(instance="empty"))


def test_removing_the_source_instance_makes_the_value_unavailable(tmp_path):
    port = free_port()

    async def body(app, _broker):
        device = HttpDevice(routes={"/v1/marketdata": price_body()})
        server = await device.serve("127.0.0.1", port)
        try:
            service = app._integration_service()
            versions = app.config_versions
            added = await service.add(
                versions.active_revision,
                {"id": "strom", "plugin": "awattar", "connection": {"resource": "live"}},
                {
                    "id": "live",
                    "kind": "http",
                    "host": "127.0.0.1",
                    "port": port,
                    "adapter": "http",
                },
            )
            assert added.ok, added
            await wait_until(lambda: valid(app, SUM, "21"), timeout=15)
            removed = await service.remove(versions.active_revision, "strom")
            assert removed.ok, removed
            await wait_until(lambda: unavailable(app, SUM), timeout=10)
        finally:
            server.close()
            await server.wait_closed()

    run_platform(tmp_path, body, computed_line(entry()), http=False)


def test_a_stopped_platform_leaves_no_computed_value_valid(tmp_path):
    kept = {}

    async def body(app, _broker):
        await wait_until(lambda: valid(app, SUM, "21"), timeout=15)
        kept["states"] = app.states

    run_platform(tmp_path, body, SOURCE, computed_line(entry()))
    assert kept["states"].get(SUM).quality is Quality.UNAVAILABLE


def test_adding_changing_and_removing_a_computed_instance_works_live(tmp_path):
    added = entity_uid("computed", "live", "both")
    extra = entity_uid("computed", "live", "extra")

    async def body(app, _broker):
        await wait_until(lambda: valid(app, NOW, "10"), timeout=15)
        service = app._integration_service()
        versions = app.config_versions

        result = await service.add(
            versions.active_revision,
            {"id": "live", "plugin": "computed", "settings": {"values": [entry()]}},
            None,
        )
        assert result.ok, result
        await wait_until(lambda: valid(app, added, "21"), timeout=10)
        entity_id = app.registry.entity(added).entity_id

        changed = await service.update(
            versions.active_revision,
            "live",
            {"settings": {"values": [entry(formula="b - a"), entry("extra", "a * 2", a=NOW)]}},
        )
        assert changed.ok, changed
        await wait_until(lambda: valid(app, added, "1") and valid(app, extra, "20"), timeout=10)
        assert app.registry.entity(added).entity_id == entity_id

        changed = await service.update(
            versions.active_revision, "live", {"settings": {"values": [entry()]}}
        )
        assert changed.ok, changed
        await wait_until(lambda: valid(app, added, "21"), timeout=10)
        assert not app.registry.entity(extra).active
        assert unavailable(app, extra)

        removed = await service.remove(versions.active_revision, "live")
        assert removed.ok, removed
        assert unavailable(app, added)
        assert not app.registry.entity(added).active

    run_platform(tmp_path, body, SOURCE)


async def add_live(app, *entries, instance="live"):
    return await app._integration_service().add(
        app.config_versions.active_revision,
        {"id": instance, "plugin": "computed", "settings": {"values": list(entries)}},
        None,
    )


async def change_live(app, *entries, instance="live"):
    return await app._integration_service().update(
        app.config_versions.active_revision, instance, {"settings": {"values": list(entries)}}
    )


def refusals(result):
    assert (result.ok, result.code) == (False, "invalid"), result
    return [(issue.code, *issue.path[3:]) for issue in result.issues]


def doubled(key="extra"):
    return entry(key, "a * 2", "Doppelt", a=NOW)


def test_a_review_changes_nothing(tmp_path):
    added = entity_uid("computed", "live", "both")

    async def body(app, _broker):
        await wait_until(lambda: valid(app, NOW, "10"), timeout=15)
        assert (await add_live(app, entry(), doubled())).ok
        await wait_until(lambda: valid(app, added, "21"), timeout=10)
        changes = app.bus.subscribe(StateChanged, name="review", maxsize=1000)
        revision = app.registry.revision
        stored = {"values": [entry(), doubled()]}

        # one value changed, one removed, one new
        draft = {"values": [entry(formula="b - a"), entry("third", "a", a=added)]}
        checked = app._reviewer().review("live", draft, stored)
        for _ in range(50):
            await asyncio.sleep(0.01)

        assert checked.previews["both"].value == Decimal(1)
        assert checked.previews["third"].value == Decimal(1)  # from the draft, not the running one
        assert checked.errors == []
        assert checked.uids["both"] == added
        assert [e for e in changes.drain() if e.state.entity_uid.startswith("computed:")] == []
        assert app.registry.revision == revision
        assert valid(app, added, "21")

    run_platform(tmp_path, body, SOURCE)


def test_a_deleted_value_cannot_come_back_under_its_key(tmp_path):
    extra = entity_uid("computed", "live", "extra")

    async def body(app, _broker):
        await wait_until(lambda: valid(app, NOW, "10"), timeout=15)
        assert (await add_live(app, entry(), doubled())).ok
        await wait_until(lambda: valid(app, extra, "20"), timeout=10)

        assert (await change_live(app, entry())).ok
        assert refusals(await change_live(app, entry(), doubled())) == [
            ("key_used", "values", 1, "key")
        ]

        service = app._integration_service()
        assert (await service.remove(app.config_versions.active_revision, "live")).ok
        assert refusals(await add_live(app, doubled())) == [("key_used", "values", 0, "key")]

    platform = run_platform(tmp_path, body, SOURCE)

    async def after_a_restart(app, _broker):
        await wait_until(lambda: app.plugins is not None, timeout=10)
        assert refusals(await add_live(app, doubled())) == [("key_used", "values", 0, "key")]
        fresh = await add_live(app, doubled("extra_2"))
        assert fresh.ok, fresh

    write_config(platform, free_port(), SOURCE)
    run_again(platform, after_a_restart)


def test_class_unit_and_behaviour_are_fixed(tmp_path):
    async def body(app, _broker):
        await wait_until(lambda: valid(app, NOW, "10"), timeout=15)
        counted = {**entry(), "measurement_class": "other", "unit": "ct/kWh"}
        assert (await add_live(app, counted)).ok
        revision = app.config_versions.active_revision
        without_unit = {k: v for k, v in counted.items() if k != "unit"}
        for changed, field in (
            ({**counted, "unit": "EUR/kWh"}, "unit"),
            (without_unit, "unit"),
            ({**counted, "measurement_class": "price"}, "measurement_class"),
            ({**counted, "value_behavior": "total_increasing"}, "value_behavior"),
        ):
            assert refusals(await change_live(app, changed)) == [("locked", "values", 0, field)]
        assert app.config_versions.active_revision == revision
        assert (await change_live(app, {**counted, "name": "Anders", "formula": "a - b"})).ok

    run_platform(tmp_path, body, SOURCE)


def test_a_faulty_draft_is_refused_with_its_place(tmp_path):
    async def body(app, _broker):
        await wait_until(lambda: valid(app, NOW, "10"), timeout=15)

        result = await add_live(app, entry(), entry("broken", "a +", a=NOW))

        assert refusals(result) == [("formula_invalid", "values", 1, "formula")]
        assert result.issues[0].params == {"position": 3}
        assert "live" not in [i.instance_id for i in app.plugins.facts.status()]
        assert refusals(await add_live(app, {"key": "x"}))[0][:3] == ("required", "values", 0)

    run_platform(tmp_path, body, SOURCE)


def test_the_editor_gets_the_reasons_also_for_devices_from_the_yaml(tmp_path):
    one = entity_uid("computed", "one", "x")
    seen = {}

    async def body(app, _broker):
        await wait_until(lambda: valid(app, SUM, "21"), timeout=15)
        await wait_until(lambda: unavailable(app, one), timeout=10)
        infos = {i.id: i.value_problems for i in AppStatus(app).integrations()}
        seen.update(infos)
        host = app.plugins

        def broken(_):
            raise RuntimeError("no description")

        host._instances["one"].plugin.describe = broken
        seen["broken"] = {i.id: i.value_problems for i in AppStatus(app).integrations()}["one"]

        service = app._editor_service()
        reply = await service.check(
            "computed", "live", {"values": [entry(), entry("s", "a * 2", a=SUM)]}, "de"
        )
        seen["preview"] = reply["previews"]["s"]["value"]
        with pytest.raises(ToolError) as refused:
            await service.check("computed", "calc", {"values": [entry()]}, "de")
        seen["yaml"] = refused.value.code

    run_platform(
        tmp_path,
        body,
        SOURCE,
        computed_line(entry()),
        computed_line(entry("x", "a", a=one), instance="one"),
    )
    assert seen["one"] == (("x", "cycle"),)
    assert seen["calc"] == () and seen["strom"] == ()
    assert seen["broken"] == ()
    assert seen["preview"] == "42"
    assert seen["yaml"] == "from_yaml"


def test_the_values_of_part_one_stay_editable(tmp_path):
    """A device saved before the review existed: two measurements and a counter the platform
    refuses to compute. It can be changed once that counter is gone, and the measurements
    keep their keys and their history."""
    uids = [entity_uid("computed", "live", key) for key in ("both", "extra")]
    counter = {
        **entry("counted", "a + b", "Gegenprobe"),
        "measurement_class": "other",
        "value_behavior": "total_resetting",
    }
    seen = {}

    async def body(app, _broker):
        await wait_until(lambda: valid(app, NOW, "10"), timeout=15)
        before = app._integration_service()
        reviewer = before._checks._reviewer
        before._checks._reviewer = lambda *_: None  # as the build of part 1 saved it
        added = await before.add(
            app.config_versions.active_revision,
            {
                "id": "live",
                "plugin": "computed",
                "settings": {"values": [entry(), doubled(), counter]},
            },
            None,
        )
        # the service is the one every later change goes through
        before._checks._reviewer = reviewer
        assert added.ok, added
        await wait_until(lambda: valid(app, uids[0], "21") and valid(app, uids[1], "20"), 10)
        await wait_until(lambda: unavailable(app, entity_uid("computed", "live", "counted")), 10)
        seen["ids"] = [app.registry.entity(uid).entity_id for uid in uids]
        revision = app.config_versions.active_revision

        changed = entry(formula="b - a")
        assert refusals(await change_live(app, changed, doubled(), counter)) == [
            ("resetting_inputs", "values", 2, "value_behavior")
        ]
        assert app.config_versions.active_revision == revision

        assert (await change_live(app, changed, doubled())).ok
        await wait_until(lambda: valid(app, uids[0], "1") and valid(app, uids[1], "20"), 10)
        assert [app.registry.entity(uid).entity_id for uid in uids] == seen["ids"]

    platform = run_platform(tmp_path, body, SOURCE)

    async def history(app, _broker):
        start = datetime.now(UTC) - timedelta(hours=1)
        for uid in uids:
            result = await AppStatus(app).history(uid, start, start + timedelta(hours=2), 100)
            seen[uid] = [point.value for point in result.points]

    write_config(platform, free_port(), SOURCE)
    run_again(platform, history)
    assert Decimal(21) in seen[uids[0]] and Decimal(20) in seen[uids[1]]
