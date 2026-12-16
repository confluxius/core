import asyncio
import dataclasses
import json
import logging
from decimal import Decimal
from pathlib import Path

import pytest

import confluxius.integrations.meter.anonymize as meter_anonymize
import confluxius.integrations.meter.feedback as meter_feedback
import confluxius.integrations.meter.plugin as meter_plugin
from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.registry import Registry, entity_uid
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.integrations.meter.anonymize import anonymize_sml_frame
from confluxius.integrations.meter.catalog import point_name
from confluxius.integrations.meter.plugin import MeterIntegration
from confluxius.integrations.meter.sml import SmlFramer, parse_sml
from confluxius.plugin_api import CommunicationError, PluginError, PluginKind, Quality
from confluxius.plugins.context import HostContext

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "meter"
START = bytes.fromhex("1b1b1b1b01010101")


def first_frame(name):
    """The first telegram of a fixture on the wire (some fixtures hold several, with rising
    counters: repeating all of them would look like a counter running backwards)."""
    return START + (FIXTURES / name).read_bytes().split(START)[1]


BASIC = first_frame("sml_basic.bin")
FULL = first_frame("sml_full.bin")
P_IMPORT = point_name("1-0:1.8.0*255")
P_POWER = point_name("1-0:16.7.0*255")
D0_TELEGRAM = (
    b"/ISK5MT174-0001\r\n\r\n1-0:1.8.0*255(001234.5*kWh)\r\n1-0:16.7.0*255(000123*W)\r\n!\r\n"
)


class FakeStream:
    """The receiver side of a stream resource: chunks the test pushes, one claim at a time."""

    def __init__(self) -> None:
        self.queue: asyncio.Queue = asyncio.Queue()
        self.attachments = 0
        self.busy = 0  # claims that are refused with `stream_busy`
        self.errors = []  # raised by the next iterations

    def stream(self):
        return self

    async def __aenter__(self):
        self.attachments += 1
        return self

    async def __aexit__(self, *exc_info):
        return None

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.errors:
            raise self.errors.pop(0)
        if self.busy:
            self.busy -= 1
            raise CommunicationError("stream_busy")
        item = await self.queue.get()
        if item is None:
            raise CommunicationError("closed")
        if item == b"":
            raise StopAsyncIteration
        return item


class Rig:
    def __init__(self, settings=None, format_id=None, instance_id="m1"):
        self.clock = FakeClock()
        bus = EventBus()
        registry = Registry(default_catalog())
        sources = SourceSelector(self.clock, bus, hold_seconds=60)
        self.states = StateManager(self.clock, bus, observer=sources.observe)
        self.connection = FakeStream()
        self.context = HostContext(
            plugin_id="meter",
            instance_id=instance_id,
            settings={"intervals": {}, **(settings or {})},
            profiles=(),
            kind=PluginKind.DEVICE,
            clock=self.clock,
            bus=bus,
            registry=registry,
            states=self.states,
            sources=sources,
            connection=self.connection,
        )
        self.registered = []
        self.published = []
        register, publish = self.context.register_device, self.context.publish

        def spy_register(discovery):
            self.registered.append(discovery)
            return register(discovery)

        def spy_publish(key, point, value, **kwargs):
            self.published.append((self.clock.monotonic(), key, point, value, kwargs))
            return publish(key, point, value, **kwargs)

        self.context.register_device = spy_register
        self.context.publish = spy_publish
        self.plugin = MeterIntegration()
        self.task = None

    async def start(self):
        await self.plugin.setup(self.context)
        self.task = asyncio.ensure_future(self.plugin.run())
        await self.clock.advance(0)

    async def send(self, data):
        self.connection.queue.put_nowait(data)
        await self.clock.advance(0)

    async def tick(self, seconds):
        await self.clock.advance(seconds)

    async def stop(self):
        self.connection.queue.put_nowait(None)
        await self.clock.advance(0)
        await asyncio.wait_for(self.task, 5)

    def count(self, point, quality=None):
        return sum(
            1
            for _t, _k, p, _v, kw in self.published
            if p == point and (quality is None or kw.get("quality", Quality.VALID) is quality)
        )

    def quality(self, key, point):
        return self.states.get(entity_uid("meter", key, point)).quality


