"""The shared parts of the plugins that ask a device what it is (`plugin_api.learned`)."""

import asyncio
import logging
from types import SimpleNamespace

import pytest

from confluxius.core.clock import FakeClock
from confluxius.plugin_api import (
    CommunicationError,
    HttpResponse,
    PluginError,
    Quality,
    WriteRefused,
    WriteResult,
)
from confluxius.plugin_api.learned import (
    Rediscovery,
    check_write_status,
    json_document,
    write_with_deadline,
)


class Feed:
    def __init__(self):
        self.queue = asyncio.Queue()
        self.dropped = 0

    def __aiter__(self):
        return self

    async def __anext__(self):
        return await self.queue.get()

    def show(self, uid, quality):
        self.queue.put_nowait(SimpleNamespace(entity_uid=uid, quality=quality))


class Rig:
    """A `Rediscovery` whose device answers with `key`, or fails with `error`."""

    def __init__(self, **options):
        self.clock = FakeClock()
        self.feed = Feed()
        self.context = SimpleNamespace(
            plugin_id="lamp",
            sleep=self.clock.sleep,
            utc_now=self.clock.utc_now,
            subscribe_states=lambda: self.feed,
            log=logging.getLogger("lamp"),
        )
        self.key, self.error, self.asked = "a:1", None, 0
        self.known = Rediscovery(self.context, **options)

    async def learn(self):
        self.asked += 1
        if self.error is not None:
            raise self.error
        self.known.follow(self.key)


def play(scenario, **options):
    async def main():
        rig = Rig(**options)
        task = asyncio.ensure_future(rig.known.run(rig.learn))
        await rig.clock.advance(0)
        await scenario(rig)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(main())


@pytest.mark.parametrize(
    ("lost", "asked"), [((Quality.UNAVAILABLE,), 1), ((Quality.UNAVAILABLE, Quality.STALE), 2)]
)
def test_the_plugin_says_which_qualities_count_as_a_loss(lost, asked):
    async def scenario(rig):
        rig.feed.show("lamp:a%3A1:power", Quality.STALE)
        await rig.clock.advance(1)
        assert rig.asked == asked

    play(scenario, lost=lost)


def test_states_of_another_device_do_not_wake():
    async def scenario(rig):
        rig.feed.show("lamp:a%3A12:power", Quality.UNAVAILABLE)
        await rig.clock.advance(1)
        assert rig.asked == 1

    play(scenario)


def test_a_failure_is_kept_logged_once_and_tried_again(caplog):
    async def scenario(rig):
        rig.error = CommunicationError("response_timeout")
        rig.known.ask_again()
        await rig.clock.advance(1)
        assert rig.known.last_error == "response_timeout"
        await rig.clock.advance(10)
        await rig.clock.advance(30)
        assert rig.asked == 4
        rig.error = None
        await rig.clock.advance(60)
        assert rig.known.last_error is None

    play(scenario)
    assert caplog.messages.count("lamp_discovery_failed response_timeout") == 1


def test_an_unknown_error_leaves_only_its_type(caplog):
    async def scenario(rig):
        rig.error = RuntimeError("secret address")
        rig.known.ask_again()
        await rig.clock.advance(1)
        assert rig.known.last_error == "RuntimeError"

    play(scenario)
    assert "secret" not in caplog.text


def test_another_device_at_the_address_is_noted_without_its_key(caplog):
    async def scenario(rig):
        assert rig.known.device_changed is None
        rig.key = "b:2"
        rig.known.ask_again()
        await rig.clock.advance(1)
        assert rig.known.key == "b:2"
        assert rig.known.device_changed is not None

    play(scenario)
    assert "device_changed" in caplog.messages
    assert "b:2" not in caplog.text


def test_a_closed_instance_ends_the_run_without_an_error():
    async def main():
        rig = Rig()
        rig.error = PluginError("closed")
        await rig.known.run(rig.learn)
        assert rig.asked == 1

    asyncio.run(main())


@pytest.mark.parametrize(
    ("sent", "error"), [(False, WriteRefused), (True, TimeoutError)], ids=["unsent", "sent"]
)
def test_the_deadline_says_whether_the_device_may_have_acted(sent, error):
    async def main():
        clock = FakeClock()

        async def work(attempt):
            attempt.sent = sent
            await asyncio.Event().wait()

        context = SimpleNamespace(sleep=clock.sleep)
        task = asyncio.ensure_future(write_with_deadline(context, 10.0, work))
        await clock.advance(9)
        assert not task.done()
        await clock.advance(1)
        with pytest.raises(error, match="write_deadline"):
            await task

    asyncio.run(main())


def test_a_write_in_time_gives_its_result():
    async def main():
        async def work(attempt):
            return WriteResult(None)

        context = SimpleNamespace(sleep=FakeClock().sleep)
        assert await write_with_deadline(context, 10.0, work) == WriteResult(None)

    asyncio.run(main())


def answer(status, body=b"{}"):
    return HttpResponse(status=status, reason="", headers=(), body=body)


def test_a_json_object_is_returned():
    assert json_document(answer(200, b'{"a": 1}'), False) == {"a": 1}


@pytest.mark.parametrize(
    ("response", "credentials", "code"),
    [
        (answer(401), False, "auth_required"),
        (answer(401), True, "auth_failed"),
        (answer(500), False, "device_exception"),
        (answer(200, b"[]"), False, "frame_error"),
        (answer(200, b"{"), False, "frame_error"),
    ],
)
def test_any_other_answer_is_an_error_without_the_text_of_the_device(response, credentials, code):
    with pytest.raises(CommunicationError) as caught:
        json_document(response, credentials)
    assert caught.value.code == code
    assert caught.value.__context__ is None


@pytest.mark.parametrize(
    ("status", "credentials", "error", "code"),
    [
        (401, False, WriteRefused, "auth_required"),
        (401, True, WriteRefused, "auth_failed"),
        (429, False, WriteRefused, "rate_limited"),
        (404, False, WriteRefused, "device_rejected"),
        (500, False, CommunicationError, "device_exception"),
    ],
)
def test_only_a_sure_refusal_of_a_write_is_one(status, credentials, error, code):
    with pytest.raises(error, match=code):
        check_write_status(status, credentials)
    assert check_write_status(200, credentials) is None
