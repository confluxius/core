"""Reading, saving and testing the notifications, and the routes that do it."""

import asyncio
import logging
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest
from test_web_access import OPERATOR, VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.config.notifications import NotificationSettings, NtfyTarget, TelegramTarget
from confluxius.core.clock import FakeClock
from confluxius.core.outages import OpenOutage
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.integration_service import ChangeResult
from confluxius.notification_runtime import Device
from confluxius.notification_service import NotificationService
from confluxius.notify_delivery import DeliveryStatus
from confluxius.notify_ntfy import SendError
from confluxius.notify_telegram import Bot, Chat
from confluxius.web.api import create_app

URL = "/api/v1/notifications"
NOW = datetime(2026, 12, 17, 10, 42, tzinfo=UTC)
REFS = {"topic": {"$secret": "notifications_topic"}, "token": {"$secret": "notifications_token"}}


class Sections:
    def __init__(self):
        self.revision = 4
        self.content = {
            "notifications": {"enabled": True, "ntfy": {"server": "https://ntfy.sh", **REFS}},
            "integrations": [
                {"id": "dach"},
                {"id": "wr2", "availability": {"offline_at_night": False}},
                {
                    "id": "wr3",
                    "availability": {"offline_at_night": True, "after_sunset_minutes": -30},
                },
            ],
        }
        self.saved = []

    async def stored_section(self, name):
        return self.revision, self.content.get(name)

    async def save_section_with_secrets(self, name, value, fresh, base_revision):
        if base_revision != self.revision:
            return ChangeResult(False, "stale_revision", active=self.revision)
        self.saved.append((name, value, fresh.get("ntfy", {}), fresh.get("telegram", {})))
        return ChangeResult(True, None, None, self.revision + 1, False)


class Runtime:
    def __init__(self, clock):
        self.settings = NotificationSettings(
            True,
            15,
            frozenset({"dach", "weg"}),
            NtfyTarget("https://ntfy.sh", "geheimthema", "tk_geheim"),
        )
        self._clock = clock

    def devices(self):
        return [
            Device("dach", "Wechselrichter Dach", False, True),
            Device("wr2", "B", False, True),
            Device("wr3", "C", False, True),
            Device("zaehler", "Zähler", True, False),
        ]

    def open(self):
        return [
            OpenOutage("dach", "Wechselrichter Dach", "bus", self._clock.monotonic() - 60, True)
        ]

    def status(self):
        return DeliveryStatus(2, 1, NOW, "notifications_busy")

    def moment(self, value):
        return NOW - timedelta(seconds=self._clock.monotonic() - value)


class Sender:
    def __init__(self):
        self.sent = []
        self.error = None
        self.checked = []
        self.asked = []

    async def check(self, target):
        self.checked.append(target)
        if self.error is not None:
            raise self.error

    async def chats(self, token):
        self.asked.append(token)
        if self.error is not None:
            raise self.error
        return Bot("pv_bot", "PV"), [
            Chat("7", "private", "Stefan"),
            Chat("-42", "group", "Familie"),
        ]

    async def send(self, target, message):
        if self.error is not None:
            raise self.error
        self.sent.append((target, message.title))


class Bench:
    def __init__(self, owned=False):
        self.clock = FakeClock(NOW)
        self.sections, self.sender = Sections(), Sender()
        self.runtime = Runtime(self.clock)
        translator = Translator()
        translator.load_namespace("core", CORE_LOCALES)
        self.service = NotificationService(
            self.sections,
            self.runtime,
            self.sender,
            clock=self.clock,
            yaml_owned=lambda: owned,
            entries=lambda: {"zaehler": {"availability": {"offline_at_night": False}}},
            location_set=lambda: True,
            language=lambda: "de",
            translator=translator,
        )
        self.translator = translator


@pytest.fixture
def bench():
    return Bench()


def run(coro):
    return asyncio.run(coro)


def values(**over):
    base = {
        "enabled": True,
        "after_minutes": 15,
        "devices": ["dach"],
        "ntfy": {"server": "https://ntfy.sh"},
    }
    return {**base, **over}