def run(scenario):
    asyncio.run(scenario())


@pytest.fixture
def server_id(monkeypatch):
    """Parse as usual but with a chosen server id (the fixtures carry different ones)."""
    chosen = {"id": "AA"}
    real = parse_sml

    def patched(frame):
        return dataclasses.replace(real(frame), server_id=chosen["id"])

    monkeypatch.setattr(meter_plugin, "parse_sml", patched)
    return chosen


def sml_key(data):
    return parse_sml(SmlFramer().feed(data)[0]).server_id


def test_discovers_entities_from_first_telegram():
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(FULL)
        (discovery,) = rig.registered
        assert len(discovery.entities) == 18
        assert discovery.device_key == sml_key(FULL)
        assert discovery.push_interval_seconds == 10
        await rig.stop()

    run(scenario)


def test_rediscovery_adds_points(server_id):
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(BASIC)
        await rig.tick(1)
        await rig.send(FULL)
        assert [len(d.entities) for d in rig.registered] == [2, 18]
        await rig.stop()

    run(scenario)


def test_publish_is_throttled():
    async def scenario():
        rig = Rig()
        await rig.start()
        for _ in range(60):
            await rig.send(FULL)
            await rig.tick(1)
        assert rig.count(P_IMPORT) == 6
        assert rig.count(P_POWER) == 6
        await rig.stop()

    run(scenario)


def test_silence_marks_unavailable():
    async def scenario():
        rig = Rig({"silence_seconds": 30})
        await rig.start()
        await rig.send(BASIC)
        key = sml_key(BASIC)
        await rig.tick(29)
        assert rig.count(P_IMPORT, Quality.UNAVAILABLE) == 0
        await rig.tick(2)
        assert rig.count(P_IMPORT, Quality.UNAVAILABLE) == 1
        assert rig.quality(key, P_IMPORT) is Quality.UNAVAILABLE
        await rig.tick(60)
        assert rig.count(P_IMPORT, Quality.UNAVAILABLE) == 1  # once per outage
        await rig.send(BASIC)
        assert rig.quality(key, P_IMPORT) is Quality.VALID
        await rig.stop()

    run(scenario)


def test_silence_is_logged_without_id(caplog):
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(BASIC)
        await rig.tick(40)
        await rig.stop()

    with caplog.at_level(logging.DEBUG):
        run(scenario)
    messages = [r.getMessage() for r in caplog.records if r.name.startswith("confluxius.plugin")]
    assert messages == ["meter_silent"]


def test_meter_changed(server_id, caplog):
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(BASIC)
        server_id["id"] = "BB-SECRET"
        await rig.send(BASIC)
        assert [d.device_key for d in rig.registered] == ["AA", "BB-SECRET"]
        await rig.stop()

    with caplog.at_level(logging.DEBUG):
        run(scenario)
    messages = [r.getMessage() for r in caplog.records if r.name.startswith("confluxius.plugin")]
    assert messages == ["meter_changed"]


def test_unexpected_server_id_warns(server_id, caplog):
    async def scenario():
        rig = Rig({"server_id": "WANTED"})
        await rig.start()
        await rig.send(BASIC)
        await rig.send(BASIC)
        assert len(rig.registered) == 1
        await rig.stop()

    with caplog.at_level(logging.DEBUG):
        run(scenario)
    messages = [r.getMessage() for r in caplog.records if r.name.startswith("confluxius.plugin")]
    assert messages == ["meter_changed"]


def test_gap_then_resume():
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(BASIC)
        key = sml_key(BASIC)
        await rig.tick(40)
        assert rig.quality(key, P_IMPORT) is Quality.UNAVAILABLE
        await rig.send(BASIC)
        assert rig.quality(key, P_IMPORT) is Quality.VALID
        assert rig.connection.attachments == 1
        assert len(rig.registered) == 1
        await rig.stop()

    run(scenario)


def test_alternating_datasets_no_churn(server_id):
    async def scenario():
        rig = Rig()
        await rig.start()
        for i in range(120):
            await rig.send(BASIC if i % 2 else FULL)
            await rig.tick(1)
        assert [len(d.entities) for d in rig.registered] == [18]
        await rig.stop()

        rig = Rig()
        await rig.start()
        for i in range(120):
            await rig.send(FULL if i % 2 else BASIC)
            await rig.tick(1)
        assert [len(d.entities) for d in rig.registered] == [2, 18]
        await rig.stop()

    run(scenario)


