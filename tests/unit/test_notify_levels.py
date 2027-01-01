"""Messages about the level of a battery group: one per level, none twice, none for nothing."""

import asyncio
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from confluxius.config.notifications import NotificationSettings, NtfyTarget
from confluxius.core.clock import FakeClock
from confluxius.core.levels import GroupLevel, LevelNotice
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.notification_runtime import NotificationRuntime, PlatformFacts
from confluxius.notify_delivery import Delivery
from confluxius.notify_ntfy import SendError
from confluxius.notify_text import Message, level_message

START = datetime(2026, 12, 28, 10, 0, tzinfo=UTC)
GROUP = GroupLevel(
    instance="bank",
    setup="s1",
    notify=True,
    level="ok",
    name="Victron-Speicher",
    reference_name="SmartShunt",
    reference="81.0",
    soc="68.0",
    deviation="13.0",
    hint="5",
    warning="10",
    clear="3",
    minutes=30,
)


class Bench:
    def __init__(self, folder):
        self.clock = FakeClock(START)
        self.groups = {"bank": GROUP}
        self.sent = []
        self.error = None
        self.hold = None
        self.file = folder / "notifications.json"
        self.tasks = []

    def devices(self):
        return []

    def observe(self, instances):
        return []

    def levels(self):
        return list(self.groups.values())

    async def send(self, target, message):
        if self.hold is not None:
            await self.hold.wait()
        if self.error is not None:
            raise self.error
        self.sent.append(message.title)

    def settings(self, enabled=True):
        target = NtfyTarget("https://ntfy.sh", "thema", None)
        return NotificationSettings(enabled, 15, frozenset(), target)

    async def start(self, **settings):
        self.runtime = NotificationRuntime(
            self.clock,
            self,
            lambda target: Delivery(
                self.clock,
                self,
                self.file,
                target=target,
                compose=lambda kind, n: Message(f"{n.before}>{n.level}", ""),
            ),
            self.settings(**settings),
            fallback_name=lambda: "Gerät",
        )
        self.tasks = [
            asyncio.create_task(self.runtime.run()),
            asyncio.create_task(self.runtime.deliver()),
        ]
        await self.clock.advance(0)
        await asyncio.sleep(0.02)  # the file is written in a thread

    async def stop(self):
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    async def level(self, level, **more):
        self.groups["bank"] = replace(GROUP, level=level, **more)
        await self.clock.advance(5)
        await asyncio.sleep(0.02)


def play(tmp_path, scenario, **settings):
    async def main():
        b = Bench(tmp_path)
        await b.start(**settings)
        try:
            await scenario(b)
        finally:
            await b.stop()

    asyncio.run(main())


def test_one_message_per_level(tmp_path):
    async def scenario(b):
        for level in ("ok", "hint", "hint", "warning", "warning", "ok", "ok"):
            await b.level(level)
        assert b.sent == ["ok>hint", "hint>warning", "warning>ok"]

    play(tmp_path, scenario)


def test_nothing_twice_after_a_restart(tmp_path):
    async def scenario(b):
        await b.level("warning")
        await b.stop()
        await b.start()
        await b.level("", soc=None, reference=None, deviation=None)  # says nothing yet
        await b.level("warning")
        assert b.sent == ["ok>warning"]
        await b.level("ok")
        assert b.sent == ["ok>warning", "warning>ok"]

    play(tmp_path, scenario)


def test_another_setup_is_silent(tmp_path):
    async def scenario(b):
        await b.level("warning")
        await b.level("ok", setup="s2")
        await b.level("ok", setup="s2")
        assert b.sent == ["ok>warning"]
        await b.level("hint", setup="s2")
        assert b.sent[1:] == ["ok>hint"]

    play(tmp_path, scenario)


def test_untold_warning_and_its_end_cancel_each_other(tmp_path):
    async def scenario(b):
        b.error = SendError("notifications_unreachable", True)
        await b.level("warning")
        assert b.runtime.status().waiting == 1
        await b.level("ok")
        assert b.runtime.status().waiting == 0
        b.error = None
        await b.clock.advance(7200)
        assert b.sent == []

    play(tmp_path, scenario)