def test_read(bench):
    doc = run(bench.service.read(True))
    assert doc["revision"] == 4
    assert (doc["from_yaml"], doc["enabled"], doc["after_minutes"]) == (False, True, 15)
    assert doc["location_set"] is True
    assert doc["ntfy"] == {
        "server": "https://ntfy.sh",
        "topic": "geheimthema",
        "topic_set": True,
        "token_set": True,
    }
    assert doc["outages"] == [
        {
            "id": "dach",
            "name": "Wechselrichter Dach",
            "since": "2026-12-17T10:41:00Z",
            "reported": True,
        }
    ]
    assert doc["delivery"] == {
        "waiting": 2,
        "dropped": 1,
        "last_delivered": "2026-12-17T10:42:00Z",
        "problem": "notifications_busy",
    }


def test_the_question_about_the_night(bench):
    devices = {d["id"]: d for d in run(bench.service.read(True))["devices"]}
    assert devices["dach"] == {
        "id": "dach",
        "name": "Wechselrichter Dach",
        "watched": True,
        "limited": False,
        "night": {"asked": True, "answer": None, "own_times": False, "editable": True},
    }
    assert devices["wr2"]["night"]["answer"] is False
    assert devices["wr3"]["night"]["answer"] is True
    assert devices["wr3"]["night"]["own_times"] is True
    meter = devices["zaehler"]  # from the file
    assert (meter["watched"], meter["limited"]) == (False, True)
    assert meter["night"] == {
        "asked": False,
        "answer": False,
        "own_times": False,
        "editable": False,
    }


def test_a_viewer_does_not_see_the_topic_and_nobody_the_token(bench):
    viewer, operator = run(bench.service.read(False)), run(bench.service.read(True))
    assert viewer["ntfy"]["topic"] is None
    assert viewer["ntfy"]["topic_set"] is True
    assert "geheimthema" not in str(viewer)
    assert "tk_geheim" not in str(operator)


def test_write_keeps_topic_and_token_that_are_not_named(bench):
    result = run(bench.service.write(4, values(devices=["zaehler", "dach", "dach"])))
    assert result.ok
    ((name, value, fresh, _),) = bench.sections.saved
    assert (name, fresh) == ("notifications", {})
    assert value == {
        "enabled": True,
        "after_minutes": 15,
        "backup": True,
        "devices": ["dach", "zaehler"],
        "channel": "ntfy",
        "ntfy": {"server": "https://ntfy.sh", **REFS},
        "telegram": {},
    }


def test_a_device_that_is_switched_off_just_now_stays_watched():
    """The page does not show it; saving must not end its watch without a word."""
    bench = Bench()
    bench.sections.content["integrations"].append({"id": "aus", "enabled": False})
    bench.runtime.settings = replace(
        bench.runtime.settings, devices=frozenset({"dach", "aus", "weg"})
    )
    assert run(bench.service.write(4, values(devices=["zaehler"]))).ok
    ((_, section, _, _),) = bench.sections.saved
    assert section["devices"] == ["aus", "zaehler"]  # "weg" was removed


def test_write_a_new_topic_and_no_token(bench):
    ntfy = {"server": "https://ntfy.sh", "topic": "neu", "token": None}
    assert run(bench.service.write(4, values(ntfy=ntfy))).ok
    ((_, value, fresh, _),) = bench.sections.saved
    assert fresh == {"topic": "neu"}
    assert value["ntfy"] == {"server": "https://ntfy.sh"}


def test_the_topic_that_is_stored_already_is_no_new_secret(bench):
    ntfy = {"server": "https://ntfy.sh", "topic": "geheimthema"}
    assert run(bench.service.write(4, values(ntfy=ntfy))).ok
    assert bench.sections.saved[0][2] == {}