def test_missing_point_orphaned_after_grace(server_id):
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(FULL)
        for _ in range(9):  # missing for 9 telegrams: not enough
            await rig.tick(10)
            await rig.send(BASIC)
        assert [len(d.entities) for d in rig.registered] == [18]  # 90 s but only 9 telegrams
        await rig.tick(1)
        await rig.send(BASIC)  # the 10th
        assert [len(d.entities) for d in rig.registered] == [18, 2]
        await rig.stop()

    run(scenario)


def test_missing_point_kept_while_telegrams_are_fast(server_id):
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(FULL)
        for _ in range(30):  # 30 telegrams in 30 s: enough telegrams, not enough time
            await rig.tick(1)
            await rig.send(BASIC)
        assert len(rig.registered) == 1
        for _ in range(31):
            await rig.tick(1)
            await rig.send(BASIC)
        assert [len(d.entities) for d in rig.registered] == [18, 2]
        await rig.stop()

    run(scenario)


def test_per_point_interval_not_stale():
    async def scenario():
        rig = Rig({"intervals": {"1-0:1.8.0*255": 300}})
        await rig.start()
        await rig.send(BASIC)
        key = sml_key(BASIC)
        (discovery,) = rig.registered
        assert [(g.name, g.interval_seconds) for g in discovery.read_groups] == [(P_IMPORT, 300)]
        for _ in range(60):
            await rig.tick(1)
            await rig.send(BASIC)
        assert rig.count(P_IMPORT) == 1  # own interval: not republished within 300 s
        assert rig.quality(key, P_IMPORT) is Quality.VALID
        assert rig.count(point_name("1-0:2.8.0*255")) == 7  # t = 0, 10, ... 60
        await rig.stop()

    run(scenario)


def test_auto_detects_d0(caplog):
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(b"noise")
        await rig.send(D0_TELEGRAM)
        (discovery,) = rig.registered
        assert discovery.device_key == "m1:ISK5MT174-0001"  # no meter number in the telegram
        assert discovery.manufacturer == "Iskraemeco"
        assert {e.point for e in discovery.entities} == {P_IMPORT, P_POWER}
        await rig.stop()

    run(scenario)


def test_forced_format_ignores_the_other():
    async def scenario():
        rig = Rig({"format": "d0"})
        await rig.start()
        await rig.send(FULL)
        assert rig.registered == []
        await rig.send(D0_TELEGRAM)
        assert len(rig.registered) == 1
        await rig.stop()

    run(scenario)


def test_split_chunks():
    async def scenario():
        rig = Rig()
        await rig.start()
        for i in range(0, len(FULL), 7):
            await rig.send(FULL[i : i + 7])
        assert len(rig.registered) == 1
        await rig.stop()

    run(scenario)


def test_no_raw_data_in_log(caplog):
    async def scenario():
        rig = Rig()
        await rig.start()
        broken = bytearray(FULL)
        broken[100] ^= 0xFF
        broken[200] ^= 0xFF
        for _ in range(3):
            await rig.send(bytes(broken))
            await rig.tick(1)
        await rig.send(b"/garbage 12345 value 230.1\r\n!\r\n")
        await rig.tick(70)
        await rig.stop()

    with caplog.at_level(logging.DEBUG):
        run(scenario)
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "1b1b" not in text.lower() and "230.1" not in text and "12345" not in text
    plugin_messages = [
        r.getMessage() for r in caplog.records if r.name.startswith("confluxius.plugin")
    ]
    assert plugin_messages
    assert all(m.startswith("meter_dropped count=") or m == "meter_silent" for m in plugin_messages)


def test_dropped_log_at_most_once_a_minute(caplog):
    async def scenario():
        rig = Rig()
        await rig.start()
        broken = bytearray(BASIC)
        broken[40] ^= 0xFF
        for _ in range(100):
            await rig.send(bytes(broken))
            await rig.tick(1)
        await rig.stop()

    with caplog.at_level(logging.DEBUG):
        run(scenario)
    dropped = [
        r.getMessage()
        for r in caplog.records
        if r.name.startswith("confluxius.plugin") and "meter_dropped" in r.getMessage()
    ]
    assert 1 <= len(dropped) <= 2


