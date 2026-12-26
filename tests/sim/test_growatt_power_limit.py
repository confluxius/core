"""The power limit of the Growatt inverters (holding 3, "Active P Rate"): read in every cycle and
written through the control path, against the simulator."""

import asyncio
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from test_reading_end_to_end import QuietPlatform, wait_until

from confluxius.app import App
from confluxius.core.clock import SystemClock
from confluxius.core.commands import CommandState, Origin
from confluxius.core.registry import entity_uid
from confluxius.plugin_api import Quality
from confluxius.simulator.slave import ModbusSlave
from confluxius.simulator.tcp import serve_tcp
from tests.ports import free_port

RATE = 3  # holding register of the power limit
WRITE_FUNCTIONS = (5, 6, 15, 16)
POINT = "active_power_rate"


def text_words(text):
    return [(ord(a) << 8) | ord(b) for a, b in zip(text[::2], text[1::2], strict=True)]


def s_series(rate=255):
    """An S series inverter (firmware G.1.8, DTC 210) with the values of a user's report."""
    inputs = dict.fromkeys(range(65), 0)
    inputs.update({0: 1, 2: 631, 3: 2011, 4: 3, 6: 631, 12: 619, 13: 5002, 14: 2282, 15: 2})
    holding = dict.fromkeys(range(44), 0)
    holding.update(dict(zip(range(9, 12), text_words("G.1.8 "), strict=True)))
    holding.update({RATE: rate, 43: 210})
    return inputs, holding, 0  # the cycle starts with input 0


def mic(rate=255):
    """A MIC 1500TL-X (DTC 5200): the input registers 3000 to 3106 and the identity."""
    inputs = dict.fromkeys(range(3000, 3107), 0)
    inputs.update({3000: 1, 3002: 2005, 3024: 1965, 3025: 5002, 3026: 2314})
    holding = dict.fromkeys(range(44), 0)
    holding.update(dict(zip(range(9, 12), text_words("GH1.0 "), strict=True)))
    holding.update({RATE: rate, 43: 5200})
    return inputs, holding, 3000


DEVICES = {"legacy_v305": s_series, "mic_min_tl_x": mic}


