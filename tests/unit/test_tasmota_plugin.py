import asyncio
import logging

import pytest
from tasmota_fixtures import MAC, Rig, load

from confluxius.core.registry import device_uid
from confluxius.integrations.tasmota.plugin import TasmotaIntegration


def run(scenario):
    asyncio.run(scenario())


def test_discovery_registers_the_device_from_status0():
    async def scenario():
        rig = Rig(settings={"interval_seconds": 5})
        await rig.start()
        (discovery, _profile, variant) = rig.used[0]
        assert variant == "http" and discovery.device_key == MAC
        assert {e.point for e in discovery.entities} == {"relay_1", "ds18b20_temperature"}
        assert all(g.interval_seconds == 5 for g in discovery.read_groups)
        assert rig.device.requests == ["Status 0"]
        info = rig.plugin.describe()
        assert info["firmware"] == "9.5.0" and info["module"] == 4 and info["last_error"] is None
        assert "relay_1" in info["components"]
        assert rig.registry.entities(device_uid("tasmota", MAC))
        await rig.stop()

    run(scenario)


def test_nothing_is_described_before_the_first_try():
    async def scenario():
        rig = Rig()
        await rig.plugin.setup(rig.context)
        assert rig.plugin.describe() == {}

    run(scenario)


def test_a_failed_discovery_is_retried_after_10_then_30_then_60_seconds(caplog):
    async def scenario():
        caplog.set_level(logging.INFO)
        rig = Rig()
        rig.device.down = True
        await rig.start()
        await rig.tick(500)
        start = rig.device.attempts[0]
        assert [t - start for t in rig.device.attempts[:5]] == [0, 10, 40, 100, 160]
        assert rig.used == [] and rig.plugin.describe()["last_error"] == "response_timeout"
        rig.device.down = False
        await rig.tick(60)
        assert len(rig.used) == 1
        assert rig.plugin.describe()["last_error"] is None
        await rig.stop()

    run(scenario)
    assert sum("tasmota_discovery_failed response_timeout" in m for m in caplog.messages) == 1


@pytest.mark.parametrize(("credentials", "code"), [(False, "auth_required"), (True, "auth_failed")])
def test_401_is_auth_required_without_and_auth_failed_with_credentials(credentials, code, caplog):
    async def scenario():
        caplog.set_level(logging.INFO)
        rig = Rig(credentials=credentials)
        rig.device.status_code = 401
        await rig.start()
        assert rig.plugin.describe()["last_error"] == code
        assert rig.used == []
        await rig.stop()

    run(scenario)
    assert f"tasmota_discovery_failed {code}" in caplog.messages


def test_other_http_errors_and_broken_answers_have_their_own_codes():
    async def scenario():
        rig = Rig()
        rig.device.status_code = 500
        await rig.start()
        assert rig.plugin.describe()["last_error"] == "device_exception"
        rig.device.status_code = 200
        rig.device.overrides["Status 0"] = b"<html>"
        await rig.tick(10)
        assert rig.plugin.describe()["last_error"] == "frame_error"
        await rig.stop()

    run(scenario)


def test_an_empty_mac_is_a_frame_error():
    async def scenario():
        doc = load()
        doc["StatusNET"]["Mac"] = ""
        rig = Rig(doc)
        await rig.start()
        assert rig.used == [] and rig.plugin.describe()["last_error"] == "frame_error"
        await rig.stop()

    run(scenario)


def test_unplugged_sensor_is_gone_after_the_next_discovery():
    async def scenario():
        rig = Rig()
        await rig.start()
        assert "ds18b20_temperature" in {e.point for e in rig.used[0][0].entities}
        del rig.device.doc["StatusSNS"]["DS18B20"]
        await rig.tick(86_400)
        assert len(rig.used) == 2
        assert {e.point for e in rig.used[1][0].entities} == {"relay_1"}
        assert "ds18b20_temperature" not in rig.plugin.describe()["components"]
        await rig.stop()

    run(scenario)


def test_a_second_discovery_of_the_same_device_keeps_the_jobs():
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.tick(86_400)
        assert len(rig.used) == 1  # same fingerprint: the profile is not handed over again
        await rig.stop()

    run(scenario)


def test_other_mac_is_a_device_change(caplog):
    async def scenario():
        caplog.set_level(logging.INFO)
        rig = Rig()
        await rig.start()
        rig.device.doc["StatusNET"]["Mac"] = "11:22:33:44:55:66"
        await rig.tick(86_400)
        assert [u[0].device_key for u in rig.used] == [MAC, "112233445566"]
        assert rig.plugin.describe()["device_changed"] is not None
        await rig.stop()

    run(scenario)
    assert "device_changed" in caplog.messages
    assert MAC not in caplog.text and "112233445566" not in caplog.text


def test_the_log_carries_codes_only(caplog):
    async def scenario():
        caplog.set_level(logging.DEBUG)
        rig = Rig()
        rig.device.overrides["Status 0"] = b'{"secret": "Schnippnetz"}'
        await rig.start()
        await rig.tick(100)
        await rig.stop()

    run(scenario)
    assert "Schnippnetz" not in caplog.text and "secret" not in caplog.text
    assert MAC not in caplog.text


def test_only_status_commands_are_read():
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.tick(86_400)
        assert rig.device.requests and set(rig.device.requests) == {"Status 0"}
        assert rig.device.writes == []
        await rig.stop()

    run(scenario)


def test_the_form_asks_for_the_interval_and_the_wizard_for_a_network_device():
    assert TasmotaIntegration.settings_schema.fields["interval_seconds"].default == 10
    wizard = TasmotaIntegration.wizard
    assert wizard.attachment.kinds == ("network",) and wizard.attachment.auth is True
    assert wizard.steps == ("connection", "form:main", "test", "name")


def test_the_row_shows_the_relays_first_then_the_sensors_at_most_five():
    async def scenario():
        rig = Rig()
        await rig.start()
        entities = rig.used[0][0].entities
        assert rig.plugin.display_defaults(entities) == ("relay_1", "ds18b20_temperature")
        many = [e for e in entities] * 4
        assert len(rig.plugin.display_defaults(many)) <= 5
        await rig.stop()

    run(scenario)
