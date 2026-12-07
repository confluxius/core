"""Shared pieces of the command manager tests: targets, executors, a running manager."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from confluxius.commands import CommandManager
from confluxius.core.clock import FakeClock
from confluxius.core.commands import CommandView, ExecutionResult, WriteTarget, Written
from confluxius.plugin_api import EntityType, OutputAction, OutputKind, WritePoint
from confluxius.storage.commands import COMMANDS_DB, COMMANDS_MIGRATIONS, CommandRow, iso
from confluxius.storage.commands_settings import CommandsSettings
from confluxius.storage.database import Database

NOW = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)


def number(
    entity_id="number.dimmer",
    point="brightness",
    *,
    device="abc",
    interval=60.0,
    tolerance=0,
    confirm=30.0,
    minimum=0,
    maximum=100,
    step=1,
) -> WriteTarget:
    return WriteTarget(
        entity_id=entity_id,
        integration="shelly",
        device_key=device,
        entity_type=EntityType.NUMBER,
        write_point=WritePoint(
            point=point,
            minimum=Decimal(minimum),
            maximum=Decimal(maximum),
            step=None if step is None else Decimal(step),
            tolerance=Decimal(tolerance),
            confirm_seconds=confirm,
            min_interval_seconds=interval,
        ),
    )


def switch(entity_id="switch.relay", point="relay", *, device="xyz", interval=0.0) -> WriteTarget:
    return WriteTarget(
        entity_id=entity_id,
        integration="shelly",
        device_key=device,
        entity_type=EntityType.SWITCH,
        write_point=WritePoint(
            point=point,
            minimum=Decimal(0),
            maximum=Decimal(1),
            step=Decimal(1),
            min_interval_seconds=interval,
        ),
    )


def button(entity_id, point, *, device, output, action) -> WriteTarget:
    """A button of a roller output; a stop names itself as the device's stop point."""
    stops = frozenset({point}) if action is OutputAction.STOP else frozenset()
    return WriteTarget(
        entity_id=entity_id,
        integration="shelly",
        device_key=device,
        entity_type=EntityType.BUTTON,
        write_point=WritePoint(
            point=point,
            minimum=Decimal(1),
            maximum=Decimal(1),
            step=Decimal(1),
            output=output,
            kind=OutputKind.ROLLER,
            action=action,
        ),
        stop_points=stops,
    )


class Targets:
    """A WritePointSource for tests; `read_only` entities exist but cannot be written;
    `reasons` forces the block reason of an entity (and hides its target); `blocked` makes
    `send_block` refuse to send to an entity (it can be changed while a test runs)."""

    def __init__(
        self,
        *targets: WriteTarget,
        read_only: tuple[str, ...] = ("sensor.power",),
        reasons: dict[str, str] | None = None,
        blocked: dict[str, str] | None = None,
        confirming: tuple[str, ...] = (),
        disabled: tuple[str, ...] = (),
    ):
        self.disabled = disabled  # entities the platform knows but the user switched off
        self.confirming = confirming  # entities whose output asks before switching
        self.by_id = {target.entity_id: target for target in targets}
        self.read_only = read_only
        self.reasons = reasons or {}
        self.blocked = dict(blocked or {})

    def send_block(self, target: WriteTarget, setpoint: Decimal) -> str | None:
        return self.blocked.get(target.entity_id)

    def needs_confirmation(self, target: WriteTarget) -> bool:
        return target.entity_id in self.confirming

    def write_target(self, entity_id: str) -> WriteTarget | None:
        if entity_id in self.reasons:
            return None
        return self.by_id.get(entity_id)

    def is_gone(self, entity_id: str) -> bool:
        return self.block_reason(entity_id) == "unknown_entity" and entity_id not in self.disabled

    def block_reason(self, entity_id: str) -> str:
        if entity_id in self.reasons:
            return self.reasons[entity_id]
        if entity_id in self.by_id or entity_id in self.read_only:
            return "point_not_writable"
        return "unknown_entity"


class BlockingExecutor:
    """Records every call; each call waits for release() and then answers with `result`."""

    def __init__(self, result: ExecutionResult | None = None) -> None:
        self.calls: list[CommandView] = []
        self.result = result if result is not None else Written(None)
        self._gate = asyncio.Event()

    def release(self) -> None:
        self._gate.set()

    async def execute(self, command: CommandView) -> ExecutionResult:
        self.calls.append(command)
        await self._gate.wait()
        return self.result


def settings(**over) -> CommandsSettings:
    values = {
        "enabled": True,
        "dedup_seconds": 60,
        "device_min_interval_seconds": 2.0,
        "execute_timeout_seconds": 30.0,
        "queue_limit": 16,
        "keep_days": 365,
    }
    values.update(over)
    return CommandsSettings(**values)


async def open_db(path: Path) -> Database:
    db = Database(
        path / COMMANDS_DB,
        migrations=COMMANDS_MIGRATIONS,
        thread_name="commands-test",
        synchronous="FULL",
    )
    await db.open(NOW)
    return db


def new_clock() -> FakeClock:
    return FakeClock(NOW)


@asynccontextmanager
async def running(
    path: Path,
    targets: Targets,
    *,
    executor=None,
    clock: FakeClock | None = None,
    **setting_overrides,
) -> AsyncIterator[tuple[CommandManager, Database, FakeClock]]:
    clock = clock or new_clock()
    db = await open_db(path)
    manager = CommandManager(
        database=db,
        clock=clock,
        settings=settings(**setting_overrides),
        targets=targets,
        executor=executor,
    )
    await manager.start()
    try:
        yield manager, db, clock
    finally:
        await manager.stop()
        await db.close()


async def all_rows(db: Database) -> list[CommandRow]:
    def work(conn):
        from confluxius.storage.commands import fetch_command

        ids = [row[0] for row in conn.execute("SELECT id FROM commands ORDER BY id")]
        return [fetch_command(conn, command_id) for command_id in ids]

    return await db.call(work)


def stamp(delta_seconds: float, clock: FakeClock) -> str:
    """The log's time text for `delta_seconds` after the clock's now (negative: before)."""
    from datetime import timedelta

    return iso(clock.utc_now() + timedelta(seconds=delta_seconds))


async def until(predicate, *, tries: int = 400) -> None:
    """Let the event loop and the database thread run until `predicate()` holds."""
    for _ in range(tries):
        if predicate():
            return
        await asyncio.sleep(0.005)
    raise AssertionError("condition not reached")


async def state_reached(manager, command_id, state, *, tries: int = 400) -> None:
    for _ in range(tries):
        if (await manager.get(command_id)).state is state:
            await asyncio.sleep(0)  # let a timer task that was started with it register
            return
        await asyncio.sleep(0.005)
    raise AssertionError(f"command {command_id} never reached {state}")
