"""The queue of the notifications: order, retry, expiry, a restart, and the state file."""

import asyncio
import itertools
import json
import logging
from datetime import UTC, datetime, timedelta

import pytest

from confluxius.config.notifications import NtfyTarget
from confluxius.core.clock import FakeClock
from confluxius.core.outages import OpenOutage, OutageNotice
from confluxius.notify_delivery import MAX_WAITING, Delivery
from confluxius.notify_ntfy import SendError
from confluxius.notify_text import Message

START = datetime(2026, 12, 17, 10, 0, tzinfo=UTC)
BUSY = SendError("notifications_busy", True)
REFUSED = SendError("notifications_refused", False)
HOUR = 3600.0


class Sender:
    """Takes a message, or fails with the errors it was given, one per call."""

    def __init__(self, clock):
        self.clock = clock
        self.errors = []
        self.always = None
        self.hold = None
        self.calls = []
        self.sent = []

    async def send(self, target, message):
        self.calls.append((self.clock.monotonic(), target.topic))
        if self.hold is not None:
            await self.hold.wait()
        error = self.errors.pop(0) if self.errors else self.always
        if error is not None:
            raise error
        self.sent.append(message.title)


class Bench:
    def __init__(self, path, clock=None):
        self.clock = clock or FakeClock(START)
        self.sender = Sender(self.clock)
        self.target = NtfyTarget("https://ntfy.sh", "geheimthema", "tk_geheim")
        self.delivery = Delivery(
            self.clock,
            self.sender,
            path / "notifications.json",
            target=lambda: self.target,
            compose=self.compose,
        )

    def compose(self, kind, notice):
        started = self.delivery.moment(notice.started)
        return Message(f"{kind} {'+'.join(notice.names)} {started:%d.%m. %H:%M}", "")

    def down(self, *instances):
        now = self.clock.monotonic()
        names = tuple(i.upper() for i in instances)
        return OutageNotice("down", instances, names, now, None, None)

    def up(self, *instances, started=None):
        now = self.clock.monotonic()
        names = tuple(i.upper() for i in instances)
        return OutageNotice("up", instances, names, now if started is None else started, now, None)

    def kinds(self):
        return [" ".join(t.split()[:2]) for t in self.sender.sent]


def bench(tmp_path, scenario, **kwargs):
    async def main():
        b = Bench(tmp_path, **kwargs)
        task = asyncio.create_task(b.delivery.run())
        try:
            await b.clock.advance(0)
            return await scenario(b)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    return asyncio.run(main())


def test_messages_are_delivered_in_order(tmp_path):
    async def scenario(b):
        b.delivery.add(b.down("a"))
        b.delivery.add(b.down("b"))
        await b.clock.advance(0)
        assert b.kinds() == ["down A", "down B"]
        status = b.delivery.status()
        assert (status.waiting, status.dropped, status.problem) == (0, 0, None)
        assert status.last_delivered == START

    bench(tmp_path, scenario)


def test_retries_after_1_2_4_minutes_up_to_an_hour(tmp_path):
    async def scenario(b):
        b.sender.always = BUSY
        b.delivery.add(b.down("a"))
        for _ in range(5 * 60):
            await b.clock.advance(60)
        times = [t for t, _ in b.sender.calls]
        gaps = [round((y - x) / 60) for x, y in itertools.pairwise(times)]
        assert gaps == [1, 2, 4, 8, 16, 32, 60, 60, 60]
        assert b.delivery.status().problem == "notifications_busy"
        assert b.delivery.status().waiting == 1

    bench(tmp_path, scenario)


def test_the_problem_ends_with_the_next_success(tmp_path):
    async def scenario(b):
        b.sender.errors = [BUSY]
        b.delivery.add(b.down("a"))
        await b.clock.advance(0)
        b.delivery.add(b.down("b"))
        await b.clock.advance(30)
        assert len(b.sender.calls) == 1  # a new message does not shorten the wait
        await b.clock.advance(30)
        assert b.kinds() == ["down A", "down B"]
        assert b.delivery.status().problem is None

    bench(tmp_path, scenario)


