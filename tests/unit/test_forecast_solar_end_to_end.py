"""Forecast.Solar end to end: the bundled plugin, a real http resource, series.db."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from net import free_port, wait_until
from test_app import RecordingPlatform

from confluxius.app import App
from confluxius.core.events import Event
from confluxius.simulator.http import HttpDevice

BERLIN = ZoneInfo("Europe/Berlin")


def estimate_body(wh):
    """Every full local hour of today and tomorrow with `wh` (the app uses the real clock)."""
    today = datetime.now(UTC).astimezone(BERLIN).date()
    periods, days = {}, {}
    for day in (today, today + timedelta(days=1)):
        for hour in range(1, 24):
            periods[f"{day.isoformat()} {hour:02d}:00:00"] = wh
        days[day.isoformat()] = 23 * wh
    body = {
        "result": {"watt_hours_period": periods, "watt_hours_day": days},
        "message": {
            "code": 0,
            "info": {"place": "Teststadt", "timezone": "Europe/Berlin", "time": "x"},
        },
    }
    return json.dumps(body).encode()


def test_two_planes_land_as_one_series(tmp_path):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        "resources:\n"
        f"  - {{id: fs, kind: http, host: 127.0.0.1, port: {port}, adapter: http}}\n"
        "integrations:\n"
        "  - {id: pv, plugin: forecast_solar, connection: {resource: fs},"
        " settings: {latitude: 52, longitude: 12,"
        " plane1_declination: 30, plane1_azimuth: 90, plane1_kwp: 4,"
        " plane2: true, plane2_declination: 30, plane2_azimuth: 270, plane2_kwp: 4}}\n",
        encoding="utf-8",
    )
    seen = {}

    async def scenario():
        device = HttpDevice(
            routes={
                "/estimate/52/12/30/-90/4": estimate_body(100),
                "/estimate/52/12/30/90/4": estimate_body(50),
            }
        )
        server = await device.serve("127.0.0.1", port)
        app = App(platform)
        events = app.bus.subscribe(Event, name="test")
        task = asyncio.create_task(app.run())
        try:
            await asyncio.wait_for(events.get(), 60)
            await wait_until(
                lambda: app.series is not None and app.series.counters()["versions_written"] >= 1,
                timeout=15,
            )
            seen["keys"] = [k.key for k in await app.series.keys()]
            seen["power"] = await app.series.read("pv/power")
            await wait_until(lambda: len(app.states.all()) >= 3, timeout=15)
            seen["devices"] = [(d.name, d.integration) for d in app.registry.devices()]
            seen["states"] = sorted(s.value for s in app.states.all())
            app.request_stop()
            return await asyncio.wait_for(task, 60)
        finally:
            if not task.done():
                app.request_stop()
                await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    assert asyncio.run(scenario()) == 0
    assert seen["keys"] == ["pv/power"]
    power = seen["power"]
    assert power.unit == "W" and power.resolution == timedelta(hours=1)
    assert len(power.points) == 46
    assert {p.value for p in power.points} == {Decimal(150)}  # both planes summed
    assert seen["devices"] == [("PV-Prognose", "forecast_solar")]
    assert seen["states"].count(Decimal("3.45")) == 2  # 23 h x 150 Wh, today and tomorrow


def test_the_probe_of_the_wizard_shows_the_forecast(tmp_path):
    """The wizard's test of Forecast.Solar: the throwaway platform stores the series in a
    throwaway store, and the values of the forecast come back for the test page."""
    from confluxius.platform import GenericPlatform
    from confluxius.probe import probe_instance

    port = free_port()
    config = tmp_path / "confluxius.yaml"
    config.write_text(
        "resources:\n"
        f"  - {{id: fs, kind: http, host: 127.0.0.1, port: {port}, adapter: http}}\n"
        "integrations:\n"
        "  - {id: pv, plugin: forecast_solar, connection: {resource: fs},"
        " settings: {latitude: 52, longitude: 12,"
        " plane1_declination: 30, plane1_azimuth: 180, plane1_kwp: 4}}\n",
        encoding="utf-8",
    )
    platform = GenericPlatform(tmp_path, tmp_path / "data")

    async def scenario():
        device = HttpDevice(routes={"/estimate/52/12/30/0/4": estimate_body(100)})
        server = await device.serve("127.0.0.1", port)
        try:
            return await probe_instance(platform, config, "pv", probe_seconds=15.0)
        finally:
            server.close()
            device.drop_connections()
            await server.wait_closed()

    code, body = asyncio.run(scenario())

    assert code == 0 and body["device"]["fetched"] is True
    published = body["published"]
    assert Decimal(published["energy_today"]["value"]) == Decimal("2.3")  # 23 hours of 100 Wh
    assert {d["point"]: d["unit"] for d in body["described"]}["energy_today"] == "kWh"
    assert not list((tmp_path / "data").glob("series*"))