def test_a_told_hint_still_gets_its_all_clear(tmp_path):
    async def scenario(b):
        await b.level("hint")
        b.error = SendError("notifications_unreachable", True)
        await b.level("warning")
        await b.level("ok")
        b.error = None
        await b.clock.advance(7200)
        assert b.sent == ["ok>hint", "hint>ok"]

    play(tmp_path, scenario)


def test_an_untold_hint_gives_way_to_the_warning(tmp_path):
    async def scenario(b):
        b.error = SendError("notifications_unreachable", True)
        await b.level("hint")
        await b.level("warning")
        b.error = None
        await b.clock.advance(7200)
        assert b.sent == ["ok>warning"]

    play(tmp_path, scenario)


def test_a_message_in_flight_is_not_taken_back(tmp_path):
    async def scenario(b):
        b.hold = asyncio.Event()
        await b.level("warning")
        await b.level("ok")
        b.hold.set()
        await b.clock.advance(5)
        assert b.sent == ["ok>warning", "warning>ok"]

    play(tmp_path, scenario)


def test_another_setup_takes_back_what_was_not_told(tmp_path):
    async def scenario(b):
        b.error = SendError("notifications_unreachable", True)
        await b.level("warning")
        await b.level("ok", setup="s2")
        assert b.runtime.status().waiting == 0

    play(tmp_path, scenario)


def test_switched_off_for_the_group(tmp_path):
    async def scenario(b):
        await b.level("warning", notify=False)
        assert b.sent == []
        await b.level("warning")  # switched on while it lasts
        assert b.sent == ["ok>warning"]
        await b.level("warning", notify=False)
        await b.level("ok")
        assert b.sent == ["ok>warning"]

    play(tmp_path, scenario)


def test_switched_off_for_all(tmp_path):
    async def scenario(b):
        await b.level("warning")
        assert b.sent == []
        b.runtime.apply(b.settings())
        await b.level("warning")
        assert b.sent == ["ok>warning"]

    play(tmp_path, scenario, enabled=False)


def test_removed_group(tmp_path):
    async def scenario(b):
        await b.level("warning")
        assert json.loads(b.file.read_text())["levels"] == [
            {"instance": "bank", "setup": "s1", "level": "warning"}
        ]
        b.groups.clear()
        await b.clock.advance(5)
        await asyncio.sleep(0.02)
        assert json.loads(b.file.read_text())["levels"] == []
        await b.level("ok")
        assert b.sent == ["ok>warning"]

    play(tmp_path, scenario)


def test_a_waiting_message_survives_a_restart(tmp_path):
    async def scenario(b):
        b.error = SendError("notifications_unreachable", True)
        await b.level("warning")
        await b.stop()
        b.error = None
        await b.start()
        await b.clock.advance(5)
        assert b.sent == ["ok>warning"]

    play(tmp_path, scenario)


def test_an_old_state_file_keeps_its_outages(tmp_path):
    old = {
        "version": 1,
        "outages": [
            {"instance": "a", "name": "Dach", "group": "bus", "started": START.isoformat()}
        ],
        "queue": [],
    }
    (tmp_path / "notifications.json").write_text(json.dumps(old), encoding="utf-8")
    b = Bench(tmp_path)
    delivery = Delivery(b.clock, b, b.file, target=lambda: None, compose=lambda kind, n: None)
    (outage,) = delivery.load()
    assert (outage.name, delivery.told_levels) == ("Dach", {})


# --- the text ---


def notice(level="warning", **more):
    given = {
        "instance": "bank", "name": "Victron-Speicher", "level": level, "before": "ok",
        "reference_name": "SmartShunt", "reference": "81.0", "soc": "68.0", "deviation": "13.0",
        "limit": "10", "minutes": 30, "at": 0.0,
    }  # fmt: skip
    return LevelNotice(**{**given, **more})