def test_a_refused_message_is_tried_hourly(tmp_path):
    async def scenario(b):
        b.sender.always = REFUSED
        b.delivery.add(b.down("a"))
        for _ in range(130):
            await b.clock.advance(60)
        assert len(b.sender.calls) == 3

    bench(tmp_path, scenario)


def test_target_changed_tries_at_once_with_the_new_target(tmp_path):
    async def scenario(b):
        b.sender.errors = [REFUSED]
        b.delivery.add(b.down("a"))
        await b.clock.advance(0)
        b.target = NtfyTarget("https://ntfy.sh", "neu")
        b.delivery.target_changed()
        assert b.delivery.status().problem is None
        await b.clock.advance(0)
        assert b.sender.calls[-1][1] == "neu"
        assert b.kinds() == ["down A"]

    bench(tmp_path, scenario)


def test_a_target_changed_during_a_request_is_tried_at_once(tmp_path):
    async def scenario(b):
        b.sender.hold = asyncio.Event()
        b.sender.errors = [REFUSED]
        b.delivery.add(b.down("a"))
        await b.clock.advance(0)
        b.delivery.target_changed()
        b.sender.hold.set()
        await b.clock.advance(0)
        assert b.kinds() == ["down A"]

    bench(tmp_path, scenario)


def test_a_message_expires_after_24_hours_and_is_counted(tmp_path):
    async def scenario(b):
        b.sender.always = BUSY
        b.delivery.add(b.down("a"))
        for _ in range(23 * 60 + 59):
            await b.clock.advance(60)
        assert b.delivery.status().waiting == 1
        await b.clock.advance(60)
        status = b.delivery.status()
        assert (status.waiting, status.dropped) == (0, 1)

    bench(tmp_path, scenario)


def test_the_51st_message_drops_the_oldest(tmp_path):
    async def scenario(b):
        b.sender.errors = [BUSY]
        for number in range(MAX_WAITING + 1):
            b.delivery.add(b.down(f"d{number}"))
        status = b.delivery.status()
        assert (MAX_WAITING, status.waiting, status.dropped) == (50, 50, 1)
        await b.clock.advance(60)
        await b.clock.advance(0)
        assert b.kinds()[0] == "down D1"

    bench(tmp_path, scenario)


def test_a_return_before_delivery_gives_one_message(tmp_path):
    async def scenario(b):
        b.sender.errors = [BUSY]
        b.delivery.add(b.down("a"))
        await b.clock.advance(30)
        b.delivery.add(b.up("a", started=b.clock.monotonic() - 30))
        await b.clock.advance(30)
        assert b.sender.sent == ["missed A 17.12. 10:00"]

    bench(tmp_path, scenario)


def test_one_of_two_returns_before_delivery(tmp_path):
    async def scenario(b):
        b.sender.errors = [BUSY]
        b.delivery.add(b.down("a", "b"))
        await b.clock.advance(0)
        b.delivery.add(b.up("a", "c"))
        await b.clock.advance(60)
        assert b.kinds() == ["down B", "missed A", "up C"]

    bench(tmp_path, scenario)


def test_a_return_while_the_outage_is_being_sent_is_a_message_of_its_own(tmp_path):
    async def scenario(b):
        b.sender.hold = asyncio.Event()
        b.delivery.add(b.down("a"))
        await b.clock.advance(0)
        b.delivery.add(b.up("a"))
        b.sender.hold.set()
        await b.clock.advance(0)
        assert b.kinds() == ["down A", "up A"]

    bench(tmp_path, scenario)


def test_clear_empties_the_queue(tmp_path):
    async def scenario(b):
        b.sender.hold = asyncio.Event()
        b.delivery.add(b.down("a"))
        b.delivery.add(b.down("b"))
        await b.clock.advance(0)
        b.delivery.clear()
        b.sender.hold.set()
        await b.clock.advance(0)
        assert b.delivery.status().waiting == 0
        assert b.kinds() == ["down A"]

    bench(tmp_path, scenario)


