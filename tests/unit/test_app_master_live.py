"""Saving the master data while the platform runs: name, language and place apply at once."""

import asyncio
import re

from test_app import RecordingPlatform, run_app

from confluxius.plugin_api import SiteLocation
from confluxius.status import AppStatus

BERLIN = {"latitude": 52.5, "longitude": 13.4, "elevation": 40.0, "timezone": "Europe/Berlin"}
NOWHERE = {"latitude": None, "longitude": None, "elevation": 0.0, "timezone": None}


def test_a_saved_location_reaches_calendar_scheduler_zone_and_plugins(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text("web:\n  enabled: false\n", "utf-8")
    seen = {}

    async def during(app):
        service = app._master_data()
        assert app.sun_calendar is None and app.user_zone() is None
        saved = await service.write(None, {"name": "Haus", "location": BERLIN})
        await asyncio.sleep(0.05)
        seen["saved"] = (saved.ok, saved.restart_required)
        seen["name"] = app.settings["name"]
        seen["zone"] = str(app.user_zone())
        seen["calendar"] = app.sun_calendar is not None and app.balance_calendar() is not None
        seen["scheduler"] = app.scheduler._calendar is app.sun_calendar
        seen["plugins"] = app.plugins._settings.location
        removed = await service.write(saved.revision, {"location": NOWHERE})
        seen["removed"] = (removed.restart_required, app.sun_calendar, app.user_zone())

    run_app(platform, during)

    assert seen == {
        "saved": (True, False),
        "name": "Haus",
        "zone": "Europe/Berlin",
        "calendar": True,
        "scheduler": True,
        "plugins": SiteLocation(52.5, 13.4),
        "removed": (False, None, None),
    }


def test_if_the_plugins_cannot_take_over_the_location_a_restart_is_asked_for(tmp_path, caplog):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text("web:\n  enabled: false\n", "utf-8")
    seen = {}

    async def broken(location):
        raise RuntimeError("secret detail")

    async def during(app):
        app.plugins.set_location = broken
        saved = await app._master_data().write(None, {"location": BERLIN})
        await asyncio.sleep(0.05)
        seen["waits"] = app.config_versions.restart_required
        later = await app._master_data().write(saved.revision, {"name": "Neu"})
        seen["later"] = later.restart_required

    _app, _code, _events, logs = run_app(platform, during)

    assert seen == {"waits": True, "later": True}
    text = " ".join(str(record) for record in logs)
    assert "plugins did not take over" in text and "secret detail" not in text


def test_the_sun_times_of_today_follow_the_place(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        "web:" + chr(10) + "  enabled: false" + chr(10), "utf-8"
    )
    seen = {}

    async def during(app):
        service = app._master_data()
        seen["without"] = app.sun_today()
        saved = await service.write(None, {"name": "Haus", "location": BERLIN})
        await asyncio.sleep(0.05)
        seen["with"] = app.sun_today()
        await service.write(saved.revision, {"location": NOWHERE})
        seen["removed"] = app.sun_today()

    run_app(platform, during)

    assert seen["without"] == (None, None) and seen["removed"] == (None, None)
    rise, sett = seen["with"]
    pattern = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}[+-]\d{2}:\d{2}"
    assert re.fullmatch(pattern, rise) and re.fullmatch(pattern, sett)
    assert rise < sett and rise[:10] == sett[:10]  # one local day, written in the zone of the place
    assert rise[-6:] in ("+01:00", "+02:00")


def test_a_saved_order_of_the_device_list_applies_at_once_and_survives_a_restart(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text("web:\n  enabled: false\n", "utf-8")
    seen = []

    async def order(app):
        section = (await app._master_data().read()).sections["device_order"]
        return AppStatus(app).device_order(), section.source, section.editable

    async def first(app):
        seen.append(await order(app))
        service = app._master_data()
        saved = await service.write(None, {"device_order": ["shelly", "meter"]})
        assert (saved.ok, saved.restart_required) == (True, False)
        named = await service.write(saved.revision, {"name": "Haus"})  # leaves the order alone
        assert named.ok
        seen.append(await order(app))

    async def second(app):
        seen.append(await order(app))

    run_app(platform, first)
    run_app(platform, second)

    stored = (["shelly", "meter"], "version", True)
    assert seen == [([], "default", True), stored, stored]


def test_an_order_in_the_file_is_shown_and_cannot_be_changed(tmp_path):
    platform = RecordingPlatform(tmp_path)
    (platform.config_dir / "confluxius.yaml").write_text(
        "web:\n  enabled: false\ndevice_order: [tasmota, meter]\n", "utf-8"
    )
    seen = {}

    async def during(app):
        service = app._master_data()
        section = (await service.read()).sections["device_order"]
        seen["section"] = (section.source, section.editable)
        seen["order"] = AppStatus(app).device_order()
        seen["write"] = (await service.write(None, {"device_order": []})).code

    run_app(platform, during)

    assert seen == {
        "section": ("yaml", False),
        "order": ["tasmota", "meter"],
        "write": "section_owned_by_yaml",
    }
