import asyncio
from decimal import Decimal

from command_fixtures import Targets, all_rows, number, running, stamp

from confluxius.commands import NoWritePoints
from confluxius.core.commands import CommandState as S
from confluxius.core.commands import Origin
from confluxius.storage.commands import NewCommand, insert_command, set_state


async def seed_old(db, clock, *, days, count, final=S.CONFIRMED):
    at = stamp(-days * 86400, clock)

    def work(conn):
        for number_ in range(count):
            command_id = insert_command(
                conn,
                NewCommand(
                    key=f"k{number_}",
                    entity_id="number.dimmer",
                    integration="shelly",
                    device_key="abc",
                    point="brightness",
                    setpoint="50",
                    origin="user",
                    created_at=at,
                    state=S.QUEUED,
                    at=at,
                ),
            )
            set_state(conn, command_id, S.SENT, at=at, sent_at=at)
            set_state(conn, command_id, final, at=at)

    await db.call(work)


def test_run_prunes_old_finished_commands_hourly_in_batches(tmp_path):
    async def scenario(path):
        async with running(path, Targets(number()), keep_days=30) as (manager, db, clock):
            await seed_old(db, clock, days=31, count=501)
            await seed_old(db, clock, days=1, count=2)  # recent: stays
            task = asyncio.ensure_future(manager.run())
            await asyncio.sleep(0.05)
            await clock.advance(3600)
            await asyncio.sleep(0.2)
            after_first = len(await all_rows(db))
            await clock.advance(3600)
            await asyncio.sleep(0.2)
            after_second = len(await all_rows(db))
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            return after_first, after_second

    after_first, after_second = asyncio.run(scenario(tmp_path))
    assert after_first == 503 - 500  # at most 500 rows per run
    assert after_second == 2


def test_run_keeps_open_and_unknown_commands(tmp_path):
    async def scenario(path):
        async with running(path, Targets(number()), keep_days=30) as (manager, db, clock):
            await seed_old(db, clock, days=40, count=1, final=S.FAILED)
            at = stamp(-40 * 86400, clock)

            def open_one(conn):
                insert_command(
                    conn,
                    NewCommand(
                        key="open",
                        entity_id="number.dimmer",
                        integration="shelly",
                        device_key="abc",
                        point="brightness",
                        setpoint="1",
                        origin="user",
                        created_at=at,
                        state=S.QUEUED,
                        at=at,
                    ),
                )

            await db.call(open_one)
            assert await manager.prune() == 1
            return [(row.key, row.state) for row in await all_rows(db)]

    assert asyncio.run(scenario(tmp_path)) == [("open", "queued")]


def test_prune_forgets_identifiers_whose_window_has_ended(tmp_path):
    async def scenario(path):
        async with running(path, Targets(number())) as (manager, _, clock):
            await manager.submit(
                entity_id="number.dimmer", setpoint=Decimal(50), origin=Origin.USER, key="once"
            )
            await manager.prune()
            kept = set(manager._book._first)
            await clock.advance(61)  # past dedup_seconds
            await manager.prune()
            return kept, set(manager._book._first)

    kept, after = asyncio.run(scenario(tmp_path))
    assert kept == {"once"}
    assert after == set()


def test_the_manager_is_available_only_with_a_log(tmp_path):
    async def scenario(path):
        async with running(path, Targets(number())) as (manager, _, _):
            return manager.available

    assert asyncio.run(scenario(tmp_path)) is True


def test_no_write_points_finds_nothing():
    source = NoWritePoints()

    assert source.write_target("number.x") is None
    assert source.block_reason("number.x") == "unknown_entity"