def test_stream_busy_is_retried_after_thirty_seconds(caplog):
    async def scenario():
        rig = Rig()
        rig.connection.busy = 1
        await rig.start()
        assert rig.connection.attachments == 1
        await rig.tick(29)
        assert rig.connection.attachments == 1
        await rig.tick(2)
        assert rig.connection.attachments == 2
        await rig.send(BASIC)
        assert len(rig.registered) == 1
        await rig.stop()

    with caplog.at_level(logging.DEBUG):
        run(scenario)
    messages = [r.getMessage() for r in caplog.records if r.name.startswith("confluxius.plugin")]
    assert messages == ["stream_busy", "stream_busy_cleared"]


def test_a_lasting_stream_busy_is_logged_once_and_the_end_at_info(caplog):
    async def scenario():
        rig = Rig()
        rig.connection.busy = 4
        await rig.start()
        for _ in range(4):
            await rig.tick(30)
        assert rig.connection.attachments == 5  # four refused claims and the one that holds
        await rig.send(BASIC)
        await rig.stop()

    with caplog.at_level(logging.DEBUG):
        run(scenario)
    records = [
        (r.levelno, r.getMessage())
        for r in caplog.records
        if r.name.startswith("confluxius.plugin")
    ]
    assert records == [(logging.ERROR, "stream_busy"), (logging.INFO, "stream_busy_cleared")]


def test_ended_stream_is_claimed_again():
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(BASIC)
        await rig.send(b"")  # the iteration ends: the resource failed
        await rig.tick(2)
        assert rig.connection.attachments == 2
        await rig.stop()

    run(scenario)


def test_describe():
    async def scenario():
        rig = Rig()
        await rig.start()
        assert rig.plugin.describe() == {}
        await rig.send(BASIC)
        info = rig.plugin.describe()
        assert info["format"] == "sml"
        assert info["server_id"] == sml_key(BASIC)
        assert info["coarse_counters"] is True
        assert info["hints"] == ["meter.hint.coarse_counters"]
        assert isinstance(info["known"], list) and isinstance(info["unknown"], list)
        await rig.send(FULL)
        assert rig.plugin.describe()["hints"] == []
        await rig.stop()

    run(scenario)


def test_publishes_decimals_and_run_ends_on_close():
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(BASIC)
        value = rig.states.get(entity_uid("meter", sml_key(BASIC), P_IMPORT)).value
        assert isinstance(value, Decimal)
        await rig.stop()
        assert rig.task.done() and rig.task.exception() is None

    run(scenario)


def edited(monkeypatch):
    """Parse as usual, then let the test change the telegram (server id, values, errors)."""
    state = {"values": {}, "raise": None}
    real = parse_sml

    def patched(frame):
        if state["raise"] is not None:
            raise state["raise"]
        telegram = real(frame)
        values = tuple(
            dataclasses.replace(v, value=state["values"].get(v.code, v.value))
            for v in telegram.values
        )
        return dataclasses.replace(telegram, values=values)

    monkeypatch.setattr(meter_plugin, "parse_sml", patched)
    return state


def test_sml_stream_entered_at_any_offset_is_detected_as_sml():
    async def scenario():
        for offset in range(1, 61):
            rig = Rig()
            await rig.start()
            await rig.send(BASIC[offset:])  # joined a running meter mid-telegram
            await rig.send(BASIC)
            assert len(rig.registered) == 1, offset
            assert rig.plugin.describe()["format"] == "sml", offset
            await rig.stop()

    run(scenario)


def test_d0_stream_entered_mid_telegram_is_detected_as_d0():
    async def scenario():
        for offset in (5, 20, 40):
            rig = Rig()
            await rig.start()
            await rig.send(D0_TELEGRAM[offset:])
            await rig.send(D0_TELEGRAM)
            assert [d.device_key for d in rig.registered] == ["m1:ISK5MT174-0001"], offset
            await rig.stop()

    run(scenario)


def test_wrong_guess_returns_to_detection():
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(b"/ABC1 not a meter\r\n" * 8)  # looks like D0 but never completes
        await rig.send(BASIC)
        assert len(rig.registered) == 1
        assert rig.plugin.describe()["format"] == "sml"
        await rig.stop()

    run(scenario)


