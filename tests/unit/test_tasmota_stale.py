"""A sensor that is no longer in the answer goes stale; the plugin then asks the device again."""

import asyncio

from tasmota_fixtures import MAC, Rig

from confluxius.plugin_api import Quality


def run(scenario):
    asyncio.run(scenario())


def test_a_stale_state_asks_the_device_again_once_per_streak():
    async def scenario():
        rig = Rig()
        await rig.start()
        assert "ds18b20_temperature" in {e.point for e in rig.used[0][0].entities}
        del rig.device.doc["StatusSNS"]["DS18B20"]  # the sensor was pulled
        rig.context.publish(MAC, "ds18b20_temperature", None, quality=Quality.STALE)
        await rig.tick(1)
        assert len(rig.used) == 2  # asked at once, not after a day
        assert {e.point for e in rig.used[1][0].entities} == {"relay_1"}
        before = len(rig.device.attempts)
        rig.context.publish(MAC, "relay_1", None, quality=Quality.STALE)
        await rig.tick(61)
        assert len(rig.device.attempts) == before  # the same streak asks only once
        await rig.stop()

    run(scenario)