def test_the_token_does_not_go_to_another_server(bench):
    ntfy = {"server": "https://ntfy.example", "topic": "neu"}
    assert run(bench.service.write(4, values(ntfy=ntfy))).ok
    assert "token" not in bench.sections.saved[0][1]["ntfy"]
    run(bench.service.test({"server": "https://ntfy.example"}))
    target, _ = bench.sender.sent[0]
    assert (target.topic, target.token) == ("geheimthema", "")


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"enabled": "ja"}, "enabled"),
        ({"after_minutes": 4}, "after_minutes"),
        ({"devices": "dach"}, "devices"),
        ({"devices": ["weg"]}, "devices"),
        ({"devices": [["x"]]}, "devices"),
        ({"ntfy": {"server": "ntfy.sh"}}, "ntfy.server"),
        ({"ntfy": {"server": 5}}, "ntfy.server"),
        ({"ntfy": {"server": "https://ntfy.sh", "topic": "a b"}}, "ntfy.topic"),
        ({"ntfy": {"server": "https://ntfy.sh", "topic": ""}}, "ntfy.topic"),
        ({"ntfy": {"server": "https://ntfy.sh", "topic": {"$secret": "x"}}}, "ntfy.topic"),
        ({"ntfy": {"server": "https://ntfy.sh", "token": "a b"}}, "ntfy.token"),
        ({"ntfy": {"server": "https://ntfy.sh", "mehr": 1}}, "ntfy.mehr"),
        ({"ntfy": "x"}, "ntfy"),
        ({"mehr": 1}, "mehr"),
    ],
)
def test_wrong_values_are_refused(bench, change, field):
    result = run(bench.service.write(4, values(**change)))
    assert (result.ok, result.code, result.field) == (False, "invalid_parameter", field)
    assert bench.sections.saved == []


def test_a_server_outside_the_home_network_is_refused_one_that_is_off_is_not(bench):
    ntfy = {"server": "http://ntfy.example"}
    bench.sender.error = SendError("notifications_address_not_allowed", False)
    assert run(bench.service.write(4, values(ntfy=ntfy))).code == (
        "notifications_address_not_allowed"
    )
    bench.sender.error = SendError("notifications_unreachable", True)
    assert run(bench.service.write(4, values(ntfy=ntfy))).ok


def test_the_section_of_the_file_is_not_changed():
    bench = Bench(owned=True)
    assert run(bench.service.read(True))["from_yaml"] is True
    assert run(bench.service.write(4, values())).code == "section_owned_by_yaml"


def test_a_trial_uses_what_was_typed_and_else_what_is_stored(bench):
    async def scenario():
        assert await bench.service.test({"server": "https://ntfy.sh"}) is None
        await bench.clock.advance(10)
        typed = {"server": "https://ntfy.sh", "topic": "neu", "token": "tk_2"}
        assert await bench.service.test(typed) is None

    run(scenario())
    assert [(t.topic, t.token) for t, _ in bench.sender.sent] == [
        ("geheimthema", "tk_geheim"),
        ("neu", "tk_2"),
    ]
    assert bench.sender.sent[0][1] == "confluxius: Testmeldung"


def test_a_trial_every_ten_seconds(bench):
    async def scenario():
        ntfy = {"server": "https://ntfy.sh"}
        assert (await bench.service.test({"server": "x"})).code == "invalid_parameter"
        assert await bench.service.test(ntfy) is None  # a refused one did not count
        await bench.clock.advance(9)
        assert (await bench.service.test(ntfy)).code == "notifications_test_limited"
        await bench.clock.advance(1)
        assert await bench.service.test(ntfy) is None

    run(scenario())


# -- the routes ---------------------------------------------------------------------------


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def app_of(bench):
    return create_app(
        FakeProvider(), bench.translator, auth=FakeGate(), notifications=bench.service
    )


def call(bench, method, path=URL, body=None, role=OPERATOR):
    async def go():
        return await request(app_of(bench), path, method=method, json=body, headers=bearer(role))

    return run(go())


