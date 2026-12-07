"""OpenWeatherMap end to end: the bundled plugin, a real http resource, series.db."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from net import free_port, wait_until
from test_app import RecordingPlatform

from confluxius.app import App
from confluxius.core.events import Event
from confluxius.simulator.http import HttpDevice
from confluxius.status import AppStatus

STEP = 3 * 3600


def forecast_body():
    """40 entries from the next 3-hour slot on (the app uses the real clock)."""
    now = int(datetime.now(UTC).timestamp())
    first = now - now % STEP + STEP  # like the real API: the list starts at the next slot
    entries = [
        {
            "dt": first + i * STEP,
            "main": {"temp": 3.0 + i, "humidity": 60},
            "clouds": {"all": 10 * i},
            "wind": {"speed": 2.5},
            "pop": 0.5,
        }
        for i in range(40)
    ]
    return json.dumps({"cod": "200", "city": {"name": "Teststadt"}, "list": entries}).encode()


def test_the_forecast_lands_in_series(tmp_path):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        "resources:\n"
        f"  - {{id: owm, kind: http, host: 127.0.0.1, port: {port}, adapter: http}}\n"
        "integrations:\n"
        "  - {id: wetter, plugin: openweathermap, connection: {resource: owm},"
        " settings: {appid: not-a-real-key, location_id: '2950159', interval_hours: 1}}\n",
        encoding="utf-8",
    )
    seen = {}

    async def scenario():
        device = HttpDevice(routes={"/data/2.5/forecast": forecast_body()})
        server = await device.serve("127.0.0.1", port)
        app = App(platform)
        events = app.bus.subscribe(Event, name="test")
        task = asyncio.create_task(app.run())
        try:
            await asyncio.wait_for(events.get(), 60)
            await wait_until(
                lambda: app.series is not None and app.series.counters()["versions_written"] >= 5,
                timeout=15,
            )
            seen["keys"] = [k.key for k in await app.series.keys()]
            seen["temp"] = await app.series.read("wetter/temperature")
            seen["pop"] = await app.series.read("wetter/precipitation_probability")
            seen["health"] = AppStatus(app).health().series
            await wait_until(lambda: len(app.states.all()) >= 5, timeout=15)
            seen["devices"] = [(d.name, d.integration) for d in app.registry.devices()]
            seen["entities"] = len(app.registry.entities())
            seen["states"] = {s.entity_uid: s.value for s in app.states.all()}
            app.request_stop()
            return await asyncio.wait_for(task, 60)
        finally:
            if not task.done():
                app.request_stop()
                await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    assert asyncio.run(scenario()) == 0
    assert seen["keys"] == [
        f"wetter/{name}"
        for name in (
            "clouds",
            "humidity",
            "precipitation_probability",
            "temperature",
            "wind_speed",
        )
    ]
    temperature = seen["temp"]
    assert temperature.unit == "°C" and temperature.resolution == timedelta(hours=3)
    assert 8 <= len(temperature.points) <= 9  # 24 h ahead, 3 h apart, plus the running period
    assert [str(p.value) for p in seen["pop"].points][:2] == ["50", "50"]
    assert seen["health"]["versions_written"] == 5
    assert seen["devices"] == [("Wetter", "openweathermap")]  # the weather is a device now
    assert seen["entities"] == 5 and len(seen["states"]) == 5
    # the next slot (the first entry): 3 degrees, 60 %, no clouds, 2.5 m/s, 50 % chance of rain
    assert sorted(seen["states"].values()) == [0, Decimal("2.5"), 3, 50, 60]
