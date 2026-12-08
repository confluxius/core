"""aWATTar end to end: the bundled plugin, a real http resource, series.db."""

import asyncio
import json
from datetime import UTC, datetime
from decimal import Decimal

from net import free_port, wait_until
from test_app import RecordingPlatform

from confluxius.app import App
from confluxius.core.events import Event
from confluxius.simulator.http import HttpDevice
from confluxius.status import AppStatus
from tests.full_hour import keep_away_from_the_full_hour

HOUR = 3600


def price_body():
    """24 hourly prices from the running hour on: 100 Eur/MWh, rising by 10 each hour."""
    keep_away_from_the_full_hour()
    now = int(datetime.now(UTC).timestamp())
    first = now - now % HOUR
    entries = [
        {
            "start_timestamp": (first + i * HOUR) * 1000,
            "end_timestamp": (first + (i + 1) * HOUR) * 1000,
            "marketprice": 100 + 10 * i,
            "unit": "Eur/MWh",
        }
        for i in range(24)
    ]
    return json.dumps({"object": "list", "data": entries, "url": "/de/v1/marketdata"}).encode()


def test_the_prices_land_in_a_series_and_a_device(tmp_path):
    platform = RecordingPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        "resources:\n"
        f"  - {{id: boerse, kind: http, host: 127.0.0.1, port: {port}, adapter: http}}\n"
        "integrations:\n"
        "  - {id: strom, plugin: awattar, connection: {resource: boerse},"
        " settings: {surcharge_ct: -1.5}}\n",
        encoding="utf-8",
    )
    seen = {}

    async def scenario():
        device = HttpDevice(routes={"/v1/marketdata": price_body()})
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
            seen["series"] = await app.series.read("strom/price")
            seen["health"] = AppStatus(app).health().series
            await wait_until(lambda: len(app.states.all()) >= 4, timeout=15)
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
    series = seen["series"]
    assert series.unit == "ct/kWh"
    assert len(series.points) == 24
    assert series.points[0].value == Decimal("8.5")  # 100 Eur/MWh = 10 ct/kWh, minus 1.5
    assert series.points[1].value == Decimal("9.5")
    assert seen["health"]["versions_written"] == 1
    assert seen["devices"] == [("Strompreis", "awattar")]
    assert seen["entities"] == 4 and len(seen["states"]) == 4
    # now 8.5, next 9.5, the lowest of the coming hours 8.5 and the highest 31.5 (330 Eur/MWh)
    assert sorted(seen["states"].values()) == [
        Decimal("8.5"),
        Decimal("8.5"),
        Decimal("9.5"),
        Decimal("31.5"),
    ]