def text(given, language="de", late=timedelta(0)):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    return level_message(
        given, at=START, now=START + late, zone=UTC, language=language, translator=translator
    )


def test_the_warning_reads_like_the_design():
    message = text(notice())
    assert message == Message(
        "Victron-Speicher: Ladezustand weicht ab",
        "SmartShunt 81 %, Akkus zusammen 68 %. Der Shunt zeigt 13 Prozentpunkte mehr, seit "
        "mindestens 30 Minuten 10 oder mehr. Welcher Wert stimmt, kann confluxius nicht sagen.",
        4,
    )


def test_less_than_the_batteries_and_with_a_comma():
    message = text(notice("hint", deviation="-6.5", reference="61.5", limit="5"))
    assert "SmartShunt 61,5 %" in message.body
    assert "Der Shunt zeigt 6,5 Prozentpunkte weniger, " in message.body
    assert message.priority == 3 and message.title != text(notice()).title


def test_all_clear():
    message = text(notice("ok", before="warning", limit="3", deviation="1.0"))
    assert message.title == "Victron-Speicher: Ladezustand passt wieder"
    assert message.body.endswith("Die Abweichung liegt wieder unter 3 Prozentpunkten.")
    assert message.priority == 3


def test_without_numbers():
    gone = {"reference": None, "soc": None, "deviation": None}
    for level in ("hint", "warning", "ok"):
        for language in ("de", "en"):
            body = text(notice(level, **gone), language).body
            assert "None" not in body and "notify." not in body and "10" in body


def test_a_late_message_tells_when():
    assert "Stand: 10:00 Uhr" in text(notice(), late=timedelta(hours=2)).body
    assert "Stand" not in text(notice(), late=timedelta(minutes=2)).body


def test_english():
    message = text(notice(deviation="13.5"), "en")
    assert "13.5 percentage points more" in message.body
    assert message.title == "Victron-Speicher: state of charge deviates"


# --- what the platform knows ---


def facts(entries, said, devices):
    registry = SimpleNamespace(
        device=lambda uid: devices[uid],
        entity=lambda uid: SimpleNamespace(device_uid=uid.rsplit(":", 1)[0]),
        entities=lambda uid: [],
    )
    host = SimpleNamespace(
        describe=lambda i: said.get(i, {}),
        devices_of=lambda i: tuple(u for u, d in devices.items() if d.instance == i),
    )
    return PlatformFacts(
        FakeClock(START), host=host, resources=None, registry=registry, states=None,
        entries=lambda: entries, language=lambda: "de",
    )  # fmt: skip


def device(name, instance):
    return SimpleNamespace(
        name=name, instance=instance, device_key="HQ123456", manufacturer="Victron", model="Shunt"
    )


SETTINGS = {"batteries": [{"soc": "a:b:soc", "capacity_ah": 1}], "reference": "victron:s:soc"}
SAID = {
    "setup": "s1", "notify": True, "level": "warning", "level_since": None, "soc": "68.0",
    "reference": "81.0", "deviation": "13.0", "gaps": [],
}  # fmt: skip


def test_the_groups_of_the_platform():
    entries = {
        "bank": {
            "id": "bank",
            "plugin": "battery_group",
            "title": "Speicher",
            "settings": SETTINGS,
        },
        "s": {"id": "s", "plugin": "victron"},
    }
    devices = {"victron:s": device("SmartShunt HQ123456", "s")}
    (found,) = facts(entries, {"bank": SAID}, devices).levels()
    assert found == replace(
        GROUP, name="Speicher", level="warning", reference_name="SmartShunt"
    )  # the serial number stays at home
    (silent,) = facts(entries, {}, devices).levels()
    assert (silent.instance, silent.level) == ("bank", "")


@pytest.mark.parametrize("settings", [None, {"batteries": 3}])
def test_a_group_that_cannot_be_read_stops_nothing(settings, caplog):
    entries = {"bank": {"id": "bank", "plugin": "battery_group", "settings": settings}}
    (found,) = facts(entries, {"bank": SAID}, {}).levels()
    assert found.level in ("", "warning")
