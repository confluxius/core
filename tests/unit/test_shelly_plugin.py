import asyncio
import logging
from decimal import Decimal

import pytest
from shelly_fixtures import MAC, OTHER_MAC, Rig, gen1, gen2

from confluxius.core.registry import device_uid, entity_uid
from confluxius.integrations.shelly.plugin import ShellyIntegration
from confluxius.plugin_api import Quality


def run(scenario):
    asyncio.run(scenario())


def test_discovers_and_uses_profile_gen1():
    async def scenario():
        rig = Rig(gen1("gen1_plugs"), {"interval_seconds": 5}, credentials=True)
        await rig.start()
        (discovery, profile, variant) = rig.used[0]
        assert variant == "http" and discovery.device_key == MAC
        assert discovery.firmware.startswith("20220809")
        assert discovery.read_groups[0].interval_seconds == 5
        assert profile.variants["http"].options["request"] == "/status"
        assert rig.device.requests == [
            ("GET", "/shelly"),
            ("GET", "/settings"),
            ("GET", "/status"),
        ]
        info = rig.plugin.describe()
        assert info["generation"] == 1 and info["model"] == "SHPLG-S"
        assert info["auth"] is True and info["last_error"] is None
        assert info["available_update"].startswith("20230913")
        assert "power_0" in info["components"]
        await rig.stop()

    run(scenario)


def test_discovers_and_uses_profile_gen2():
    async def scenario():
        rig = Rig(gen2())
        await rig.start()
        (discovery, profile, _variant) = rig.used[0]
        assert discovery.device_key == MAC and discovery.read_groups[0].interval_seconds == 10
        assert profile.variants["http"].options["request"] == "/rpc/Shelly.GetStatus"
        assert rig.device.requests == [
            ("GET", "/shelly"),
            ("GET", "/rpc/Shelly.GetConfig"),
            ("GET", "/rpc/Shelly.GetStatus"),
        ]
        info = rig.plugin.describe()
        assert info["generation"] == 2 and info["available_update"] == "1.7.6"
        assert "switch_0_power" in info["components"]
        await rig.stop()

    run(scenario)


def test_unreachable_at_start_retries_with_backoff(caplog):
    async def scenario():
        caplog.set_level(logging.INFO)
        rig = Rig(gen1("gen1_plugs"))
        rig.device.down = True
        await rig.start()
        await rig.tick(500)
        start = rig.device.attempts[0]
        assert [t - start for t in rig.device.attempts[:5]] == [0, 10, 40, 100, 160]
        assert rig.used == [] and rig.plugin.describe()["last_error"] == "response_timeout"
        rig.device.down = False
        await rig.tick(60)
        assert len(rig.used) == 1  # at t = 520
        assert rig.plugin.describe()["last_error"] is None
        await rig.stop()

    run(scenario)
    assert sum("shelly_discovery_failed response_timeout" in m for m in caplog.messages) == 1


def test_firmware_change_rediscovers():
    async def scenario():
        rig = Rig(gen2())
        await rig.start()
        await rig.tick(86_000)
        assert len(rig.used) == 1  # nothing before the day is over
        rig.device.routes["/shelly"] = {**rig.device.routes["/shelly"], "ver": "1.4.0"}
        await rig.tick(500)
        assert len(rig.used) == 2
        assert rig.used[1][0].firmware == "1.4.0" and rig.used[0][0].firmware == "1.3.3"
        await rig.tick(86_400)  # same again: no new use_profile
        assert len(rig.used) == 2
        await rig.stop()

    run(scenario)


def relay_mode(routes):
    status = dict(routes["/status"])
    status.pop("rollers")
    status["relays"] = [{"ison": False}, {"ison": True}]
    return {**routes, "/status": status}


def test_mode_change_orphans_old_entities():
    async def scenario():
        roller = gen1("gen1_25roller")
        rig = Rig(relay_mode(roller))
        await rig.start()
        uids = [entity_uid("shelly", MAC, p) for p in ("relay_0", "relay_1")]
        assert all(not rig.registry.entity(u).orphaned for u in uids)
        rig.device.routes = roller
        await rig.tick(86_400)
        assert len(rig.used) == 2
        assert all(rig.registry.entity(u).orphaned for u in uids)
        assert not rig.registry.entity(entity_uid("shelly", MAC, "roller_0_position")).orphaned
        await rig.stop()

    run(scenario)