def test_sml_without_a_slash_after_a_wrong_d0_guess_is_received():
    assert b"/" not in FULL

    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(b"/ABC1 not a meter\r\n")  # a D0 guess that nothing ever completes
        await rig.send(FULL)
        assert len(rig.registered) == 1
        assert rig.plugin.describe()["format"] == "sml"
        await rig.stop()

    run(scenario)


def test_auto_detects_the_format_again_after_silence():
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(BASIC)
        assert rig.plugin.describe()["format"] == "sml"
        await rig.tick(31)  # meter_silent
        await rig.send(D0_TELEGRAM)  # another meter on the same stream
        assert rig.plugin.describe()["format"] == "d0"
        await rig.stop()

    run(scenario)


def test_the_detection_constants_exist_once():
    from confluxius.integrations.meter import detect

    assert detect._FUTILE_FRAMES == 5
    assert detect._WINDOW == 256
    assert not hasattr(meter_plugin, "_FUTILE_FRAMES")
    assert not hasattr(meter_plugin, "_DETECT_WINDOW")


def d0_with_id(number, counter="001234.5", line="0-0:96.1.255"):
    head = b"/ISK5MT174-0001\r\n\r\n"
    if number:
        head += f"{line}({number})\r\n".encode()
    return head + f"1-0:1.8.0*255({counter}*kWh)\r\n!\r\n".encode()


def meter_changed(caplog):
    return [r for r in caplog.records if r.getMessage() == "meter_changed"]


def test_d0_meter_number_is_the_device_key_and_there_is_no_hint():
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(d0_with_id("1EMH0012345"))
        assert [d.device_key for d in rig.registered] == ["1EMH0012345"]
        assert meter_plugin._HINT_NO_ID not in rig.plugin.describe()["hints"]
        await rig.stop()

    run(scenario)


def test_d0_without_a_meter_number_is_keyed_by_instance_and_ident_with_a_hint():
    async def scenario():
        rigs = [Rig(instance_id="m1"), Rig(instance_id="m2")]  # identical meters, two instances
        for rig in rigs:
            await rig.start()
            await rig.send(d0_with_id(None))
        keys = [rig.registered[0].device_key for rig in rigs]
        assert keys == ["m1:ISK5MT174-0001", "m2:ISK5MT174-0001"]
        assert meter_plugin._HINT_NO_ID in rigs[0].plugin.describe()["hints"]
        for rig in rigs:
            await rig.stop()

    run(scenario)


def test_a_telegram_without_a_number_keeps_the_known_number(caplog):
    async def scenario():
        rig = Rig()
        await rig.start()
        for _ in range(10):
            await rig.send(d0_with_id("1EMH0012345"))
            await rig.send(d0_with_id(None))  # the short data set of the same meter
            await rig.tick(1)
        assert [d.device_key for d in rig.registered] == ["1EMH0012345"]
        assert meter_plugin._HINT_NO_ID not in rig.plugin.describe()["hints"]
        assert {key for _t, key, *_ in rig.published} == {"1EMH0012345"}
        await rig.stop()

    with caplog.at_level(logging.WARNING):
        run(scenario)
    assert meter_changed(caplog) == []


def test_alternating_numbers_are_news_only_once_per_number(caplog):
    async def scenario():
        rig = Rig()
        await rig.start()
        for n in range(20):
            await rig.send(d0_with_id(f"ID{n % 2}"))
            await rig.tick(1)
        assert [d.device_key for d in rig.registered] == ["ID0", "ID1"]
        await rig.stop()

    with caplog.at_level(logging.WARNING):
        run(scenario)
    assert len(meter_changed(caplog)) == 1


def test_the_remembered_numbers_are_bounded():
    async def scenario():
        rig = Rig()
        await rig.start()
        for n in range(40):
            await rig.send(d0_with_id(f"ID{n}"))
        assert len(rig.plugin._known) <= meter_plugin._MAX_IDS
        assert len(rig.plugin._registered) <= meter_plugin._MAX_IDS
        await rig.stop()

    run(scenario)


