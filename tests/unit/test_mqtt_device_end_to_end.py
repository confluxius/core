"""An MQTT device end to end: a real platform, the broker simulator, the device added over
the integration service, and a rule on one of its values."""

import asyncio
import json
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

from net import wait_until
from test_app import RecordingPlatform

from confluxius.app import App
from confluxius.automation_adapters import StateReadings
from confluxius.core.automation import AutomationEngine
from confluxius.core.automation_rules import OutputAction, Rule, ValueTrigger
from confluxius.core.commands import CommandState
from confluxius.core.events import Event
from confluxius.core.registry import entity_uid
from confluxius.plugin_api import Quality
from confluxius.simulator.mqtt import MqttBroker
from confluxius.status import AppStatus

PASSWORD = "sehr-geheim-4711"
TOPIC = "haus/wp/modus"
MODE = entity_uid("mqtt_device", "wp", "modus")


class Recorder:
    """The command core of the rule: it only counts."""

    def __init__(self):
        self.commands = []

    async def submit(self, entity_id, setpoint, *, key):
        self.commands.append(entity_id)
        return SimpleNamespace(state=CommandState.QUEUED, reason=None)

    def resolve(self, device, output, do, value):
        return "switch.relay", Decimal(1)

    def entity_known(self, entity_id):
        return True


def state_of(app):
    state = app.states.get(MODE)
    if state is None or state.quality is not Quality.VALID:
        return None
    return state.value


def lost(app):
    state = app.states.get(MODE)
    return state is not None and state.quality is Quality.UNAVAILABLE


async def add_device(app, port):
    values = [{"key": "modus", "name": "Modus", "topic": TOPIC, "type": "text"}]
    result = await app._integration_service().add(
        app.config_versions.active_revision,
        {
            "id": "wp",
            "plugin": "mqtt_device",
            "title": "Wärmepumpe",
            "settings": {"values": values},
            "connection": {"resource": "wp_broker"},
        },
        {
            "id": "wp_broker",
            "kind": "mqtt",
            "host": "127.0.0.1",
            "port": port,
            "username": "confluxius",
            "password": PASSWORD,
        },
    )
    assert result.ok, result
    return result.revision


def engine_of(app, recorder):
    engine = AutomationEngine(
        clock=app.clock,
        bus=app.bus,
        readings=StateReadings(app.states, app.registry),
        resolver=recorder,
        submitter=recorder,
        calendar=lambda: None,
        zone=lambda: ZoneInfo("Europe/Berlin"),
        control_active=lambda: True,
        night=lambda: None,
    )
    trigger = ValueTrigger(app.registry.entity(MODE).entity_id, None, None, "heizen", 0)
    action = OutputAction("shelly:x", "relay_0", "on", None)
    engine.load((Rule("r", "r", True, 0, (trigger,), None, (action,)),))
    return engine


def test_a_message_triggers_a_rule_but_the_first_value_after_a_break_does_not(tmp_path, caplog):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text("name: Haus\n", encoding="utf-8")
    broker = MqttBroker(username="confluxius", password=PASSWORD)
    recorder = Recorder()

    async def say(app, text):
        await asyncio.sleep(1.1)  # a value is passed on at most once a second
        broker.deliver(TOPIC, text.encode())
        await wait_until(lambda: state_of(app) == text, timeout=15)
        await asyncio.sleep(0.2)  # time for a rule to act

    async def reconnect_with(app, text, qos=0):
        broker.retained[TOPIC] = (text.encode(), qos)
        broker.drop_connections()
        await wait_until(lambda: lost(app), timeout=15)
        await wait_until(lambda: state_of(app) == text, timeout=30)
        await asyncio.sleep(0.2)

    async def body(app, port):
        revision = await add_device(app, port)
        twice = [{"key": "a", "name": "A", "topic": "t"}] * 2
        refused = await app._integration_service().update(
            revision, "wp", {"settings": {"values": twice}}
        )
        assert (refused.ok, [i.code for i in refused.issues]) == (False, ["duplicate_value_key"])
        content = (await app.config_versions.get(revision))[1]
        saved = next(r for r in content["resources"] if r["id"] == "wp_broker")
        assert saved["adapter"] == "mqtt" and not saved.get("status_topic")
        assert PASSWORD not in json.dumps(content)
        await wait_until(lambda: TOPIC in broker.filters(), timeout=15)
        assert lost(app)
        _tools, setup, _submission = app._job_services(0)
        broker.retained["haus/wp/leistung"] = (b"1250", 0)
        heard = await setup.broker_topics({"filter": "haus/wp/leistung", "id": "wp"})
        assert heard["ok"] and [t["text"] for t in heard["topics"]] == ["1250"]
        # given back afterwards, in the background
        await wait_until(lambda: "haus/wp/leistung" not in broker.filters(), timeout=15)
        assert TOPIC in broker.filters()  # the device keeps listening
        # an export target at the same broker is no device to listen at
        app.integration_entries["ziel"] = {
            "id": "ziel",
            "plugin": "mqtt_export",
            "connection": {"resource": "wp_broker"},
        }
        assert app._dial_broker_of("ziel") is None
        del app.integration_entries["ziel"]
        engine = engine_of(app, recorder)
        task = asyncio.create_task(engine.run())
        try:
            await asyncio.sleep(0.2)
            await say(app, "heizen")
            assert recorder.commands == []  # the first value is the starting point
            await say(app, "aus")
            await say(app, "heizen")
            assert recorder.commands == ["switch.relay"]
            assert [s.result for s in engine.status()] == ["ok"]
            # listening must not make the broker repeat an old message to the device
            broker.retained[TOPIC] = (b"aus", 0)
            heard = await setup.broker_topics({"filter": TOPIC, "id": "wp"})
            assert [t["text"] for t in heard["topics"]] == ["aus"]
            assert state_of(app) == "heizen"
            broker.deliver(TOPIC, b"\xff")
            await wait_until(lambda: lost(app), timeout=15)
            found = {i.id: i.value_problems for i in AppStatus(app).integrations()}
            assert found["wp"] == (("modus", "not_text"),)
            await reconnect_with(app, "aus")
            await reconnect_with(app, "heizen", qos=1)
            assert recorder.commands == ["switch.relay"]  # changed across a break: no rule
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def scenario():
        port = await broker.start("127.0.0.1", 0)
        app = App(platform)
        events = app.bus.subscribe(Event, name="test")
        running = asyncio.create_task(app.run())
        try:
            await asyncio.wait_for(events.get(), 60)
            await body(app, port)
        finally:
            app.request_stop()
            assert await asyncio.wait_for(running, 60) == 0
            await broker.close()

    asyncio.run(scenario())
    # the engine only logs a rule that breaks
    assert not [r for r in caplog.records if r.name == "confluxius.core.automation"]
