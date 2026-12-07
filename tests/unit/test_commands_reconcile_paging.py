"""The reconciliation reads the log page by page and closes commands of a vanished entity."""

import asyncio

from command_fixtures import Targets, all_rows, stamp
from test_command_reconcile import DIMMER, Value, events_of, with_unknown

from confluxius.core.commands import CommandState as S
from confluxius.storage.commands import NewCommand, insert_command, set_state, unknown_unreconciled


def go(tmp_path, scenario):
    return asyncio.run(scenario(tmp_path))


def add_unknown(conn, count, entity_id, clock, first=0):
    at = stamp(-60, clock)
    for number_ in range(first, first + count):
        command_id = insert_command(
            conn,
            NewCommand(
                key=f"extra{number_}",
                entity_id=entity_id,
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
        # as the start finds a command that was sent and never answered
        set_state(conn, command_id, S.UNKNOWN, at=at, reason="restart", recovery=True)


def test_reconcile_reads_past_the_first_page(tmp_path):
    async def scenario(path):
        # 510 commands that cannot be decided (control is off for their entity), then 10 that can
        stuck = Targets(DIMMER, reasons={"number.stuck": "control_off"})
        manager, db, clock, _executor = await with_unknown(
            path, Value(51), targets=stuck, count=510, entity_id="number.stuck"
        )
        try:
            await db.call(lambda conn: add_unknown(conn, 10, "number.dimmer", clock))
            done = await manager.reconcile()
            rows = await all_rows(db)
            return done, [r for r in rows if r.entity_id == "number.dimmer"]
        finally:
            await manager.stop()
            await db.close()

    done, decided = go(tmp_path, scenario)
    assert done == 10
    assert len(decided) == 10
    assert all(r.reconciled == 1 for r in decided)


def test_reconcile_marks_a_vanished_entity(tmp_path):
    async def scenario(path):
        manager, db, _clock, _executor = await with_unknown(
            path, Value(50), entity_id="number.gone"
        )
        try:
            done = await manager.reconcile()
            rows = await all_rows(db)
            return done, rows[0], await events_of(db, rows[0].id)
        finally:
            await manager.stop()
            await db.close()

    done, row, events = go(tmp_path, scenario)
    assert done == 1
    assert (row.state, row.reconciled) == ("unknown", 1)
    assert events[-1] == ("unknown", "entity_gone")


def test_a_blocked_entity_that_still_exists_stays_open(tmp_path):
    async def scenario(path):
        blocked = Targets(DIMMER, reasons={"number.dimmer": "control_off"})
        manager, db, _clock, _executor = await with_unknown(path, Value(50), targets=blocked)
        try:
            done = await manager.reconcile()
            return done, (await all_rows(db))[0].reconciled
        finally:
            await manager.stop()
            await db.close()

    assert go(tmp_path, scenario) == (0, 0)


def test_unknown_unreconciled_after(tmp_path):
    async def scenario(path):
        manager, db, _clock, _executor = await with_unknown(path, Value(None), count=3)
        try:
            ids = [r.id for r in await all_rows(db)]
            first = await db.call(lambda conn: unknown_unreconciled(conn))
            after = await db.call(lambda conn: unknown_unreconciled(conn, after=ids[0]))
            limited = await db.call(lambda conn: unknown_unreconciled(conn, after=0, limit=2))
            return ids, [row[0] for row in first], [row[0] for row in after], len(limited)
        finally:
            await manager.stop()
            await db.close()

    ids, first, after, limited = go(tmp_path, scenario)
    assert first == ids
    assert after == ids[1:]
    assert limited == 2