class CountingSlave(ModbusSlave):
    """A unit that remembers every request (function, first address) and can refuse reads that
    touch given holding registers, as an older device refuses holding 43."""

    def __init__(self, *args, refuse=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.asked: list[tuple[int, int]] = []
        self.refuse = set(refuse)

    def handle(self, pdu):
        function = pdu[0] if pdu else 0
        address = int.from_bytes(pdu[1:3], "big") if len(pdu) >= 3 else -1
        self.asked.append((function, address))
        if function == 3 and len(pdu) >= 5:
            count = int.from_bytes(pdu[3:5], "big")
            if self.refuse & set(range(address, address + count)):
                return bytes((function | 0x80, 2))  # illegal data address
        return super().handle(pdu)

    def writes(self):
        return [function for function, _ in self.asked if function in WRITE_FUNCTIONS]


class SkippingClock(SystemClock):
    """The system clock that a test can move forward, so that 300 s need not pass."""

    def __init__(self):
        self._skipped = 0.0

    def skip(self, seconds):
        self._skipped += seconds

    def utc_now(self):
        return datetime.now(UTC) + timedelta(seconds=self._skipped)

    def monotonic(self):
        return time.monotonic() + self._skipped


def run_scenario(tmp_path, profile, scenario, rate=255, refuse=()):
    """`scenario(app, slave, clock, entity_id)` with the app running against an inverter of
    `profile` that holds the power limit `rate`, once the limit is read."""
    platform = QuietPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        "control: {enabled: true, active: true, device_min_interval_seconds: 0}\n"
        "resources:\n"
        f"  - {{id: sim, kind: tcp, host: 127.0.0.1, port: {port}, adapter: modbus_tcp,"
        " response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        f"  - {{id: dach, plugin: growatt, profile: {profile}, variant: modbus,"
        " settings: {interval_seconds: 5},"
        " connection: {resource: sim, address: 1},"
        f" devices: {{dach: {{outputs: {{{POINT}: {{allowed: true, attached: other}}}}}}}}}}\n",
        encoding="utf-8",
    )
    inputs, holding, start = DEVICES[profile](rate)
    slave = CountingSlave(1, inputs=inputs, holding=holding, refuse=refuse)
    slave.cycle_start = start
    clock = SkippingClock()
    out = {}
    uid = entity_uid("growatt", "dach", POINT)

    async def main():
        server = await serve_tcp([slave], "127.0.0.1", port)
        app = App(platform, clock=clock)
        task = asyncio.create_task(app.run())
        try:
            await wait_until(
                lambda: (s := app.states.get(uid)) is not None and s.quality is Quality.VALID, 30
            )
            entity = next(
                r.entity_id for r in app.registry.entities() if r.description.point == POINT
            )
            device = next(iter(app.registry.devices())).uid
            await wait_until(lambda: app.plugins.facts.writer(device) is not None, 30)
            out["result"] = await scenario(app, slave, clock, entity)
        finally:
            app.request_stop()
            out["code"] = await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    asyncio.run(main())
    assert out["code"] == 0
    return out["result"]


async def send(app, entity, value):
    return await app.commands.submit(entity_id=entity, setpoint=Decimal(value), origin=Origin.USER)


def rate_of(app):
    return app.states.get(entity_uid("growatt", "dach", POINT))


async def one_cycle(slave):
    """The reads of one whole cycle: from one start of the cycle to the next."""

    def starts():
        return [i for i, asked in enumerate(slave.asked) if asked == (4, slave.cycle_start)]

    first = len(starts())
    await wait_until(lambda: len(starts()) >= first + 2, 30)
    a, b = starts()[first : first + 2]
    return [asked for asked in slave.asked[a:b] if asked[0] in (3, 4)]


def test_s_series_reads_the_power_limit_apart_from_the_three_requests_of_a_cycle(tmp_path):
    async def scenario(app, slave, clock, entity):
        return rate_of(app).value, await one_cycle(slave)

    value, cycle = run_scenario(tmp_path, "legacy_v305", scenario)

    assert value == Decimal(255)  # the factory value: not limited
    assert len(cycle) == 3  # the limit is read once a minute, not in every cycle
    assert (3, RATE) not in cycle


def test_s_series_writes_the_power_limit(tmp_path):
    async def scenario(app, slave, clock, entity):
        command = await app.commands.wait((await send(app, entity, 60)).id, 60)
        return command.state, slave.holding[RATE], slave.writes()

    state, register, writes = run_scenario(tmp_path, "legacy_v305", scenario)

    assert state is CommandState.CONFIRMED
    assert register == 60
    assert writes == [6]  # one register: function 06, nothing more


def test_s_series_same_value_is_unchanged_and_not_sent(tmp_path):
    async def scenario(app, slave, clock, entity):
        clock.skip(301)
        command = await app.commands.wait((await send(app, entity, 60)).id, 60)
        return command.state, command.reason, slave.writes()

    state, reason, writes = run_scenario(tmp_path, "legacy_v305", scenario, rate=60)

    assert (state, reason) == (CommandState.CONFIRMED, "unchanged")
    assert writes == []


def test_s_series_refuses_values_outside_the_limits(tmp_path):
    async def scenario(app, slave, clock, entity):
        above = await send(app, entity, 101)
        unlimited = await send(app, entity, 255)
        return (above.state, above.reason), (unlimited.state, unlimited.reason), slave.writes()

    above, unlimited, writes = run_scenario(tmp_path, "legacy_v305", scenario)

    assert above == unlimited == (CommandState.REJECTED, "out_of_range")
    assert writes == []


def test_s_series_second_write_within_300_s_is_too_soon(tmp_path):
    async def scenario(app, slave, clock, entity):
        await app.commands.wait((await send(app, entity, 60)).id, 60)
        clock.skip(200)  # the pauses of 1 s on the bus must not reach the 300 s
        early = await send(app, entity, 70)
        return early.state, early.reason, slave.holding[RATE], slave.writes()

    state, reason, register, writes = run_scenario(tmp_path, "legacy_v305", scenario)

    assert (state, reason) == (CommandState.REJECTED, "too_soon")
    assert register == 60 and writes == [6]


def test_s_series_reads_the_limit_when_holding_43_is_refused(tmp_path):
    async def scenario(app, slave, clock, entity):
        return rate_of(app).quality, rate_of(app).value

    quality, value = run_scenario(tmp_path, "legacy_v305", scenario, rate=80, refuse=(43,))

    assert quality is Quality.VALID and value == Decimal(80)


def test_mic_reads_the_power_limit_apart_from_the_one_request_of_a_cycle(tmp_path):
    async def scenario(app, slave, clock, entity):
        return rate_of(app).value, await one_cycle(slave)

    value, cycle = run_scenario(tmp_path, "mic_min_tl_x", scenario)

    assert value == Decimal(255)
    assert len(cycle) == 1
    assert (3, RATE) not in cycle


def test_mic_writes_the_power_limit(tmp_path):
    async def scenario(app, slave, clock, entity):
        command = await app.commands.wait((await send(app, entity, 60)).id, 60)
        return command.state, slave.holding[RATE], slave.writes()

    state, register, writes = run_scenario(tmp_path, "mic_min_tl_x", scenario)

    assert state is CommandState.CONFIRMED
    assert register == 60
    assert writes == [6]
