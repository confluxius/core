"""The export selection with the running platform, the test broker and both MQTT exports."""

import asyncio
import json

from net import wait_until
from test_computed_end_to_end import SOURCE, SUM, computed_line, doubled, entry, run_platform, valid

from confluxius import app as app_module
from confluxius import platform_checks
from confluxius.core.registry import device_uid, entity_uid

CALC = device_uid("computed", "calc")
EXTRA = entity_uid("computed", "calc", "extra")
VALUES = computed_line(entry(), doubled())


def chosen(*points):
    return {"new_devices": False, "devices": {CALC: list(points)}}


async def add_target(app, broker, instance, plugin, base_topic, selection):
    """A target as the platform adds it: with a broker connection and a base topic of its own."""
    port = broker._server.sockets[0].getsockname()[1]
    resource = f"{instance}_broker"
    target = {
        "id": instance,
        "plugin": plugin,
        "connection": {"resource": resource},
        "settings": {"base_topic": base_topic},
        "export_selection": selection,
    }
    result = await app._integration_service().add(
        app.config_versions.active_revision,
        target,
        {"id": resource, "kind": "mqtt", "host": "127.0.0.1", "port": port},
    )
    assert result.ok, result


async def choose(app, selection):
    result = await app._integration_service().set_exports(
        app.config_versions.active_revision,
        {target: {"devices": selection["devices"]} for target in ("out", "hass")},
    )
    assert result.ok, result
    assert result.restart_required is False


def retained(broker, topic):
    return broker.retained.get(topic, (b"", 0))[0]


def plain_values(broker, base):
    """What the plain export has at the broker: its value topics that hold something."""
    return {
        topic: payload
        for topic, (payload, _qos) in broker.retained.items()
        if topic.startswith(f"{base}/") and topic != f"{base}/status" and payload
    }


def described(broker):
    """The Home Assistant descriptions at the broker, by name."""
    found = {}
    for topic, (payload, _qos) in broker.retained.items():
        if topic.startswith("homeassistant/") and payload:
            config = json.loads(payload)
            found[config["name"]] = config
    return found


def ha_state(broker, name):
    config = described(broker).get(name)
    payload = b"" if config is None else retained(broker, config["state_topic"])
    return json.loads(payload) if payload else {}


def test_only_the_chosen_values_go_out_and_a_change_applies_while_running(tmp_path):
    async def body(app, broker):
        await wait_until(lambda: valid(app, SUM, "21") and valid(app, EXTRA, "20"), timeout=15)
        both = f"keller/{app.registry.entity(SUM).entity_id}"
        extra = f"keller/{app.registry.entity(EXTRA).entity_id}"
        await add_target(app, broker, "out", "mqtt_export", "keller", chosen("both"))
        await add_target(app, broker, "hass", "homeassistant_mqtt", "keller_ha", chosen("both"))

        await wait_until(lambda: retained(broker, both) == b"21", timeout=15)
        await wait_until(
            lambda: ha_state(broker, "Beide Preise").get("available") == "online", timeout=15
        )
        await asyncio.sleep(1)  # time for anything that should not go out
        assert plain_values(broker, "keller") == {both: b"21"}  # not the prices of the source
        assert set(described(broker)) == {"Beide Preise"}
        running = (app.plugins.facts.plugin("out"), app.plugins.facts.plugin("hass"))

        # another value joins: it arrives without a new value of any source
        await choose(app, chosen("both", "extra"))
        await wait_until(lambda: retained(broker, extra) == b"20", timeout=15)
        await wait_until(
            lambda: ha_state(broker, "Doppelt").get("available") == "online", timeout=15
        )

        # one leaves: its topic is emptied; in Home Assistant it stays, as unavailable
        await choose(app, chosen("extra"))
        await wait_until(lambda: retained(broker, both) == b"", timeout=15)
        await wait_until(
            lambda: ha_state(broker, "Beide Preise").get("available") == "offline", timeout=15
        )
        assert "Beide Preise" in described(broker)
        assert plain_values(broker, "keller") == {extra: b"20"}

        assert (app.plugins.facts.plugin("out"), app.plugins.facts.plugin("hass")) == running
        assert None not in running

    run_platform(tmp_path, body, SOURCE, VALUES, mqtt=True)


def test_the_lists_of_the_file_narrow_a_selection_further(tmp_path):
    # such lists exist in the file only: the platform adds no target with them
    selection = json.dumps(chosen("both"))
    out = (
        "  - {id: out, plugin: mqtt_export, connection: {resource: plain},"
        " settings: {exclude: {integrations: [calc]}},"
        f" export_selection: {selection}}}\n"
    )
    hass = (
        "  - {id: hass, plugin: homeassistant_mqtt, connection: {resource: ha},"
        f" export_selection: {selection}}}\n"
    )

    async def body(app, broker):
        await wait_until(lambda: valid(app, SUM, "21"), timeout=15)
        await wait_until(
            lambda: ha_state(broker, "Beide Preise").get("available") == "online", timeout=15
        )
        await wait_until(lambda: retained(broker, "confluxius/status") == b"online", timeout=15)
        await asyncio.sleep(1)
        # not the prices either: nothing but what both the lists and the selection let through
        assert {
            t for t in plain_values(broker, "confluxius") if not t.startswith("confluxius/ha/")
        } == set()

    run_platform(tmp_path, body, SOURCE, VALUES, out, hass, mqtt=True)


def test_a_device_id_that_matches_no_device_is_named_in_the_log(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(platform_checks, "SELECTION_CHECK_SECONDS", 0.05)
    typo = device_uid("computed", "calk")
    selection = json.dumps({"new_devices": True, "devices": {CALC: "none", typo: "none"}})
    target = (
        "  - {id: out, plugin: mqtt_export, connection: {resource: plain},"
        f" export_selection: {selection}}}\n"
    )

    def warned():
        return [r.getMessage() for r in caplog.records if "export_selection" in r.getMessage()]

    async def body(app, _broker):
        # the check of the platform runs: it names the typo, once
        await wait_until(lambda: any(typo in m for m in warned()), timeout=10)
        await wait_until(lambda: valid(app, SUM, "21"), timeout=15)
        await asyncio.sleep(0.3)
        assert len([m for m in warned() if typo in m]) == 1
        # which ids it names, once every device is there: a second check from the start
        # (the first one may have looked before the devices of the file registered)
        caplog.clear()
        check = asyncio.create_task(app.checks.export_selections())
        await asyncio.sleep(0.3)
        check.cancel()
        [message] = warned()
        assert "out" in message and typo in message and CALC not in message

    run_platform(tmp_path, body, SOURCE, VALUES, target, mqtt=True)


def test_a_failing_check_does_not_end_its_task_group(tmp_path, monkeypatch, caplog):
    # the check shares its group with the state processing: if it raised, that would stop too
    from test_app import RecordingPlatform

    monkeypatch.setattr(platform_checks, "SELECTION_CHECK_SECONDS", 0.01)
    app = app_module.App(RecordingPlatform(tmp_path))
    calls = []

    def devices():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("with a secret in it")
        return []

    monkeypatch.setattr(app.registry, "devices", devices)

    async def scenario():
        check = asyncio.create_task(app.checks.export_selections())
        await wait_until(lambda: len(calls) >= 3 or check.done(), timeout=5)
        assert not check.done()
        check.cancel()

    asyncio.run(scenario())
    messages = [r.getMessage() for r in caplog.records]
    assert "export selection check failed: RuntimeError" in messages
    assert not any("secret" in m for m in messages)