def test_other_mac_is_device_change(caplog):
    async def scenario():
        caplog.set_level(logging.INFO)
        rig = Rig(gen2())
        await rig.start()
        rig.device.routes["/shelly"] = {**rig.device.routes["/shelly"], "mac": OTHER_MAC}
        await rig.tick(86_400)
        assert [u[0].device_key for u in rig.used] == [MAC, OTHER_MAC]
        assert rig.plugin.describe()["device_changed"] is not None
        assert OTHER_MAC not in str(rig.plugin.describe()["device_changed"])
        old = [e for e in rig.registry.entities(device_uid("shelly", MAC))]
        assert old and all(e.orphaned for e in old)
        assert all(
            rig.states.get(e.uid) is None or rig.states.get(e.uid).quality is Quality.UNAVAILABLE
            for e in old
        )
        await rig.stop()

    run(scenario)
    assert "device_changed" in caplog.messages
    assert MAC not in caplog.text and OTHER_MAC not in caplog.text


@pytest.mark.parametrize(("credentials", "code"), [(False, "auth_required"), (True, "auth_failed")])
def test_auth_required_reported(credentials, code, caplog):
    async def scenario():
        caplog.set_level(logging.INFO)
        rig = Rig(gen1("gen1_plugs"), credentials=credentials)
        rig.device.status_code = 401
        await rig.start()
        assert rig.plugin.describe()["last_error"] == code
        assert rig.used == []
        await rig.stop()

    run(scenario)
    assert f"shelly_discovery_failed {code}" in caplog.messages


def test_device_changed_is_null_without_a_change():
    async def scenario():
        rig = Rig(gen2())
        await rig.start()
        assert rig.plugin.describe()["device_changed"] is None
        await rig.stop()

    run(scenario)


def test_use_profile_error_is_retried_not_fatal(caplog):
    from confluxius.plugin_api import PluginError

    async def scenario():
        caplog.set_level(logging.INFO)
        rig = Rig(gen2())
        real = rig.context.use_profile
        calls = []

        def failing(discovery, profile, variant):
            calls.append(1)
            if len(calls) == 1:
                raise PluginError("discovery_invalid")
            return real(discovery, profile, variant)

        rig.context.use_profile = failing
        await rig.start()
        assert rig.plugin.describe()["last_error"] == "discovery_invalid"
        assert not rig.task.done()
        await rig.tick(31)
        assert len(calls) == 2 and rig.plugin.describe()["last_error"] is None
        await rig.stop()

    run(scenario)
    assert sum("shelly_discovery_failed discovery_invalid" in m for m in caplog.messages) == 1


def test_empty_mac_is_a_frame_error():
    async def scenario():
        routes = gen2()
        routes["/shelly"] = {**routes["/shelly"], "mac": ""}
        rig = Rig(routes)
        await rig.start()
        assert rig.used == [] and rig.plugin.describe()["last_error"] == "frame_error"
        await rig.stop()

    run(scenario)


def test_only_get_requests():
    async def scenario():
        allowed = {
            "/shelly",
            "/settings",
            "/status",
            "/rpc/Shelly.GetConfig",
            "/rpc/Shelly.GetStatus",
        }
        for routes in (gen1("gen1_plugs"), gen2()):
            rig = Rig(routes)
            await rig.start()
            await rig.tick(86_400)
            assert rig.device.requests
            assert all(m == "GET" and t in allowed for m, t in rig.device.requests)
            await rig.stop()

    run(scenario)


def test_unavailable_and_return_each_rediscover_once():
    async def scenario():
        rig = Rig(gen2())
        await rig.start()
        before = len(rig.device.attempts)
        rig.context.publish(MAC, "switch_0_power", None, quality=Quality.UNAVAILABLE)
        rig.context.publish(MAC, "switch_0_output", None, quality=Quality.UNAVAILABLE)
        await rig.tick(1)
        assert len(rig.device.attempts) == before + 1  # one attempt for the whole streak
        rig.context.publish(MAC, "switch_0_power", Decimal(3))
        await rig.tick(1)
        assert len(rig.device.attempts) == before + 1  # at most one woken attempt a minute
        await rig.tick(60)
        assert len(rig.device.attempts) == before + 2
        rig.context.publish(MAC, "switch_0_power", None, quality=Quality.UNAVAILABLE)
        await rig.tick(61)
        assert len(rig.device.attempts) == before + 3  # a new streak asks again
        await rig.stop()

    run(scenario)


def test_replaced_device_is_found_without_waiting_for_the_day():
    async def scenario():
        rig = Rig(gen1("gen1_25roller"))
        await rig.start()
        assert len(rig.used) == 1
        # the generation 2 device answers at the address; the old status path is gone (404)
        rig.device.routes = gen2()
        rig.context.publish(MAC, "roller_0_position", None, quality=Quality.UNAVAILABLE)
        await rig.tick(1)
        assert len(rig.used) == 2
        assert rig.used[1][0].device_key == MAC and rig.used[1][0] is not rig.used[0][0]
        await rig.stop()

    run(scenario)


