import asyncio
import sqlite3
from datetime import UTC, datetime

import pytest

from confluxius.core.commands import CommandState as S
from confluxius.core.commands import InvalidTransition
from confluxius.storage.commands import (
    COMMANDS_DB,
    COMMANDS_MIGRATIONS,
    NewCommand,
    bump_duplicates,
    counts_by_state,
    fetch_command,
    insert_command,
    mark_reconciled,
    next_id,
    oldest_open,
    prune,
    recent_for_rebuild,
    recover,
    set_state,
    unknown_unreconciled,
)
from confluxius.storage.database import Database, SchemaTooNew

NOW = datetime(2026, 11, 22, 12, 0, tzinfo=UTC)
T0 = "2026-11-22T12:00:00Z"
T1 = "2026-11-22T12:00:05Z"
OLD = "2025-01-01T00:00:00Z"


def run(tmp_path, work):
    async def scenario():
        db = Database(
            tmp_path / COMMANDS_DB,
            migrations=COMMANDS_MIGRATIONS,
            thread_name="commands-test",
            synchronous="FULL",
        )
        await db.open(NOW)
        try:
            return await db.call(work)
        finally:
            await db.close()

    return asyncio.run(scenario())


def add(conn, state=S.QUEUED, *, key="k", at=T0, setpoint="50", point="brightness"):
    return insert_command(
        conn,
        NewCommand(
            key=key,
            entity_id="number.dimmer",
            integration="shelly",
            device_key="abc",
            point=point,
            setpoint=setpoint,
            origin="user",
            created_at=at,
            state=state,
            at=at,
        ),
    )


def move(conn, command_id, *states, at=T1):
    for state in states:
        set_state(conn, command_id, state, at=at, sent_at=at if state is S.SENT else None)


def events_of(conn, command_id):
    rows = conn.execute(
        "SELECT state FROM command_events WHERE command_id = ? ORDER BY id", (command_id,)
    )
    return [row[0] for row in rows]


def state_of(conn, command_id):
    return conn.execute("SELECT state FROM commands WHERE id = ?", (command_id,)).fetchone()[0]


def test_insert_and_set_state_write_row_and_events(tmp_path):
    def work(conn):
        command_id = add(conn)
        move(conn, command_id, S.SENT, S.CONFIRMED)
        row = conn.execute(
            "SELECT state, sent_at, setpoint, updated_at FROM commands WHERE id = ?",
            (command_id,),
        ).fetchone()
        return row, events_of(conn, command_id)

    row, events = run(tmp_path, work)
    assert row == ("confirmed", T1, "50", T1)
    assert events == ["requested", "validated", "queued", "sent", "confirmed"]


def test_a_rejected_command_has_a_row_with_reason_and_two_events(tmp_path):
    def work(conn):
        command_id = insert_command(
            conn,
            NewCommand(
                key=None,
                entity_id="x",
                integration="",
                device_key="",
                point="",
                setpoint="7",
                origin="automation",
                created_at=T0,
                state=S.REJECTED,
                reason="unknown_entity",
                at=T0,
            ),
        )
        return conn.execute(
            "SELECT state, reason FROM commands WHERE id = ?", (command_id,)
        ).fetchone(), events_of(conn, command_id)

    row, events = run(tmp_path, work)
    assert row == ("rejected", "unknown_entity")
    assert events == ["requested", "rejected"]


def test_an_invalid_transition_changes_nothing(tmp_path):
    def work(conn):
        command_id = add(conn)
        with pytest.raises(InvalidTransition):
            set_state(conn, command_id, S.CONFIRMED, at=T1)
        return state_of(conn, command_id), events_of(conn, command_id)

    state, events = run(tmp_path, work)
    assert state == "queued"
    assert events == ["requested", "validated", "queued"]