def test_a_restart_keeps_waiting_messages_and_reported_outages(tmp_path):
    async def before(b):
        b.sender.always = BUSY
        b.delivery.add(b.down("a"))
        outage = OpenOutage("a", "A", "bus", b.clock.monotonic() - 600, True)
        await b.delivery.save([outage])

    async def after(b):
        assert b.delivery.load() == [
            OpenOutage("a", "A", "bus", b.clock.monotonic() - 600 - 1800, True)
        ]
        b.delivery.target_changed()
        await b.clock.advance(0)
        assert b.sender.sent == ["down A 17.12. 10:00"]

    bench(tmp_path, before)
    bench(tmp_path, after, clock=FakeClock(START + timedelta(minutes=30)))


@pytest.mark.parametrize("off", [timedelta(days=-90), timedelta(hours=-6), timedelta(0)])
def test_times_survive_a_restart_whose_clock_is_set_later(tmp_path, off):
    """A Raspberry Pi has no clock of its own: after a power cut it starts with an old date."""

    async def before(b):
        b.sender.always = BUSY
        b.delivery.add(b.down("a"))
        outage = OpenOutage("b", "B", "bus", b.clock.monotonic(), True)
        await b.delivery.save([outage])

    async def after(b):
        (found,) = b.delivery.load()
        assert found.started <= b.clock.monotonic()
        b.sender.always = BUSY
        await b.clock.advance(30)
        b.clock.set_utc(START + timedelta(hours=7))  # the time service answers
        await b.delivery.save([found])
        assert b.delivery.moment(found.started) == START
        b.sender.always = None
        b.delivery.target_changed()
        await b.clock.advance(0)
        assert b.sender.sent == ["down A 17.12. 10:00"]

    async def once_more(b):
        (found,) = b.delivery.load()
        assert b.delivery.moment(found.started) == START

    bench(tmp_path, before)
    bench(tmp_path, after, clock=FakeClock(START + off))
    bench(tmp_path, once_more, clock=FakeClock(START + timedelta(hours=8)))


def test_a_message_saved_with_a_wrong_date_is_not_dropped(tmp_path):
    async def before(b):
        b.sender.always = BUSY
        b.delivery.add(b.down("a"))
        await b.delivery.save([])

    async def after(b):
        b.delivery.load()
        await b.clock.advance(0)
        assert b.kinds() == ["down A"]
        assert b.delivery.status().dropped == 0

    bench(tmp_path, before)
    bench(tmp_path, after, clock=FakeClock(START + timedelta(days=90)))


def test_restarts_do_not_start_the_24_hours_again(tmp_path):
    async def run(b):
        b.sender.always = BUSY
        if not b.delivery.load() and b.delivery.status().waiting == 0:
            b.delivery.add(b.down("a"))
        for _ in range(13):
            await b.clock.advance(HOUR)
            await b.delivery.save([])
        return b.delivery.status().waiting

    assert [bench(tmp_path, run) for _ in range(2)] == [1, 0]


def test_an_unexpected_error_does_not_end_the_delivery(tmp_path, caplog):
    async def scenario(b):
        b.sender.errors = [RuntimeError("geheimthema")]
        b.delivery.add(b.down("a"))
        await b.clock.advance(0)
        assert b.delivery.status().problem == "notifications_unreachable"
        await b.clock.advance(60)
        assert b.kinds() == ["down A"]

    bench(tmp_path, scenario)
    assert "RuntimeError" in caplog.text
    assert "geheimthema" not in caplog.text


def test_after_switching_off_nothing_of_a_failure_is_left(tmp_path):
    async def scenario(b):
        b.sender.errors = [REFUSED]
        b.delivery.add(b.down("a"))
        await b.clock.advance(0)
        b.sender.hold = asyncio.Event()
        b.sender.errors = [REFUSED]
        b.delivery.target_changed()
        await b.clock.advance(0)
        b.delivery.clear()  # while a request is running
        b.sender.hold.set()
        await b.clock.advance(0)
        assert b.delivery.status().problem is None
        b.delivery.add(b.down("b"))
        await b.clock.advance(0)
        assert b.kinds() == ["down B"]

    bench(tmp_path, scenario)


