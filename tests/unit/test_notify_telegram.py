"""Messages over Telegram: the request, the answers, the search for a chat, and the token."""

import asyncio
import json
import logging

import pytest
from test_notify_ntfy import ntfy

from confluxius.config.notifications import TelegramTarget
from confluxius.notify_ntfy import SendError
from confluxius.notify_telegram import Bot, Chat, TelegramSender
from confluxius.notify_text import Message

TOKEN = "123456:ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghi"
TARGET = TelegramTarget(TOKEN, "-42", "Familie")
MESSAGE = Message("⚠ Dach antwortet nicht", "Seit 11:42 Uhr", 4)


class Api:
    """Answers each call with the next of its answers; notes what was asked."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.calls = []

    async def __call__(self, url, headers, body):
        self.calls.append((url, headers, json.loads(body)))
        answer = self.answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        status, content = answer
        return status, content if isinstance(content, bytes) else json.dumps(content).encode()


def ok(result=True):
    return 200, {"ok": True, "result": result}


def error(status, **parameters):
    content = {"ok": False, "error_code": status, "description": "geheime Beschreibung"}
    if parameters:
        content["parameters"] = parameters
    return status, content


def run(coroutine):
    return asyncio.run(coroutine)


def refused(api, call=lambda s: s.send(TARGET, MESSAGE)):
    with pytest.raises(SendError) as caught:
        run(call(TelegramSender("1.2.3", request=api)))
    return caught.value


def test_a_message_goes_to_the_chat():
    api = Api(ok({"message_id": 1}))
    run(TelegramSender("1.2.3", request=api).send(TARGET, MESSAGE))
    ((url, headers, body),) = api.calls
    assert url == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    assert headers["Content-Type"] == "application/json"
    assert headers["User-Agent"] == "confluxius/1.2.3"
    assert body == {"chat_id": -42, "text": "⚠ Dach antwortet nicht\n\nSeit 11:42 Uhr"}


def test_a_long_text_is_cut():
    api = Api(ok())
    run(TelegramSender("1", request=api).send(TARGET, Message("T", "x" * 5000)))
    assert len(api.calls[0][2]["text"]) == 4096


def test_the_check_asks_who_the_bot_is():
    api = Api(ok({"id": 1, "is_bot": True, "first_name": "PV", "username": "pv_bot"}))
    run(TelegramSender("1", request=api).check(TARGET))
    assert api.calls[0][0].endswith("/getMe")


@pytest.mark.parametrize(
    ("answer", "code", "temporary"),
    [
        (error(401), "notifications_token_invalid", False),
        (error(404), "notifications_token_invalid", False),
        (error(403), "notifications_chat_blocked", False),
        (error(400, migrate_to_chat_id=-100123), "notifications_chat_moved", False),
        (error(400), "notifications_chat_missing", False),
        (error(409), "notifications_bot_in_use", False),
        (error(429, retry_after=30), "notifications_busy", True),
        (error(502), "notifications_unreachable", True),
        ((200, b"kein json"), "notifications_rejected", True),
        ((200, {"result": 1}), "notifications_rejected", True),
        ((418, {"ok": False}), "notifications_rejected", False),
    ],
)
def test_the_answers(answer, code, temporary):
    problem = refused(Api(answer))
    assert (problem.code, problem.temporary) == (code, temporary)


def test_too_many_requests_names_the_wait():
    assert refused(Api(error(429, retry_after=30))).retry_after == 30
    assert refused(Api(error(429))).retry_after is None


@pytest.mark.parametrize("failure", [OSError("x"), TimeoutError(), ValueError("x")])
def test_a_failure_of_the_connection_is_temporary(failure):
    problem = refused(Api(failure))
    assert (problem.code, problem.temporary) == ("notifications_unreachable", True)


def test_without_a_token_nothing_is_asked():
    api = Api()
    problem = refused(api, lambda s: s.send(TelegramTarget("", "1", ""), MESSAGE))
    assert problem.code == "notifications_token_invalid"
    assert api.calls == []


def test_the_token_is_in_no_error_and_no_log(caplog):
    failure = OSError(f"https://api.telegram.org/bot{TOKEN}/sendMessage failed")
    with caplog.at_level(logging.DEBUG):
        problem = refused(Api(failure))
    assert TOKEN not in repr(problem) and TOKEN not in str(problem)
    assert problem.__cause__ is None and problem.__context__ is None
    assert TOKEN not in caplog.text
    assert "geheime" not in str(refused(Api(error(400))))


def test_against_a_real_server():
    answer = json.dumps({"ok": True, "result": {"message_id": 7}}).encode()
    with ntfy(200, body=answer) as (port, seen):
        sender = TelegramSender("1", api=f"http://127.0.0.1:{port}")
        run(sender.send(TARGET, MESSAGE))
    ((path, _, content),) = seen
    assert path == f"/bot{TOKEN}/sendMessage"
    assert json.loads(content)["chat_id"] == -42


def update(number, chat, kind="message"):
    return {"update_id": number, kind: {"chat": chat}}


ME = {"id": 1, "is_bot": True, "first_name": "PV Anlage", "username": "pv_bot"}
STEFAN = {"id": 7, "type": "private", "first_name": "Stefan", "last_name": "T"}
FAMILIE = {"id": -42, "type": "group", "title": "Familie"}


def test_the_chats_that_wrote_newest_first():
    updates = [
        update(1, STEFAN),
        update(2, FAMILIE, "my_chat_member"),
        update(3, STEFAN),
        update(4, {"id": -100, "type": "channel", "title": "Kanal"}),
        update(5, {"id": 9, "type": "private", "username": "anna"}),
        {"update_id": 6, "edited_message": {}},
    ]
    api = Api(ok(ME), ok(updates))
    bot, chats = run(TelegramSender("1", request=api).chats(TOKEN))
    assert bot == Bot("pv_bot", "PV Anlage")
    assert chats == [
        Chat("9", "private", "@anna"),
        Chat("7", "private", "Stefan T"),
        Chat("-42", "group", "Familie"),
    ]
    asked = api.calls[1]
    assert asked[0].endswith("/getUpdates")
    assert "offset" not in asked[2]  # nothing is confirmed
    assert asked[2]["allowed_updates"] == ["message", "my_chat_member"]


def member(number, chat, status):
    return {
        "update_id": number,
        "my_chat_member": {"chat": chat, "new_chat_member": {"status": status}},
    }


def test_a_chat_that_left_the_bot_is_not_offered():
    updates = [
        update(1, STEFAN),
        member(2, STEFAN, "kicked"),  # blocked the bot
        member(3, FAMILIE, "member"),
        member(4, FAMILIE, "left"),  # the bot was removed
        update(5, {"id": 9, "type": "private", "username": "anna"}),
        member(6, {"id": -5, "type": "group", "title": "Neu"}, "kicked"),
        member(7, {"id": -5, "type": "group", "title": "Neu"}, "member"),  # back again
    ]
    _, chats = run(TelegramSender("1", request=Api(ok(ME), ok(updates))).chats(TOKEN))
    assert chats == [Chat("-5", "group", "Neu"), Chat("9", "private", "@anna")]


def test_no_chats():
    assert run(TelegramSender("1", request=Api(ok(ME), ok([]))).chats(TOKEN))[1] == []


def test_a_bot_another_program_reads():
    problem = refused(Api(ok(ME), error(409)), lambda s: s.chats(TOKEN))
    assert problem.code == "notifications_bot_in_use"


def test_a_wrong_token_ends_the_search():
    api = Api(error(401))
    assert refused(api, lambda s: s.chats(TOKEN)).code == "notifications_token_invalid"
    assert len(api.calls) == 1


def test_an_answer_of_another_form_finds_nothing():
    api = Api(ok(ME), ok([{"update_id": 1, "message": {"chat": "kaputt"}}, "x"]))
    assert run(TelegramSender("1", request=api).chats(TOKEN))[1] == []