def test_end_state_rows_are_immutable(tmp_path):
    def work(conn):
        command_id = add(conn)
        move(conn, command_id, S.SENT, S.CONFIRMED)
        for statement in (
            "UPDATE commands SET setpoint = '99' WHERE id = ?",
            "UPDATE commands SET readback = '1' WHERE id = ?",
            "UPDATE commands SET key = 'other' WHERE id = ?",
            "UPDATE commands SET state = 'failed' WHERE id = ?",
            "UPDATE commands SET reconciled = 1 WHERE id = ?",
            "UPDATE commands SET duplicates = -1 WHERE id = ?",
            "DELETE FROM commands WHERE id = ?",
            "DELETE FROM command_events WHERE command_id = ?",
            "UPDATE command_events SET state = 'sent' WHERE command_id = ?",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(statement, (command_id,))
        bump_duplicates(conn, command_id)  # the one allowed change of an end row
        return conn.execute(
            "SELECT duplicates FROM commands WHERE id = ?", (command_id,)
        ).fetchone()[0]

    assert run(tmp_path, work) == 1


def test_triggers_allow_only_the_two_recovery_transitions(tmp_path):
    def update(conn, command_id, state):
        conn.execute("UPDATE commands SET state = ? WHERE id = ?", (state, command_id))

    def work(conn):
        unconfirmed = add(conn, key="a")
        move(conn, unconfirmed, S.SENT, S.UNCONFIRMED)
        update(conn, unconfirmed, "unknown")  # unconfirmed -> unknown
        confirmed = add(conn, key="b")
        move(conn, confirmed, S.SENT, S.CONFIRMED)
        failed = add(conn, key="c")
        move(conn, failed, S.FAILED)
        queued = add(conn, key="d")
        for command_id, target in (
            (confirmed, "unknown"),
            (failed, "unknown"),
            (queued, "confirmed"),
        ):
            with pytest.raises(sqlite3.IntegrityError):
                update(conn, command_id, target)
        update(conn, queued, "failed")  # queued -> failed
        return state_of(conn, unconfirmed), state_of(conn, queued)

    assert run(tmp_path, work) == ("unknown", "failed")


def test_reconciled_may_only_go_from_zero_to_one_on_unknown(tmp_path):
    def work(conn):
        command_id = add(conn)
        move(conn, command_id, S.SENT)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE commands SET reconciled = 1 WHERE id = ?", (command_id,))
        recover(conn, at=T1)
        conn.execute("UPDATE commands SET reconciled = 1 WHERE id = ?", (command_id,))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("UPDATE commands SET reconciled = 0 WHERE id = ?", (command_id,))

    run(tmp_path, work)


def test_recover_moves_open_rows_and_logs_events(tmp_path):
    def work(conn):
        ids = {}
        ids["requested"] = add(conn, S.REQUESTED, key="r")
        ids["queued"] = add(conn, key="q")
        ids["validated"] = add(conn, S.REQUESTED, key="v")
        move(conn, ids["validated"], S.VALIDATED)
        ids["sent"] = add(conn, key="s")
        move(conn, ids["sent"], S.SENT)
        ids["pending"] = add(conn, key="p")
        move(conn, ids["pending"], S.SENT, S.PENDING_CONFIRMATION)
        ids["unconfirmed"] = add(conn, key="u")
        move(conn, ids["unconfirmed"], S.SENT, S.UNCONFIRMED)
        ids["confirmed"] = add(conn, key="c")
        move(conn, ids["confirmed"], S.SENT, S.CONFIRMED)
        first = recover(conn, at=T1)
        second = recover(conn, at=T1)
        states = {name: state_of(conn, command_id) for name, command_id in ids.items()}
        last_event = conn.execute(
            "SELECT state, reason FROM command_events WHERE command_id = ? ORDER BY id DESC",
            (ids["sent"],),
        ).fetchone()
        return first, second, states, last_event

    first, second, states, last_event = run(tmp_path, work)
    assert first == {"failed": 3, "unknown": 3}
    assert second == {"failed": 0, "unknown": 0}
    assert states == {
        "requested": "failed",
        "queued": "failed",
        "validated": "failed",
        "sent": "unknown",
        "pending": "unknown",
        "unconfirmed": "unknown",
        "confirmed": "confirmed",
    }
    assert last_event == ("unknown", "restart")


def test_prune_removes_old_end_rows_in_batches_and_keeps_the_rest(tmp_path):
    def work(conn):
        for number in range(600):
            command_id = add(conn, key=f"k{number}", at=OLD)
            move(conn, command_id, S.SENT, S.CONFIRMED, at=OLD)
        unknown = add(conn, key="u", at=OLD)
        move(conn, unknown, S.SENT, at=OLD)
        recover(conn, at=OLD)
        open_one = add(conn, key="o", at=OLD)
        recent = add(conn, key="n", at=T0)
        move(conn, recent, S.SENT, S.CONFIRMED, at=T0)
        counts = [prune(conn, before="2026-01-01T00:00:00Z", limit=500) for _ in range(3)]
        left = conn.execute("SELECT COUNT(*) FROM commands").fetchone()[0]
        orphans = conn.execute(
            "SELECT COUNT(*) FROM command_events WHERE command_id NOT IN (SELECT id FROM commands)"
        ).fetchone()[0]
        return counts, left, orphans, state_of(conn, unknown), state_of(conn, open_one)

    counts, left, orphans, unknown_state, open_state = run(tmp_path, work)
    assert counts == [500, 100, 0]
    assert left == 3  # unknown (not reconciled), the open one and the recent one
    assert orphans == 0
    assert (unknown_state, open_state) == ("unknown", "queued")


def test_reconciled_unknown_rows_are_pruned_too(tmp_path):
    def work(conn):
        command_id = add(conn, at=OLD)
        move(conn, command_id, S.SENT, at=OLD)
        recover(conn, at=OLD)
        conn.execute("UPDATE commands SET reconciled = 1 WHERE id = ?", (command_id,))
        return prune(conn, before="2026-01-01T00:00:00Z")

    assert run(tmp_path, work) == 1


def test_a_direct_delete_is_refused_even_for_old_rows(tmp_path):
    def work(conn):
        command_id = add(conn, at=OLD)
        move(conn, command_id, S.SENT, S.CONFIRMED, at=OLD)
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("DELETE FROM commands WHERE id = ?", (command_id,))

    run(tmp_path, work)


def test_recent_for_rebuild_returns_rows_since(tmp_path):
    def work(conn):
        old = add(conn, key="old", at=OLD)
        move(conn, old, S.SENT, S.CONFIRMED, at=OLD)
        sent = add(conn, key="sent", at=T0)
        move(conn, sent, S.SENT)
        add(conn, key="queued", at="2026-11-22T12:00:10Z")
        return recent_for_rebuild(conn, since=T0)

    rows = run(tmp_path, work)
    assert [row.key for row in rows] == ["sent", "queued"]
    sent = rows[0]
    assert (sent.state, sent.sent_at, sent.setpoint) == ("sent", T1, "50")
    assert (sent.integration, sent.device_key, sent.point) == ("shelly", "abc", "brightness")
    assert rows[1].sent_at is None


def test_counts_and_oldest_open(tmp_path):
    def work(conn):
        a = add(conn, key="a", at=T0)
        move(conn, a, S.SENT, S.CONFIRMED)
        add(conn, key="b", at="2026-11-22T12:00:09Z")
        add(conn, key="c", at="2026-11-22T12:00:08Z")
        return counts_by_state(conn), oldest_open(conn)

    counts, oldest = run(tmp_path, work)
    assert counts == {"confirmed": 1, "queued": 2}
    assert oldest == "2026-11-22T12:00:08Z"


def test_oldest_open_is_none_without_open_commands(tmp_path):
    assert run(tmp_path, oldest_open) is None


def test_schema_too_new_is_refused(tmp_path):
    path = tmp_path / COMMANDS_DB
    conn = sqlite3.connect(path)
    conn.execute(f"PRAGMA user_version = {len(COMMANDS_MIGRATIONS) + 1}")
    conn.close()

    async def scenario():
        db = Database(path, migrations=COMMANDS_MIGRATIONS, recover=False)
        await db.open(NOW)

    with pytest.raises(SchemaTooNew):
        asyncio.run(scenario())


def test_next_id_follows_the_sequence_even_after_pruning(tmp_path):
    def work(conn):
        first = next_id(conn)
        a = insert_command(
            conn,
            NewCommand(
                command_id=first,
                key=None,
                entity_id="x",
                integration="i",
                device_key="d",
                point="p",
                setpoint="1",
                origin="user",
                created_at=OLD,
                state=S.QUEUED,
                at=OLD,
            ),
        )
        move(conn, a, S.SENT, S.CONFIRMED, at=OLD)
        prune(conn, before="2026-01-01T00:00:00Z")
        return first, a, next_id(conn)

    first, a, after = run(tmp_path, work)
    assert (first, a) == (1, 1)
    assert after == 2  # AUTOINCREMENT does not reuse a pruned id


def test_a_rejection_stores_retry_after_and_conflicts_with(tmp_path):
    def work(conn):
        first = add(conn)
        second = insert_command(
            conn,
            NewCommand(
                key="k",
                entity_id="x",
                integration="i",
                device_key="d",
                point="p",
                setpoint="1",
                origin="user",
                created_at=T0,
                state=S.REJECTED,
                reason="too_soon",
                retry_after=12.5,
                conflicts_with=first,
                at=T0,
            ),
        )
        return first, fetch_command(conn, second), fetch_command(conn, 999)

    first, row, missing = run(tmp_path, work)
    assert missing is None
    assert (row.state, row.reason, row.retry_after, row.conflicts_with) == (
        "rejected",
        "too_soon",
        12.5,
        first,
    )
    assert (row.key, row.entity_id, row.setpoint, row.origin) == ("k", "x", "1", "user")
    assert (row.duplicates, row.readback, row.sent_at, row.reconciled) == (0, None, None, 0)


def test_reason_and_updated_at_of_an_end_row_cannot_change_without_a_transition(tmp_path):
    def work(conn):
        command_id = add(conn)
        move(conn, command_id, S.SENT, S.CONFIRMED)
        for statement in (
            "UPDATE commands SET reason = 'tampered' WHERE id = ?",
            "UPDATE commands SET updated_at = '2000-01-01T00:00:00Z' WHERE id = ?",
        ):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(statement, (command_id,))

    run(tmp_path, work)


def test_the_maintenance_row_can_neither_be_deleted_nor_added(tmp_path):
    def work(conn):
        command_id = add(conn)
        move(conn, command_id, S.SENT, S.CONFIRMED)
        for statement in ("DELETE FROM maintenance", "INSERT INTO maintenance VALUES (1)"):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(statement)
        with pytest.raises(sqlite3.IntegrityError):  # the guard still holds
            conn.execute("DELETE FROM command_events WHERE command_id = ?", (command_id,))

    run(tmp_path, work)


def test_an_old_database_migrates_to_schema_two(tmp_path):
    async def scenario():
        first = Database(
            tmp_path / COMMANDS_DB,
            migrations=COMMANDS_MIGRATIONS[:1],
            thread_name="commands-old",
            synchronous="FULL",
        )
        await first.open(NOW)
        await first.close()
        second = Database(
            tmp_path / COMMANDS_DB,
            migrations=COMMANDS_MIGRATIONS,
            thread_name="commands-new",
            synchronous="FULL",
        )
        await second.open(NOW)
        try:
            return await second.call(lambda conn: conn.execute("PRAGMA user_version").fetchone()[0])
        finally:
            await second.close()

    assert len(COMMANDS_MIGRATIONS) == 3
    assert asyncio.run(scenario()) == 3


def unknown_row(conn, *, setpoint="50", at=T0):
    command_id = add(conn, setpoint=setpoint, at=at)
    move(conn, command_id, S.SENT)
    recover(conn, at=T1)
    return command_id


def test_mark_reconciled_sets_flag_and_appends_event(tmp_path):
    def work(conn):
        command_id = unknown_row(conn)
        mark_reconciled(conn, command_id, at=T1, reason="reconciled_match")
        row = fetch_command(conn, command_id)
        return (
            row,
            events_of(conn, command_id),
            conn.execute(
                "SELECT reason FROM command_events WHERE command_id = ? ORDER BY id DESC LIMIT 1",
                (command_id,),
            ).fetchone()[0],
        )

    row, events, last_reason = run(tmp_path, work)
    assert (row.state, row.reconciled) == ("unknown", 1)
    assert events[-1] == "unknown" and last_reason == "reconciled_match"


def test_mark_reconciled_refuses_anything_but_an_open_unknown(tmp_path):
    def work(conn):
        confirmed = add(conn, key="a")
        move(conn, confirmed, S.SENT, S.CONFIRMED)
        with pytest.raises(sqlite3.DatabaseError):
            mark_reconciled(conn, confirmed, at=T1, reason="reconciled_match")
        unknown = unknown_row(conn)
        mark_reconciled(conn, unknown, at=T1, reason="reconciled_match")
        with pytest.raises(sqlite3.DatabaseError):  # only once
            mark_reconciled(conn, unknown, at=T1, reason="reconciled_match")

    run(tmp_path, work)


def test_unknown_unreconciled_lists_only_open_unknown(tmp_path):
    def work(conn):
        first = unknown_row(conn, setpoint="10")
        second = unknown_row(conn, setpoint="20")
        confirmed = add(conn, key="c")
        move(conn, confirmed, S.SENT, S.CONFIRMED)
        mark_reconciled(conn, first, at=T1, reason="reconciled_differs")
        return unknown_unreconciled(conn), second

    listed, second = run(tmp_path, work)
    assert listed == [(second, "number.dimmer", "20")]


def test_counts_by_state_ignores_reconciled_unknown(tmp_path):
    def work(conn):
        first = unknown_row(conn)
        unknown_row(conn)
        mark_reconciled(conn, first, at=T1, reason="reconciled_match")
        return counts_by_state(conn)

    assert run(tmp_path, work).get("unknown") == 1


def test_a_reconciled_unknown_row_is_prunable(tmp_path):
    def work(conn):
        command_id = unknown_row(conn, at=OLD)
        open_one = unknown_row(conn, at=OLD)
        mark_reconciled(conn, command_id, at=OLD, reason="reconciled_match")
        deleted = prune(conn, before="2027-01-01T00:00:00Z")
        left = [row[0] for row in conn.execute("SELECT id FROM commands")]
        return deleted, left, open_one

    deleted, left, open_one = run(tmp_path, work)
    assert deleted == 1 and left == [open_one]


def test_schema_three_adds_actor_and_keeps_rows_of_schema_two(tmp_path):
    import asyncio

    from command_fixtures import NOW

    from confluxius.storage.commands import COMMANDS_DB, COMMANDS_MIGRATIONS, fetch_command
    from confluxius.storage.database import Database

    async def scenario():
        old = Database(
            tmp_path / COMMANDS_DB,
            migrations=COMMANDS_MIGRATIONS[:1],
            thread_name="commands-old",
            synchronous="FULL",
        )
        await old.open(NOW)
        await old.call(
            lambda conn: conn.execute(
                "INSERT INTO commands (entity_id, setpoint, origin, state, created_at, updated_at)"
                " VALUES ('number.x', '5', 'user', 'queued', 't', 't')"
            )
        )
        await old.close()
        new = Database(
            tmp_path / COMMANDS_DB,
            migrations=COMMANDS_MIGRATIONS,
            thread_name="commands-new",
            synchronous="FULL",
        )
        await new.open(NOW)
        row = await new.call(lambda conn: fetch_command(conn, 1))
        await new.close()
        return row

    row = asyncio.run(scenario())
    assert row is not None and row.actor is None and row.entity_id == "number.x"


def test_actor_of_an_ended_command_cannot_change(tmp_path):
    import asyncio
    import sqlite3

    import pytest
    from command_fixtures import NOW

    from confluxius.storage.commands import COMMANDS_DB, COMMANDS_MIGRATIONS
    from confluxius.storage.database import Database

    async def scenario():
        db = Database(
            tmp_path / COMMANDS_DB,
            migrations=COMMANDS_MIGRATIONS,
            thread_name="commands-actor",
            synchronous="FULL",
        )
        await db.open(NOW)
        await db.call(
            lambda conn: conn.execute(
                "INSERT INTO commands (entity_id, setpoint, origin, state, created_at,"
                " updated_at, actor) VALUES ('number.x', '5', 'user', 'rejected', 't', 't', 7)"
            )
        )
        try:
            with pytest.raises(sqlite3.Error):
                await db.call(lambda conn: conn.execute("UPDATE commands SET actor = 99"))
            return await db.call(lambda conn: conn.execute("SELECT actor FROM commands").fetchone())
        finally:
            await db.close()

    assert asyncio.run(scenario()) == (7,)
