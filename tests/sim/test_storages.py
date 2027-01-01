"""The storage of the energy page with the whole platform: which one it is follows the roles at
once, without a restart, and a group keeps its role when its settings are saved."""

import asyncio

from test_battery_group import Site, reported


def settings(*batteries):
    keys = ("soc", "remaining", "capacity")
    return {
        "batteries": [
            {**{k: b[k] for k in keys}, "power": b["soc"].replace(":soc", ":power")}
            for b in batteries
        ]
    }


async def done(here, change):
    """A change needs the clock to go on."""
    task = asyncio.ensure_future(change)
    async with asyncio.timeout(30):
        while not task.done():
            await here.clock.advance(0.1)
            await asyncio.sleep(0.01)
    result = task.result()
    assert result.ok, result
    return result


def test_the_role_decides_without_a_restart(tmp_path, monkeypatch):
    here = Site(tmp_path, monkeypatch, [reported(1), reported(2)], shunt=81)

    async def story():
        app = here.app
        service = app._integration_service()
        storages = app._storages(app._battery_groups())

        def names():
            return [item["name"] for item in storages.now("de")["items"]]

        async def change(**changes):
            revision, _ = await service.stored_section("integrations")
            await done(here, service.update(revision, "garage", changes))
            await here.minutes(1)

        assert names() == ["Speicher"]
        assert storages.now("de")["counted"] is True  # saved without the power: none is shown
        revision, _ = await service.stored_section("integrations")
        new = {"id": "garage", "plugin": "battery_group", "title": "Garage"}
        await done(here, service.add(revision, {**new, "settings": settings(reported(1))}, None))
        await here.until(lambda: storages.now("de")["items"][0]["soc"] is not None, 5)
        assert names() == ["Garage", "Speicher"]

        await change(entities={"soc": {"role": "battery_level"}})
        assert names() == ["Garage"]
        await change(settings=settings(reported(1), reported(2)))
        assert names() == ["Garage"]
        await here.until(lambda: storages.now("de")["items"][0]["remaining"] == "136.00", 5)
        (garage,) = storages.now("de")["items"]
        assert (garage["capacity"], garage["group"]["instance"]) == ("200.00", "garage")
        assert garage["power_w"] is not None and storages.now("de")["counted"] is False
        await change(entities={"power": {"role": "battery_power"}})
        assert names() == ["Garage", "Speicher"]
        assert storages.now("de")["counted"] is True

        await here.minutes(35)
        curve = await storages.curve(storages.today(), "de")
        assert [value for value in curve["items"][0]["values"] if value] != []
        assert curve["items"][0]["highest"]["value"] == "68"

    here.run(story)