def test_routes_for_an_operator(bench):
    assert call(bench, "GET").json()["ntfy"]["topic"] == "geheimthema"
    saved = call(bench, "PUT", body={"base_revision": 4, "settings": values()})
    assert (saved.status_code, saved.json()["revision"]) == (200, 5)
    tried = call(bench, "POST", f"{URL}/test", {"ntfy": {"server": "https://ntfy.sh"}})
    assert (tried.status_code, tried.json()) == (200, {"ok": True})
    again = call(bench, "POST", f"{URL}/test", {"ntfy": {"server": "https://ntfy.sh"}})
    assert (again.status_code, again.json()["error"]["code"]) == (429, "notifications_test_limited")


def test_a_viewer_reads_only(bench):
    read = call(bench, "GET", role=VIEWER)
    assert read.status_code == 200
    assert "geheimthema" not in read.text
    body = {"base_revision": 4, "settings": values()}
    assert call(bench, "PUT", body=body, role=VIEWER).status_code == 403
    tried = call(bench, "POST", f"{URL}/test", {"ntfy": {}}, role=VIEWER)
    assert tried.status_code == 403
    assert bench.sections.saved == []


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("notifications_unreachable", 502),
        ("notifications_busy", 502),
        ("notifications_refused", 502),
        ("notifications_rejected", 502),
        ("notifications_address_not_allowed", 422),
    ],
)
def test_a_trial_that_fails_says_why(bench, code, status):
    bench.sender.error = SendError(code, False)
    answer = call(bench, "POST", f"{URL}/test", {"ntfy": {"server": "https://ntfy.sh"}})
    assert (answer.status_code, answer.json()["error"]["code"]) == (status, code)
    assert answer.json()["error"]["message"] != code


@pytest.mark.parametrize(
    "body", [None, [], {}, {"settings": {}}, {"base_revision": -1, "settings": {}}]
)
def test_a_wrong_body_is_refused(bench, body):
    answer = call(bench, "PUT", body=body)
    assert (answer.status_code, answer.json()["error"]["code"]) == (422, "invalid_parameter")


def test_a_stale_revision_is_refused(bench):
    answer = call(bench, "PUT", body={"base_revision": 3, "settings": values()})
    assert (answer.status_code, answer.json()["error"]["code"]) == (409, "stale_revision")


def test_without_the_service(bench):
    app = create_app(FakeProvider(), bench.translator, auth=FakeGate())

    async def go():
        return await request(app, URL, headers=bearer(OPERATOR))

    assert run(go()).status_code == 503


def test_a_trial_is_logged(bench, caplog):
    async def scenario():
        assert await bench.service.test({"server": "https://ntfy.sh"}) is None
        await bench.clock.advance(10)
        bench.sender.error = SendError("notifications_refused", False)
        assert (await bench.service.test({"server": "https://ntfy.sh"})).code

    with caplog.at_level(logging.INFO, logger="confluxius"):
        run(scenario())
    assert "trial notification delivered" in caplog.text
    assert "trial notification not delivered: notifications_refused" in caplog.text
    assert "geheimthema" not in caplog.text


# -- Telegram -----------------------------------------------------------------------------

TOKEN = "123456:" + "B" * 35
TELEGRAM = TelegramTarget(TOKEN, "7", "Stefan")


def on_telegram(bench, target=TELEGRAM):
    bench.runtime.settings = replace(bench.runtime.settings, channel="telegram", telegram=target)
    bench.sections.content["notifications"] = {
        "enabled": True,
        "channel": "telegram",
        "ntfy": {"server": "https://ntfy.sh", **REFS},
        "telegram": {
            "token": {"$secret": "notifications_telegram_token"},
            "chat_id": target.chat_id,
            "chat_name": target.chat_name,
        },
    }


def test_read_names_the_way(bench):
    doc = run(bench.service.read(True))
    assert doc["channel"] == "ntfy"
    assert doc["telegram"] == {
        "token_set": False,
        "chat_id": "",
        "chat_set": False,
        "chat_name": "",
    }