def test_failing_rediscovery_follows_the_backoff():
    async def scenario():
        rig = Rig(gen2())
        await rig.start()
        rig.device.status_code = 404
        t0 = rig.clock.monotonic()
        before = len(rig.device.attempts)
        rig.context.publish(MAC, "switch_0_power", None, quality=Quality.UNAVAILABLE)
        await rig.tick(1)
        await rig.tick(200)
        waits = [
            round(b - a)
            for a, b in zip(rig.device.attempts[before:], rig.device.attempts[before + 1 :])
        ]
        assert rig.device.attempts[before] - t0 < 2
        assert waits[:2] == [10, 30]
        await rig.stop()

    run(scenario)


def test_returning_device_wakes_the_wait_after_a_failed_discovery():
    async def scenario():
        rig = Rig(gen2())
        await rig.start()
        rig.device.status_code = 404
        rig.context.publish(MAC, "switch_0_power", None, quality=Quality.UNAVAILABLE)
        await rig.tick(1)
        await rig.tick(100)  # failures go on, the wait is now 60 s
        before = len(rig.device.attempts)
        rig.device.status_code = 200
        rig.context.publish(MAC, "switch_0_power", Decimal(3))  # states valid again
        await rig.tick(1)
        assert len(rig.device.attempts) == before + 1  # asked at once, not after the delay
        assert len(rig.used) >= 1
        await rig.tick(300)
        assert len(rig.device.attempts) == before + 1  # no busy loop, back to the day wait
        await rig.stop()

    run(scenario)


def test_wake_set_during_a_failing_discovery_does_not_spin():
    async def scenario():
        rig = Rig(gen2())
        await rig.start()
        rig.device.status_code = 404
        rig.context.publish(MAC, "switch_0_power", None, quality=Quality.UNAVAILABLE)
        await rig.tick(1)
        before = len(rig.device.attempts)
        await rig.tick(125)
        assert len(rig.device.attempts) - before <= 4  # 10, 30, 60, 60 s
        await rig.stop()

    run(scenario)


def test_identical_profile_after_wake_does_not_replace_jobs():
    async def scenario():
        rig = Rig(gen2())
        await rig.start()
        rig.context.publish(MAC, "switch_0_power", None, quality=Quality.UNAVAILABLE)
        await rig.tick(1)
        assert len(rig.used) == 1
        await rig.stop()

    run(scenario)


def test_discover_is_not_implemented_and_schema_has_interval():
    plugin = ShellyIntegration()
    with pytest.raises(NotImplementedError):
        asyncio.run(plugin.discover())
    field = plugin.settings_schema.fields["interval_seconds"]
    assert (field.minimum, field.maximum, field.default) == (1, 3600, 10)


def test_flapping_availability_rediscovers_at_most_once_a_minute():
    async def scenario():
        rig = Rig(gen2())
        await rig.start()
        before = len(rig.device.attempts)
        for _ in range(10):
            rig.context.publish(MAC, "switch_0_power", None, quality=Quality.UNAVAILABLE)
            await rig.tick(2.9)
            rig.context.publish(MAC, "switch_0_power", Decimal(3))
            await rig.tick(2.9)
        assert len(rig.device.attempts) <= before + 2
        await rig.tick(120)
        assert len(rig.device.attempts) >= before + 2  # the last change is not lost
        await rig.stop()

    run(scenario)


def test_lost_states_ask_the_device_again_and_warn_once(caplog):
    async def scenario():
        rig = Rig(gen2())
        await rig.start()
        before = len(rig.device.attempts)
        for number in range(300):
            rig.context.publish(MAC, "switch_0_power", Decimal(number))
        await rig.tick(1)
        assert len(rig.device.attempts) == before + 1
        await rig.stop()

    with caplog.at_level(logging.WARNING):
        run(scenario)
    assert sum("states lost" in m for m in caplog.messages) == 1


def test_a_calibration_change_hands_the_profile_over_again():
    async def scenario():
        rig = Rig(gen1("gen1_25roller"))
        await rig.start()
        assert len(rig.used) == 1
        assert "roller_0_position" in rig.used[0][1].write_points()
        roller = rig.device.routes["/status"]["rollers"][0]
        roller["positioning"] = False
        await rig.tick(86_500)  # the daily discovery
        assert len(rig.used) == 2
        writes = rig.used[1][1].write_points()
        assert "roller_0_position" not in writes and "roller_0_open" in writes
        roller["positioning"] = True
        await rig.tick(86_400)
        assert len(rig.used) == 3
        assert "roller_0_position" in rig.used[2][1].write_points()
        await rig.stop()

    run(scenario)