def test_processing_failures_are_logged_once_a_minute_with_the_count(caplog):
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(BASIC)

        def failing(*args, **kwargs):
            raise PluginError("processing_failed")

        rig.context.evaluate = failing
        for _ in range(30):
            await rig.tick(1)
            await rig.send(BASIC)
        await rig.tick(40)
        await rig.stop()

    with caplog.at_level(logging.WARNING):
        run(scenario)
    messages = [
        r.getMessage() for r in caplog.records if "meter_processing_failed" in r.getMessage()
    ]
    assert messages == ["meter_processing_failed count=1", "meter_processing_failed count=29"]


def test_lasting_implausible_value_is_published_once(monkeypatch):
    state = edited(monkeypatch)
    code = "1-0:1.8.0*255"

    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(BASIC)
        good = rig.states.get(entity_uid("meter", sml_key(BASIC), P_IMPORT)).value
        state["values"][code] = Decimal(1)  # the counter runs backwards
        for _ in range(60):
            await rig.tick(1)
            await rig.send(BASIC)
        assert rig.count(P_IMPORT, Quality.IMPLAUSIBLE) == 1
        implausible = [p for p in rig.published if p[2] == P_IMPORT and p[4]]
        assert implausible[0][3] == good  # the last valid value
        before = rig.count(P_IMPORT)
        state["values"].pop(code)
        await rig.tick(1)
        await rig.send(BASIC)
        assert rig.count(P_IMPORT) == before + 1
        assert rig.quality(sml_key(BASIC), P_IMPORT) is Quality.VALID
        await rig.stop()

    run(scenario)


def test_unexpected_errors_count_as_dropped(monkeypatch, caplog):
    state = edited(monkeypatch)

    async def scenario():
        rig = Rig()
        await rig.start()
        state["raise"] = RuntimeError("secret meter 4711")
        await rig.send(BASIC)
        state["raise"] = None
        monkeypatch.setattr(
            meter_plugin, "build_profile", lambda t: (_ for _ in ()).throw(ValueError("x1y2"))
        )
        await rig.send(BASIC)
        monkeypatch.undo()
        await rig.tick(61)
        await rig.send(BASIC)  # run() is still alive
        assert len(rig.registered) == 1
        assert not rig.task.done()
        await rig.stop()

    with caplog.at_level(logging.DEBUG):
        run(scenario)
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "secret" not in text and "4711" not in text and "x1y2" not in text
    assert "meter_dropped count=1 error=RuntimeError" in text


def test_stream_errors_are_retried_with_backoff(caplog):
    async def scenario():
        rig = Rig()
        rig.connection.errors = [
            CommunicationError("resource_unavailable"),
            RuntimeError("secret"),
            CommunicationError("resource_unavailable"),
        ]
        await rig.start()
        assert rig.connection.attachments == 1
        await rig.tick(1)
        assert rig.connection.attachments == 2
        await rig.tick(1)
        assert rig.connection.attachments == 2  # waits 2 s now
        await rig.tick(1)
        assert rig.connection.attachments == 3
        await rig.tick(4)
        assert rig.connection.attachments == 4  # the 4th claim works
        await rig.send(BASIC)
        assert len(rig.registered) == 1 and not rig.task.done()
        await rig.stop()

    with caplog.at_level(logging.DEBUG):
        run(scenario)
    text = "\n".join(r.getMessage() for r in caplog.records)
    assert "secret" not in text


def test_a_telegram_without_a_number_from_another_meter_is_not_the_known_meter(caplog):
    async def scenario():
        rig = Rig(instance_id="m1")
        await rig.start()
        await rig.send(d0_with_id("1EMH0012345"))
        other = d0_with_id(None).replace(b"/ISK5MT174-0001", b"/EBZ5DD3BZ06ETA_107")
        await rig.send(other)
        assert [d.device_key for d in rig.registered] == ["1EMH0012345", "m1:EBZ5DD3BZ06ETA_107"]
        await rig.stop()

    with caplog.at_level(logging.WARNING):
        run(scenario)
    assert len(meter_changed(caplog)) == 1


# --- the last telegram for a feedback report -----------------------------------------------------


def _message_after(*chunks, **rig_args):
    found = {}

    async def scenario():
        rig = Rig(**rig_args)
        await rig.start()
        for chunk in chunks:
            await rig.send(chunk)
            await rig.tick(1)
        found["message"] = rig.plugin.feedback_message()
        await rig.stop()

    run(scenario)
    return found["message"]