def test_read_telegram_hides_the_token_and_from_a_viewer_the_chat(bench):
    on_telegram(bench)
    operator, viewer = run(bench.service.read(True)), run(bench.service.read(False))
    assert operator["channel"] == "telegram"
    assert operator["telegram"] == {
        "token_set": True,
        "chat_id": "7",
        "chat_set": True,
        "chat_name": "Stefan",
    }
    assert viewer["telegram"] == {
        "token_set": True,
        "chat_id": None,
        "chat_set": True,
        "chat_name": "Stefan",
    }
    assert TOKEN not in str(operator) + str(viewer)


def test_write_telegram_puts_the_token_in_the_secrets(bench):
    telegram = {"token": TOKEN, "chat_id": "7", "chat_name": "Stefan"}
    assert run(bench.service.write(4, values(channel="telegram", telegram=telegram))).ok
    ((_, value, fresh_ntfy, fresh_telegram),) = bench.sections.saved
    assert (fresh_ntfy, fresh_telegram) == ({}, {"token": TOKEN})
    assert value["channel"] == "telegram"
    assert value["telegram"] == {"chat_id": "7", "chat_name": "Stefan"}
    assert value["ntfy"] == {"server": "https://ntfy.sh", **REFS}  # kept for a switch back
    assert bench.sender.checked == [TelegramTarget(TOKEN, "7", "Stefan")]


def test_write_telegram_keeps_a_token_that_is_not_named(bench):
    on_telegram(bench)
    telegram = {"chat_id": "-42", "chat_name": "Familie"}
    assert run(bench.service.write(4, values(channel="telegram", telegram=telegram))).ok
    ((_, value, _, fresh),) = bench.sections.saved
    assert fresh == {}
    assert value["telegram"] == {
        "token": {"$secret": "notifications_telegram_token"},
        "chat_id": "-42",
        "chat_name": "Familie",
    }


def test_write_telegram_without_a_token(bench):
    on_telegram(bench)
    telegram = {"token": None, "chat_id": "7"}
    assert run(
        bench.service.write(4, values(enabled=False, channel="telegram", telegram=telegram))
    ).ok
    assert "token" not in bench.sections.saved[0][1]["telegram"]


def test_write_telegram_needs_a_chat(bench):
    telegram = {"token": TOKEN}
    result = run(bench.service.write(4, values(channel="telegram", telegram=telegram)))
    assert (result.code, result.field) == ("notifications_telegram_incomplete", "telegram.chat_id")


def test_write_telegram_needs_a_token(bench):
    telegram = {"chat_id": "7"}
    result = run(bench.service.write(4, values(channel="telegram", telegram=telegram)))
    assert (result.code, result.field) == ("notifications_telegram_incomplete", "telegram.token")


def test_route_of_an_incomplete_telegram(bench):
    settings = values(channel="telegram", telegram={"chat_id": "7"})
    answer = call(bench, "PUT", body={"base_revision": 4, "settings": settings})
    assert answer.status_code == 422
    error = answer.json()["error"]
    assert (error["code"], error["params"]["field"]) == (
        "notifications_telegram_incomplete",
        "telegram.token",
    )


def test_write_telegram_with_a_wrong_token_is_refused(bench):
    bench.sender.error = SendError("notifications_token_invalid", False)
    telegram = {"token": TOKEN, "chat_id": "7"}
    result = run(bench.service.write(4, values(channel="telegram", telegram=telegram)))
    assert result.code == "notifications_token_invalid"
    assert bench.sections.saved == []


def test_switching_off_telegram_asks_nobody(bench):
    telegram = {"chat_id": "7"}
    assert run(
        bench.service.write(4, values(enabled=False, channel="telegram", telegram=telegram))
    ).ok
    assert bench.sender.checked == []


def test_a_trial_over_telegram(bench):
    on_telegram(bench)
    assert run(bench.service.test({"channel": "telegram", "telegram": {"chat_id": "-42"}})) is None
    ((target, title),) = bench.sender.sent
    assert target == TelegramTarget(TOKEN, "-42", "")
    assert title == "confluxius: Testmeldung"


def test_a_trial_of_ntfy_in_the_old_form(bench):
    assert run(bench.service.test({"server": "https://ntfy.sh"})) is None
    assert bench.sender.sent[0][0].topic == "geheimthema"


