from __future__ import annotations

import asyncio
import logging
from decimal import Decimal

from packets import build_packet

from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.registry import Registry, entity_uid
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.integrations.sma_energy_meter.plugin import (
    DEVICE_ABSENCE,
    SmaEnergyMeterIntegration,
    identify,
)
from confluxius.plugin_api import CommunicationError, PluginKind, Quality, check_setup
from confluxius.plugins.context import HostContext

MINE = 1900000001
OTHER = 1900000002
IMPORT_POWER = (1, 4)
EXPORT_POWER = (2, 4)
IMPORT_ENERGY = (1, 8)
FREQUENCY = (14, 4)


def packet(serial=MINE, **channels):
    values = channels or {"p": 1}
    mapping = {
        IMPORT_POWER: 32050,  # 3205.0 W
        EXPORT_POWER: 0,
        IMPORT_ENERGY: 36_000_000 * 5,  # 5 kWh
        FREQUENCY: 50_010,
    }
    if "only" in values:
        mapping = values["only"]
    return build_packet(serial, mapping)


class FakeDatagrams:
    def __init__(self, address: str) -> None:
        self.address = address
        self.queue: asyncio.Queue = asyncio.Queue()
        self.errors: list[Exception] = []

    def datagrams(self):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc_info):
        return None

    def __aiter__(self):
        return self

    async def __anext__(self):
        if self.errors:
            raise self.errors.pop(0)
        item = await self.queue.get()
        if item is None:
            raise CommunicationError("closed")
        return item


