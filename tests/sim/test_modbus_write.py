"""A verified profile with write points, driven through the control path against the simulator."""

import asyncio
import time
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

from test_reading_end_to_end import QuietPlatform, wait_until

from confluxius.app import App
from confluxius.core.clock import SystemClock
from confluxius.core.commands import CommandState, Origin
from confluxius.core.registry import entity_uid
from confluxius.plugin_api import Quality
from confluxius.simulator.slave import ModbusSlave
from confluxius.simulator.tcp import serve_tcp
from tests.ports import free_port

PLUGINS = Path(__file__).resolve().parents[1] / "fixtures" / "plugins"
POWER_LIMIT, MODE = 3, 4  # holding registers of the two write points
WRITE_FUNCTIONS = (5, 6, 15, 16)


class CountingSlave(ModbusSlave):
    """A unit that counts the requests per function code and can refuse every write."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.functions: list[int] = []
        self.refuse_writes = False

    def handle(self, pdu):
        function = pdu[0] if pdu else 0
        self.functions.append(function)
        if self.refuse_writes and function in WRITE_FUNCTIONS:
            return bytes((function | 0x80, 2))  # illegal data address
        return super().handle(pdu)

    def writes(self):
        return [function for function in self.functions if function in WRITE_FUNCTIONS]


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


def run_scenario(tmp_path, scenario):
    """`scenario(app, slave, clock, entity)` with the app running against a unit that holds
    power limit 10 and mode 0, once both points are read."""
    platform = QuietPlatform(tmp_path)
    port = free_port()
    (platform.config_dir / "confluxius.yaml").write_text(
        f"plugins: {{search_paths: ['{PLUGINS.as_posix()}']}}\n"
        "control: {enabled: true, active: true, device_min_interval_seconds: 0}\n"
        "resources:\n"
        f"  - {{id: sim, kind: tcp, host: 127.0.0.1, port: {port}, adapter: modbus_tcp,"
        " response_timeout_seconds: 1.0}\n"
        "integrations:\n"
        "  - {id: dev, plugin: write_test, profile: wt_1, variant: modbus,"
        " connection: {resource: sim, address: 1},"
        " devices: {dev: {outputs: {power_limit: {allowed: true, attached: other},"
        " mode: {allowed: true, attached: other}}}}}\n",
        encoding="utf-8",
    )
    slave = CountingSlave(1, holding={POWER_LIMIT: 10, MODE: 0})
    clock = SkippingClock()
    out = {}

    async def entity(app, point):
        uid = entity_uid("write_test", "dev", point)
        await wait_until(
            lambda: (s := app.states.get(uid)) is not None and s.quality is Quality.VALID, 30
        )
        return next(r.entity_id for r in app.registry.entities() if r.description.point == point)

    async def main():
        server = await serve_tcp([slave], "127.0.0.1", port)
        app = App(platform, clock=clock)
        task = asyncio.create_task(app.run())
        try:
            await entity(app, "mode")
            ids = {p: await entity(app, p) for p in ("power_limit", "mode")}
            await wait_until(lambda: app.plugins.facts.writer(_device_uid(app)) is not None, 30)
            out["result"] = await scenario(app, slave, clock, ids)
        finally:
            app.request_stop()
            out["code"] = await asyncio.wait_for(task, 60)
            server.close()
            await server.wait_closed()

    asyncio.run(main())
    assert out["code"] == 0
    return out["result"]


def _device_uid(app):
    return next(iter(app.registry.devices())).uid


async def send(app, entity, value):
    return await app.commands.submit(entity_id=entity, setpoint=Decimal(value), origin=Origin.USER)


async def current(app, point):
    return app.states.get(entity_uid("write_test", "dev", point))


def test_a_command_writes_the_register_and_is_confirmed(tmp_path):
    async def scenario(app, slave, clock, ids):
        sub = await send(app, ids["power_limit"], 30)
        command = await app.commands.wait(sub.id, 60)
        return command.state, slave.holding[POWER_LIMIT], slave.writes()

    state, register, writes = run_scenario(tmp_path, scenario)

    assert state is CommandState.CONFIRMED
    assert register == 30
    assert writes == [6]  # one register: function 06, nothing more


def test_the_same_value_again_is_unchanged_and_not_sent(tmp_path):
    async def scenario(app, slave, clock, ids):
        first = await app.commands.wait((await send(app, ids["power_limit"], 30)).id, 60)
        await wait_until(
            lambda: (
                (s := app.states.get(entity_uid("write_test", "dev", "power_limit"))) is not None
                and s.value == Decimal(30)
            ),
            30,
        )
        clock.skip(301)
        before = slave.writes()
        second = await app.commands.wait((await send(app, ids["power_limit"], 30)).id, 60)
        return first.state, second, before, slave.writes()

    first, second, before, after = run_scenario(tmp_path, scenario)

    assert first is CommandState.CONFIRMED
    assert (second.state, second.reason) == (CommandState.CONFIRMED, "unchanged")
    assert before == after == [6]


def test_a_state_outside_the_allowed_values_is_a_bad_value(tmp_path):
    async def scenario(app, slave, clock, ids):
        sub = await send(app, ids["mode"], 3)
        return sub.state, sub.reason, slave.holding[MODE], slave.writes()

    state, reason, register, writes = run_scenario(tmp_path, scenario)

    assert (state, reason) == (CommandState.REJECTED, "bad_value")
    assert register == 0 and writes == []


def test_a_command_before_the_interval_is_too_soon(tmp_path):
    async def scenario(app, slave, clock, ids):
        await app.commands.wait((await send(app, ids["power_limit"], 30)).id, 60)
        clock.skip(299)
        early = await send(app, ids["power_limit"], 40)
        clock.skip(2)  # 301 s since the write: now it goes through
        late = await app.commands.wait((await send(app, ids["power_limit"], 40)).id, 60)
        return early.state, early.reason, late.state, slave.holding[POWER_LIMIT]

    state, reason, late, register = run_scenario(tmp_path, scenario)

    assert (state, reason) == (CommandState.REJECTED, "too_soon")
    assert late is CommandState.CONFIRMED and register == 40


def test_reading_continues_after_failed_write(tmp_path):
    async def scenario(app, slave, clock, ids):
        slave.refuse_writes = True
        sub = await send(app, ids["mode"], 1)
        command = await app.commands.wait(sub.id, 60)
        reads = len([f for f in slave.functions if f == 3])
        await wait_until(lambda: len([f for f in slave.functions if f == 3]) > reads, 30)
        state = await current(app, "mode")
        return command.state, command.reason, state.quality, state.value, slave.holding[MODE]

    state, reason, quality, value, register = run_scenario(tmp_path, scenario)

    assert state is CommandState.FAILED and reason == "device_rejected_address"
    assert quality is Quality.VALID and value == Decimal(0) and register == 0