def test_a_clock_jump_changes_neither_expiry_nor_the_times(tmp_path):
    async def scenario(b):
        b.sender.errors = [BUSY]
        b.delivery.add(b.down("a"))
        await b.clock.advance(0)
        b.clock.set_utc(b.clock.utc_now() + timedelta(days=90))  # the time service answers at last
        await b.clock.advance(60)
        assert b.delivery.status().dropped == 0
        assert b.sender.sent == ["down A 17.03. 10:00"]

    bench(tmp_path, scenario)


def test_a_damaged_file_is_an_empty_state(tmp_path, caplog):
    for text in ("{", "[]", '{"version": 1, "outages": [{}], "queue": []}', '{"version": 9}'):
        (tmp_path / "notifications.json").write_text(text, encoding="utf-8")
        caplog.clear()

        async def scenario(b):
            assert b.delivery.load() == []
            assert b.delivery.status().waiting == 0

        bench(tmp_path, scenario)
        assert len(caplog.records) == 1


def test_no_file_is_no_warning(tmp_path, caplog):
    async def scenario(b):
        assert b.delivery.load() == []

    bench(tmp_path, scenario)
    assert caplog.records == []


def test_an_unchanged_state_is_not_written_again(tmp_path):
    path = tmp_path / "notifications.json"

    async def scenario(b):
        await b.delivery.save([])
        assert not path.exists()  # nothing to keep: no file
        outage = OpenOutage("a", "A", "bus", b.clock.monotonic(), True)
        await b.delivery.save([outage])
        assert path.exists()
        path.unlink()
        await b.clock.advance(600)
        await b.delivery.save([outage])
        assert not path.exists()
        b.clock.set_utc(
            b.clock.utc_now() + timedelta(days=90)
        )  # the times in the file would be wrong now
        await b.delivery.save([outage])
        assert path.exists()
        await b.delivery.save([])
        assert json.loads(path.read_text(encoding="utf-8"))["outages"] == []

    bench(tmp_path, scenario)


def test_a_write_error_does_not_stop_delivery(tmp_path, caplog):
    caplog.set_level(logging.WARNING)

    async def scenario(b):
        outage = OpenOutage("a", "A", "bus", b.clock.monotonic(), True)
        (tmp_path / "notifications.json").mkdir()
        await b.delivery.save([outage])
        await b.delivery.save([outage])
        assert len(caplog.records) == 1
        (tmp_path / "notifications.json").rmdir()
        await b.delivery.save([outage])
        assert (tmp_path / "notifications.json").is_file()
        assert sorted(p.name for p in tmp_path.iterdir()) == ["notifications.json"]

    bench(tmp_path, scenario)


def test_the_file_holds_no_topic_and_no_token(tmp_path):
    async def scenario(b):
        b.sender.always = BUSY
        b.delivery.add(b.down("a"))
        await b.clock.advance(0)
        await b.delivery.save([])

    bench(tmp_path, scenario)
    assert "geheim" not in (tmp_path / "notifications.json").read_text(encoding="utf-8")


def test_an_outage_told_with_its_end_is_logged_as_one(tmp_path, caplog):
    async def scenario(b):
        b.sender.errors = [BUSY]
        b.delivery.add(b.down("a", "b"))
        await b.clock.advance(0)
        b.delivery.add(b.up("a", "b"))
        await b.clock.advance(60)

    with caplog.at_level(logging.INFO, logger="confluxius.notify_delivery"):
        bench(tmp_path, scenario)
    assert "notification delivered: outage and return of a, b" in caplog.text
    assert "geheimthema" not in caplog.text


def test_a_wait_the_server_asks_for_is_kept(tmp_path):
    async def scenario(b):
        b.sender.errors = [SendError("notifications_busy", True, retry_after=300)]
        b.delivery.add(b.down("a"))
        await b.clock.advance(0)
        await b.clock.advance(299)
        assert len(b.sender.calls) == 1
        await b.clock.advance(1)
        assert b.kinds() == ["down A"]

    bench(tmp_path, scenario)


def test_a_wait_the_server_asks_for_is_at_most_an_hour(tmp_path):
    async def scenario(b):
        b.sender.errors = [SendError("notifications_busy", True, retry_after=99999)]
        b.delivery.add(b.down("a"))
        await b.clock.advance(0)
        await b.clock.advance(HOUR)
        assert b.kinds() == ["down A"]

    bench(tmp_path, scenario)