class Rig:
    def __init__(self, serial=MINE, settings=None):
        self.clock = FakeClock()
        bus = EventBus()
        registry = Registry(default_catalog())
        sources = SourceSelector(self.clock, bus, hold_seconds=60)
        self.states = StateManager(self.clock, bus, observer=sources.observe)
        self.connection = FakeDatagrams(str(serial))
        self.context = HostContext(
            plugin_id="sma_energy_meter",
            instance_id="s1",
            settings=settings or {},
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
        self.plugin = SmaEnergyMeterIntegration()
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

    def values(self, point, quality=None):
        return [
            v
            for _t, _k, p, v, kw in self.published
            if p == point and (quality is None or kw.get("quality", Quality.VALID) is quality)
        ]

    def quality(self, serial, point):
        return self.states.get(entity_uid("sma_energy_meter", str(serial), point)).quality


def run(scenario):
    asyncio.run(scenario())


def test_plugin_takes_only_its_serial():
    async def scenario():
        rig = Rig(MINE)
        await rig.start()
        await rig.send(build_packet(OTHER, {IMPORT_POWER: 9999}))
        assert rig.registered == [] and rig.published == []
        await rig.send(build_packet(MINE, {IMPORT_POWER: 1000}))
        assert [d.device_key for d in rig.registered] == [str(MINE)]
        assert rig.values("import_power") == [Decimal(100)]
        await rig.send(build_packet(OTHER, {IMPORT_POWER: 9999}))
        await rig.tick(20)
        await rig.send(build_packet(MINE, {IMPORT_POWER: 2000}))
        assert all(v <= Decimal(200) for v in rig.values("import_power"))
        await rig.stop()

    run(scenario)


def test_plugin_ignores_foreign_packets(caplog):
    async def scenario():
        rig = Rig()
        await rig.start()
        foreign = [
            build_packet(MINE, {IMPORT_POWER: 1}, protocol=0x6065),
            b"garbage",
            b"SMA\x00" + bytes(40),
            b"",
        ]
        for index in range(100):
            await rig.send(foreign[index % len(foreign)])
        assert rig.registered == [] and rig.published == []
        await rig.stop()

    with caplog.at_level(logging.DEBUG):
        run(scenario)
    assert len([r for r in caplog.records if r.name.startswith("confluxius.plugin")]) <= 1


def test_missing_channel_publishes_nothing():
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(build_packet(MINE, {IMPORT_POWER: 1000, IMPORT_ENERGY: 36_000_000}))
        (discovery,) = rig.registered
        assert {e.point for e in discovery.entities} == {"import_power", "import_energy"}
        assert rig.values("frequency") == [] and rig.values("export_power") == []
        assert not [p for _t, _k, p, v, _kw in rig.published if v == 0]
        await rig.stop()

    run(scenario)


def test_throttle_publishes_once_per_interval():
    async def scenario():
        rig = Rig()
        await rig.start()
        for _ in range(60):
            await rig.send(packet())
            await rig.tick(1)
        assert len(rig.values("import_power")) == 6
        assert len(rig.values("import_energy")) == 6
        assert len(rig.registered) == 1
        await rig.stop()

    run(scenario)


def test_device_absent_when_its_serial_is_silent():
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(packet())
        await rig.tick(DEVICE_ABSENCE - 2)
        await rig.send(build_packet(OTHER, {IMPORT_POWER: 5}))  # the other meter keeps sending
        assert rig.values("import_power", Quality.UNAVAILABLE) == []
        await rig.tick(3)
        await rig.send(build_packet(OTHER, {IMPORT_POWER: 5}))
        assert len(rig.values("import_power", Quality.UNAVAILABLE)) == 1
        assert rig.quality(MINE, "import_power") is Quality.UNAVAILABLE
        await rig.tick(60)
        assert len(rig.values("import_power", Quality.UNAVAILABLE)) == 1  # once per outage
        await rig.send(packet())
        assert rig.quality(MINE, "import_power") is Quality.VALID
        await rig.stop()

    run(scenario)


def test_reception_comes_back_after_an_error(caplog):
    async def scenario():
        rig = Rig()
        rig.connection.errors.append(CommunicationError("resource_unavailable"))
        await rig.start()
        await rig.tick(2)
        await rig.send(packet())
        assert rig.values("import_power")
        await rig.stop()

    with caplog.at_level(logging.DEBUG):
        run(scenario)
    messages = [r.getMessage() for r in caplog.records if r.name.startswith("confluxius.plugin")]
    assert messages == ["sma_receive_error resource_unavailable"]


def test_discovery_names_the_device_without_the_serial():
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(packet())
        (discovery,) = rig.registered
        assert (discovery.manufacturer, discovery.model) == (
            "SMA",
            "Energy Meter (EMETER-10, 1.0, 2.0) / Sunny Home Manager 2.0",
        )
        assert discovery.firmware == "2.3.4.R"
        assert str(MINE) not in discovery.name
        assert rig.plugin.describe()["susy_id"] == 349
        await rig.stop()

    run(scenario)


def test_identify_names_model_and_serial():
    heard = identify(packet())
    assert heard.address == str(MINE)
    assert heard.label == "SMA Energy Meter / Sunny Home Manager"
    assert heard.summary == "3205 W \u2193 \u00b7 0 W \u2191"
    assert identify(build_packet(MINE, {EXPORT_POWER: 25000})).summary == "2500 W \u2191"
    assert identify(build_packet(MINE, {FREQUENCY: 50000})).summary == ""
    assert identify(build_packet(MINE, {}, protocol=0x6065)) is None
    assert identify(b"nonsense") is None


def test_manifest_and_setup_pass_check_setup():
    wizard = SmaEnergyMeterIntegration.wizard
    assert check_setup(wizard, SmaEnergyMeterIntegration.form, PluginKind.DEVICE) == []
    assert wizard.attachment.multicast.group == "239.12.255.254"
    assert wizard.attachment.multicast.port == 9522
    assert SmaEnergyMeterIntegration.suggested_roles["import_power"] == "grid_import"


def test_entity_list_does_not_flap_when_a_channel_misses_for_a_while():
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(packet())  # with frequency
        without = build_packet(MINE, {IMPORT_POWER: 1000})
        for _ in range(9):  # fewer packets than the grace count
            await rig.send(without)
            await rig.tick(1)
        await rig.send(packet())  # frequency is back
        assert len(rig.registered) == 1
        assert "frequency" in {e.point for e in rig.registered[0].entities}
        # missing for good: dropped only after the grace packets and time, then once re-registered
        for _ in range(70):
            await rig.send(without)
            await rig.tick(1)
        assert len(rig.registered) == 2
        assert "frequency" not in {e.point for e in rig.registered[1].entities}
        await rig.stop()

    run(scenario)


def test_feedback_message_hides_the_serial_and_shows_the_values():
    async def scenario():
        rig = Rig()
        await rig.start()
        assert rig.plugin.feedback_message() is None
        await rig.send(packet())
        message = rig.plugin.feedback_message()
        text = repr(message)
        assert str(MINE) not in text and MINE.to_bytes(4, "big").hex() not in message["telegram"]
        assert message["serial"] == "XXXXXX0001"
        by_code = {v["code"]: v for v in message["values"]}
        assert by_code["import_power"]["sent"] == "3205 W"
        assert by_code["import_power"]["raw"] == "32050"
        assert by_code["frequency"]["sent"] == "50.01 Hz"
        assert by_code["firmware"]["raw"] == "2.3.4.R"
        assert len(message["telegram"]) == message["size"] * 2
        assert (message["format"], message["failed"], message["dropped"]) == ("speedwire", 0, 0)
        await rig.stop()

    run(scenario)


HUGE = 2**63
IMPORT_CURRENT = (31, 4)


def test_one_absurd_counter_does_not_block_the_real_readings():
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(build_packet(MINE, {IMPORT_ENERGY: HUGE}))
        assert rig.values("import_energy", Quality.VALID) == []
        await rig.send(build_packet(MINE, {IMPORT_ENERGY: 36_000_000}))
        assert rig.values("import_energy", Quality.VALID) == [Decimal(10)]
        await rig.stop()

    run(scenario)


def test_absurd_power_and_current_are_not_valid():
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.send(build_packet(MINE, {IMPORT_POWER: 2**32 - 1, IMPORT_CURRENT: 2**32 - 1}))
        assert rig.values("import_power", Quality.VALID) == []
        assert rig.values("l1_current", Quality.VALID) == []
        await rig.stop()

    run(scenario)


def test_values_that_flip_between_valid_and_invalid_keep_to_the_interval():
    async def scenario():
        rig = Rig()
        await rig.start()
        for _ in range(50):
            await rig.send(build_packet(MINE, {(32, 4): 230_000}))
            await rig.send(build_packet(MINE, {(32, 4): 2_000_000}))
        assert len(rig.values("l1_voltage")) == 2  # the first valid and the first invalid one
        await rig.tick(10)
        await rig.send(build_packet(MINE, {(32, 4): 2_000_000}))
        await rig.send(build_packet(MINE, {(32, 4): 230_000}))
        assert len(rig.values("l1_voltage")) == 4
        await rig.stop()

    run(scenario)


def test_the_raw_counter_of_the_report_is_the_one_that_was_sent():
    async def scenario():
        rig = Rig()
        await rig.start()
        for raw in (99_977_376, *range(1, 40_000, 37)):
            await rig.send(build_packet(MINE, {IMPORT_ENERGY: raw}))
            (value,) = [
                v for v in rig.plugin.feedback_message()["values"] if v["code"] == "import_energy"
            ]
            assert value["raw"] == str(raw)
        await rig.stop()

    run(scenario)


def test_a_meter_that_never_sends_is_logged_once(caplog):
    async def scenario():
        rig = Rig()
        await rig.start()
        await rig.tick(DEVICE_ABSENCE * 3)
        assert rig.published == []
        await rig.send(packet())
        assert rig.quality(MINE, "import_power") is Quality.VALID
        await rig.stop()

    with caplog.at_level(logging.WARNING):
        run(scenario)
    assert [r.getMessage() for r in caplog.records] == ["sma_silent"]


def test_a_serial_with_leading_zeros_is_the_same_meter():
    async def scenario():
        rig = Rig(f"00{MINE}")
        await rig.start()
        await rig.send(packet())
        assert [d.device_key for d in rig.registered] == [str(MINE)]
        await rig.stop()

    run(scenario)