def test_no_feedback_message_before_a_telegram():
    assert _message_after() is None


def test_feedback_message_keeps_only_the_last_frame():
    first = _message_after(FULL)
    both = _message_after(FULL, BASIC)
    assert both["size"] == len(SmlFramer().feed(BASIC)[0]) != first["size"]
    assert both["received_at"] > first["received_at"]
    assert both["received_at"].endswith("Z")


NUMBER = b"\x0a\x01ISK\x00\x12\x34\x56\x78"  # the fixtures already hold the placeholder


def _with_number(wire):
    frame = SmlFramer().feed(wire)[0].replace(bytes.fromhex("0a015858580000000000"), NUMBER)
    return anonymize_sml_frame(frame, keep=True)  # nothing replaced, checksums set anew


@pytest.mark.parametrize(
    "data", [_with_number(FULL), D0_TELEGRAM.replace(b"!", b"0.0.0(TEST0001)\r\n!")]
)
def test_feedback_message_has_no_meter_number(data):
    message = _message_after(data)
    text = json.dumps(message)
    for secret in (NUMBER.hex(), NUMBER[2:].hex(), "TEST0001"):
        assert secret not in text
    assert set(message) == {
        "format",
        "telegram",
        "telegram_encoding",
        "size",
        "values",
        "received_at",
        "dropped",
        "failed",
    }
    for value in message["values"]:
        assert not value["code"].split(":")[1].startswith(("0.0.", "96.1."))
        if value["text"] and ":0.2.0" not in value["code"]:
            assert value["raw"] is None
    assert message["values"]


def test_feedback_message_telegram_and_numbers():
    message = _message_after(FULL)
    assert (message["format"], message["telegram_encoding"]) == ("sml", "hex")
    assert SmlFramer().feed(bytes.fromhex(message["telegram"]))
    values = {value["code"]: value for value in message["values"]}
    energy = values["1-0:1.8.0*255"]
    frame = SmlFramer().feed(FULL)[0]
    (read,) = [v.value for v in parse_sml(frame).values if v.code == "1-0:1.8.0*255"]
    assert Decimal(energy["raw"]).scaleb(energy["scaler"]) == read
    assert energy["point"] == P_IMPORT
    assert values["1-0:0.2.0*0"] == {**values["1-0:0.2.0*0"], "raw": "5", "text": True}


def test_feedback_message_of_a_d0_meter():
    message = _message_after(D0_TELEGRAM)
    assert (message["format"], message["telegram_encoding"]) == ("d0", "text")
    assert "1-0:1.8.0*255(001234.5*kWh)" in message["telegram"]
    (energy,) = [v for v in message["values"] if v["code"] == "1-0:1.8.0*255"]
    assert (energy["raw"], energy["scaler"], energy["unit"]) == ("1234500", 0, 30)


def test_a_frame_that_cannot_be_masked_is_not_attached(monkeypatch):
    def broken(*_args, **_kwargs):
        raise ValueError

    monkeypatch.setattr(meter_feedback, "anonymize_sml_frame", broken)
    message = _message_after(FULL)
    assert message["telegram"] is None and message["values"]


def test_a_frame_with_a_text_left_readable_is_not_attached(monkeypatch):
    monkeypatch.setattr(meter_anonymize, "_without_texts", lambda payload: None)
    message = _message_after(FULL)
    assert message["telegram"] is None and message["values"]


def test_a_d0_value_keeps_what_the_meter_sent():
    message = _message_after(D0_TELEGRAM)
    (energy,) = [v for v in message["values"] if v["code"] == "1-0:1.8.0*255"]
    assert energy["sent"] == "001234.5*kWh"
    assert all(value["sent"] is None for value in _message_after(FULL)["values"])


def test_a_telegram_beyond_the_size_limit_is_not_kept():
    huge = b"/ISK5MT174-0001\r\n\r\n" + b"1-0:1.8.0*255(001234.5*kWh)\r\n" * 400 + b"!\r\n"
    assert len(huge) > 8192
    before, after = _message_after(D0_TELEGRAM), _message_after(D0_TELEGRAM, huge)
    assert after["size"] == before["size"] and after["received_at"] == before["received_at"]
