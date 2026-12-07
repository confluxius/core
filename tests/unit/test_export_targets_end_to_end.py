"""Adding export targets while the platform runs: from the call to what lies at the broker."""

import asyncio
import json
import logging

from net import free_port, wait_until
from test_app import RecordingPlatform
from test_awattar_end_to_end import price_body
from test_computed_end_to_end import SOURCE, SUM, computed_line, doubled, entry, valid, write_config

from confluxius.app import App
from confluxius.core.events import Event
from confluxius.core.registry import device_uid
from confluxius.simulator.http import HttpDevice
from confluxius.simulator.mqtt import MqttBroker

CALC = device_uid("computed", "calc")
VALUES = computed_line(entry(), doubled())
PASSWORD = "geheim-123"
CHOICE = {"new_devices": False, "devices": {CALC: ["both"]}}


class Setup:
    """One configuration directory and one broker, for as many runs of the platform as the
    test wants. `run_platform` of the other tests does one run only."""

    def __init__(self, tmp_path):
        self.platform = RecordingPlatform(tmp_path)
        self.http_port = free_port()
        self.broker = MqttBroker(username="confluxius", password=PASSWORD)
        self.mqtt_port = 0
        write_config(self.platform, self.http_port, SOURCE, VALUES)

    def run(self, *bodies):
        async def one(body):
            app = App(self.platform)
            events = app.bus.subscribe(Event, name="test")
            task = asyncio.create_task(app.run())
            try:
                await asyncio.wait_for(events.get(), 60)
                await wait_until(lambda: valid(app, SUM, "21"), timeout=15)
                await body(app, self.broker)
            finally:
                app.request_stop()
                assert await asyncio.wait_for(task, 60) == 0

        async def scenario():
            self.mqtt_port = await self.broker.start("127.0.0.1", 0)
            device = HttpDevice(routes={"/v1/marketdata": price_body()})
            server = await device.serve("127.0.0.1", self.http_port)
            try:
                for body in bodies:
                    await one(body)
            finally:
                server.close()
                await server.wait_closed()
                await self.broker.close()

        asyncio.run(scenario())


async def add_target(app, port, instance, plugin, base_topic, selection):
    """The call the API makes (the route only checks the form and the address before it)."""
    result = await app._integration_service().add(
        app.config_versions.active_revision,
        {
            "id": instance,
            "plugin": plugin,
            "connection": {"resource": f"{instance}_broker"},
            "settings": {"base_topic": base_topic},
            "export_selection": selection,
        },
        {
            "id": f"{instance}_broker",
            "kind": "mqtt",
            "host": "127.0.0.1",
            "port": port,
            "username": "confluxius",
            "password": PASSWORD,
        },
    )
    assert result.ok, result


async def listed(app):
    _revision, items = await app._integration_service().exports()
    return {item["id"]: item for item in items}


def retained(broker):
    """Everything the broker holds, except emptied topics."""
    return {topic: payload for topic, (payload, _qos) in broker.retained.items() if payload}


def secrets_text(platform):
    path = platform.config_dir / "secrets.yaml"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def test_a_target_is_added_sends_only_the_choice_survives_a_restart_and_goes(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    setup = Setup(tmp_path)
    seen = {}

    def topics(app):
        value = f"keller/{app.registry.entity(SUM).entity_id}"
        return value, {value: b"21", "keller/status": b"online"}

    async def only_the_choice_goes_out(app, broker):
        _value, expected = topics(app)
        await wait_until(lambda: retained(broker) == expected, timeout=15)
        await asyncio.sleep(1)  # time for anything that should not go out
        assert retained(broker) == expected
        items = await listed(app)
        assert items["keller"]["state"] == "running"
        assert items["keller"]["connection"] == {
            "peer": f"127.0.0.1:{setup.mqtt_port}",
            "connected": True,
        }
        assert items["keller"]["selection"] == {
            "new_devices": False,
            "devices": {**{uid: "none" for uid in seen["others"]}, CALC: ["both"]},
        }
        assert PASSWORD not in json.dumps(items)

    async def first_run(app, broker):
        seen["others"] = sorted(d.uid for d in app.registry.devices() if d.uid != CALC)
        assert seen["others"]  # the source has values that must not go out
        await add_target(app, setup.mqtt_port, "keller", "mqtt_export", "keller", CHOICE)
        await only_the_choice_goes_out(app, broker)
        assert PASSWORD in secrets_text(setup.platform)
        service = app._integration_service()
        for revision in range(1, app.config_versions.active_revision + 1):
            found = await app.config_versions.get(revision)
            assert PASSWORD not in json.dumps(found[1])
        seen["revision"] = (await service.exports())[0]

    async def second_run(app, broker):
        await only_the_choice_goes_out(app, broker)
        value, _expected = topics(app)
        service = app._integration_service()
        result = await service.remove(app.config_versions.active_revision, "keller")
        assert result.ok, result
        await wait_until(lambda: retained(broker).get("keller/status") == b"offline", timeout=15)
        assert retained(broker) == {value: b"21", "keller/status": b"offline"}  # both stay
        assert await listed(app) == {}
        content = (await app.config_versions.get(result.revision))[1]
        assert "keller" not in [e["id"] for e in content.get("integrations", [])]
        assert "keller_broker" not in [r["id"] for r in content.get("resources", [])]
        assert "keller_broker" not in [r.id for r in app.resources.info()]
        assert PASSWORD not in secrets_text(setup.platform)

    # the test broker keeps what it holds between the two runs, like a real one
    setup.run(first_run, second_run)
    assert PASSWORD not in caplog.text


def test_a_home_assistant_target_is_added_live(tmp_path):
    setup = Setup(tmp_path)

    def described(broker):
        return {
            json.loads(payload)["name"]
            for topic, payload in retained(broker).items()
            if topic.startswith("homeassistant/")
        }

    async def body(app, broker):
        await add_target(app, setup.mqtt_port, "hass", "homeassistant_mqtt", "keller_ha", CHOICE)
        await wait_until(lambda: described(broker) == {"Beide Preise"}, timeout=15)
        await asyncio.sleep(1)
        assert described(broker) == {"Beide Preise"}
        assert retained(broker)["keller_ha/status"] == b"online"
        assert (await listed(app))["hass"]["connection"]["connected"] is True

    setup.run(body)