def test_the_chats_with_the_stored_or_a_typed_token(bench):
    on_telegram(bench)
    found = run(bench.service.chats(None))
    assert found == {
        "bot": {"username": "pv_bot", "name": "PV"},
        "chats": [
            {"id": "7", "type": "private", "name": "Stefan"},
            {"id": "-42", "type": "group", "name": "Familie"},
        ],
    }
    run(bench.clock.advance(10))
    other = "99:" + "C" * 30
    run(bench.service.chats(other))
    assert bench.sender.asked == [TOKEN, other]


def test_the_chats_every_ten_seconds_and_with_reasons(bench):
    on_telegram(bench)
    run(bench.service.chats(None))
    assert run(bench.service.chats(None)).code == "notifications_test_limited"
    run(bench.clock.advance(10))
    bench.sender.error = SendError("notifications_bot_in_use", False)
    assert run(bench.service.chats(None)).code == "notifications_bot_in_use"


def test_the_chats_need_a_token(bench):
    assert run(bench.service.chats(None)).code == "notifications_token_invalid"
    assert run(bench.service.chats("kein token")).code == "invalid_parameter"
    assert bench.sender.asked == []


def test_route_of_the_chats(bench):
    on_telegram(bench)
    answer = call(bench, "POST", f"{URL}/telegram/chats", {})
    assert answer.status_code == 200
    assert answer.json()["chats"][0]["name"] == "Stefan"
    run(bench.clock.advance(10))
    bench.sender.error = SendError("notifications_token_invalid", False)
    refused = call(bench, "POST", f"{URL}/telegram/chats", {"token": TOKEN})
    assert (refused.status_code, refused.json()["error"]["code"]) == (
        422,
        "notifications_token_invalid",
    )
    assert call(bench, "POST", f"{URL}/telegram/chats", {"token": 5}).status_code == 422


def test_route_of_a_trial_over_telegram(bench):
    on_telegram(bench)
    answer = call(bench, "POST", f"{URL}/test", {"channel": "telegram", "telegram": {}})
    assert answer.status_code == 200
    assert isinstance(bench.sender.sent[0][0], TelegramTarget)


def test_only_an_operator_searches_chats():
    from confluxius.web.access import POLICY

    assert POLICY[("POST", "/api/v1/notifications/telegram/chats")] == "operator"


def own_server(bench):
    own = NtfyTarget("https://ntfy.example", "geheimthema", "tk_geheim")
    bench.runtime.settings = replace(bench.runtime.settings, target=own)


def test_a_change_without_the_ntfy_block_keeps_server_and_token(bench):
    own_server(bench)
    telegram = {"token": TOKEN, "chat_id": "7", "chat_name": "Stefan"}
    wanted = values(channel="telegram", telegram=telegram)
    del wanted["ntfy"]
    assert run(bench.service.write(4, wanted)).ok
    assert bench.sections.saved[0][1]["ntfy"] == {"server": "https://ntfy.example", **REFS}


def test_a_trial_without_the_ntfy_block_goes_to_the_stored_server(bench):
    own_server(bench)
    assert run(bench.service.test({"channel": "ntfy"})) is None
    ((target, _),) = bench.sender.sent
    assert target == NtfyTarget("https://ntfy.example", "geheimthema", "tk_geheim")


def test_a_trial_without_the_telegram_block_goes_to_the_stored_chat(bench):
    on_telegram(bench)
    assert run(bench.service.test({"channel": "telegram"})) is None
    assert bench.sender.sent[0][0] == TELEGRAM


def test_a_chat_id_as_a_number_is_taken(bench):
    telegram = {"token": TOKEN, "chat_id": -42, "chat_name": "Familie"}
    assert run(bench.service.write(4, values(channel="telegram", telegram=telegram))).ok
    assert bench.sections.saved[0][1]["telegram"]["chat_id"] == "-42"


def test_a_change_without_the_way_keeps_the_stored_one(bench):
    on_telegram(bench)
    assert run(bench.service.write(4, values())).ok
    assert bench.sections.saved[0][1]["channel"] == "telegram"
