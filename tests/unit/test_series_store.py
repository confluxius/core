import asyncio
import sqlite3
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest

from confluxius.storage.database import Database
from confluxius.storage.series import (
    SERIES_DB,
    SERIES_MIGRATIONS,
    delete_old,
    info_of,
    insert_version,
    list_latest,
    list_versions,
    read_series,
)

T0 = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
STEP = 900


def run(tmp_path, work):
    async def scenario():
        db = Database(tmp_path / SERIES_DB, migrations=SERIES_MIGRATIONS, thread_name="series-test")
        await db.open(T0)
        try:
            return await db.call(work)
        finally:
            await db.close()

    return asyncio.run(scenario())


def points(start: datetime, values: list[str]) -> list[tuple[int, str]]:
    first = int(start.timestamp())
    return [(first + i * STEP, value) for i, value in enumerate(values)]


def add(conn, key="a/price", at=T0, values=("1", "2", "3"), unit="", resolution_s=STEP, start=T0):
    conn.execute("BEGIN IMMEDIATE")
    try:
        result = insert_version(
            conn,
            key=key,
            created_at=at,
            resolution_s=resolution_s,
            unit=unit,
            points=points(start, list(values)),
        )
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return result


def test_first_publish_is_version_one_and_second_with_other_values_is_version_two(tmp_path):
    def work(conn):
        return add(conn), add(conn, at=T0 + timedelta(hours=1), values=("1", "2", "4"))

    assert run(tmp_path, work) == ((1, True), (2, True))


def test_same_points_create_no_new_version(tmp_path):
    def work(conn):
        add(conn)
        again = add(conn, at=T0 + timedelta(hours=1))
        return again, len(list_versions(conn, "a/price", 50))

    assert run(tmp_path, work) == ((1, False), 1)


def test_ten_point_zero_equals_ten(tmp_path):
    def work(conn):
        add(conn, values=("10", "2.50"))
        return add(conn, at=T0 + timedelta(hours=1), values=("10.0", "2.5"))

    assert run(tmp_path, work) == (1, False)


def test_other_unit_or_resolution_creates_a_new_version(tmp_path):
    def work(conn):
        add(conn, unit="ct/kWh")
        by_unit = add(conn, at=T0 + timedelta(hours=1), unit="EUR/MWh")
        by_resolution = add(conn, at=T0 + timedelta(hours=2), unit="EUR/MWh", resolution_s=3600)
        return by_unit, by_resolution

    assert run(tmp_path, work) == ((2, True), (3, True))


def test_old_version_stays_readable_by_version_and_by_as_of(tmp_path):
    later = T0 + timedelta(hours=1)

    def work(conn):
        add(conn, values=("1", "2"))
        add(conn, at=later, values=("9", "9"))
        newest = read_series(conn, "a/price")
        first = read_series(conn, "a/price", version=1)
        between = read_series(conn, "a/price", as_of=T0 + timedelta(minutes=30))
        before = read_series(conn, "a/price", as_of=T0 - timedelta(seconds=1))
        unknown = read_series(conn, "a/price", version=7)
        return newest, first, between, before, unknown

    newest, first, between, before, unknown = run(tmp_path, work)
    assert newest.version == 2 and newest.created_at == later
    assert first.version == 1 and [p.value for p in first.points] == [Decimal(1), Decimal(2)]
    assert between.version == 1
    assert before is None and unknown is None


def test_points_in_the_past_across_midnight_utc_and_dst_days_are_kept(tmp_path):
    spring = datetime(2026, 3, 28, 23, 0, tzinfo=UTC)  # the evening before the spring change
    autumn = datetime(2026, 10, 24, 23, 45, tzinfo=UTC)  # across midnight, before the autumn change

    def work(conn):
        add(
            conn, key="a/spring", start=spring, values=("1", "2", "3", "4", "5", "6", "7", "8", "9")
        )
        add(conn, key="a/autumn", start=autumn, values=("1", "2", "3", "4"))
        window = read_series(
            conn,
            "a/spring",
            start_s=int(datetime(2026, 3, 28, 23, 30, tzinfo=UTC).timestamp()),
            end_s=int(datetime(2026, 3, 29, 0, 15, tzinfo=UTC).timestamp()),
        )
        autumn_all = read_series(conn, "a/autumn")
        return window, autumn_all

    window, autumn_all = run(tmp_path, work)
    assert [p.start for p in window.points] == [
        datetime(2026, 3, 28, 23, 30, tzinfo=UTC),
        datetime(2026, 3, 28, 23, 45, tzinfo=UTC),
        datetime(2026, 3, 29, 0, 0, tzinfo=UTC),
    ]  # half open: the point at 00:15 is out
    assert autumn_all.points[0].start == autumn and len(autumn_all.points) == 4


def test_triggers_refuse_update_replace_and_deleting_the_newest_version(tmp_path):
    def work(conn):
        add(conn)
        add(conn, at=T0 + timedelta(hours=1), values=("5",))
        refused = []
        for sql in (
            "UPDATE series_versions SET unit = 'x'",
            "UPDATE series_points SET value = '0'",
            "INSERT INTO series_versions VALUES ('a/price', 2, 'x', 900, '', 0, NULL, NULL)",
            "INSERT INTO series_points VALUES ('a/price', 2, 1, '1')",
            "DELETE FROM series_versions WHERE key = 'a/price' AND version = 2",
            "DELETE FROM series_points WHERE key = 'a/price' AND version = 2",
        ):
            try:
                conn.execute(sql)
            except sqlite3.DatabaseError:
                refused.append(sql)
        conn.execute("DELETE FROM series_points WHERE key = 'a/price' AND version = 1")
        conn.execute("DELETE FROM series_versions WHERE key = 'a/price' AND version = 1")
        return len(refused), [v.version for v in list_versions(conn, "a/price", 50)]

    assert run(tmp_path, work) == (6, [2])


def test_delete_old_keeps_the_newest_version_of_every_key_and_respects_the_batch_limit(tmp_path):
    def work(conn):
        for key in ("a/x", "a/y"):
            for n in range(3):
                add(conn, key=key, at=T0 + timedelta(hours=n), values=(str(n),))
        cutoff = T0 + timedelta(days=30)
        first = delete_old(conn, cutoff, 2)
        rest = delete_old(conn, cutoff, 50)
        left = {k: [v.version for v in list_versions(conn, k, 50)] for k in ("a/x", "a/y")}
        points_left = conn.execute("SELECT COUNT(*) FROM series_points").fetchone()[0]
        return first, rest, left, points_left

    first, rest, left, points_left = run(tmp_path, work)
    assert (first, rest) == (2, 2)
    assert left == {"a/x": [3], "a/y": [3]}
    assert points_left == 2  # the points of the deleted versions went with them


def test_delete_old_leaves_versions_that_are_not_old_enough(tmp_path):
    def work(conn):
        add(conn, at=T0)
        add(conn, at=T0 + timedelta(days=1), values=("7",))
        add(conn, at=T0 + timedelta(days=2), values=("8",))
        return delete_old(conn, T0 + timedelta(days=1), 50), [
            v.version for v in list_versions(conn, "a/price", 50)
        ]

    assert run(tmp_path, work) == (1, [3, 2])


def test_an_aborted_transaction_leaves_neither_version_nor_points(tmp_path):
    def work(conn):
        conn.execute("BEGIN IMMEDIATE")
        insert_version(
            conn,
            key="a/price",
            created_at=T0,
            resolution_s=STEP,
            unit="",
            points=points(T0, ["1", "2"]),
        )
        conn.execute("ROLLBACK")  # the process dies before the commit
        return list_latest(conn), conn.execute("SELECT COUNT(*) FROM series_points").fetchone()[0]

    assert run(tmp_path, work) == ([], 0)


def test_a_connection_lost_before_commit_leaves_nothing_after_reopening(tmp_path):
    async def prepare():
        db = Database(tmp_path / SERIES_DB, migrations=SERIES_MIGRATIONS, thread_name="series-test")
        await db.open(T0)
        await db.close()

    asyncio.run(prepare())
    conn = sqlite3.connect(tmp_path / SERIES_DB, isolation_level=None)
    conn.execute("BEGIN IMMEDIATE")
    insert_version(
        conn,
        key="a/price",
        created_at=T0,
        resolution_s=STEP,
        unit="",
        points=points(T0, ["1", "2"]),
    )
    conn.close()  # the process dies: no COMMIT

    def work(conn):
        return list_latest(conn), conn.execute("SELECT COUNT(*) FROM series_points").fetchone()[0]

    assert run(tmp_path, work) == ([], 0)


def test_a_failing_insert_rolls_back_the_whole_version(tmp_path):
    def work(conn):
        with pytest.raises(sqlite3.DatabaseError):
            add(conn, values=("1", "2"), start=T0)
            conn.execute("BEGIN IMMEDIATE")
            try:
                # the second point repeats a start: the primary key refuses it half way through
                insert_version(
                    conn,
                    key="a/price",
                    created_at=T0 + timedelta(hours=1),
                    resolution_s=STEP,
                    unit="",
                    points=[(int(T0.timestamp()), "5"), (int(T0.timestamp()), "6")],
                )
                conn.execute("COMMIT")
            except BaseException:
                conn.execute("ROLLBACK")
                raise
        return [v.version for v in list_versions(conn, "a/price", 50)]

    assert run(tmp_path, work) == [1]


def test_list_latest_counts_versions_and_reports_first_and_last_point(tmp_path):
    def work(conn):
        add(conn, key="a/x", values=("1", "2", "3"), unit="ct/kWh")
        add(conn, key="a/x", at=T0 + timedelta(hours=1), values=("1", "2", "3", "4"), unit="ct/kWh")
        add(conn, key="b/y", values=("5",))
        return list_latest(conn), info_of(conn, "a/x", 1), info_of(conn, "zz/none")

    latest, old, none = run(tmp_path, work)
    assert [i.key for i in latest] == ["a/x", "b/y"]
    x = latest[0]
    assert (x.version, x.versions, x.point_count, x.unit) == (2, 2, 4, "ct/kWh")
    assert x.first == T0 and x.last == T0 + timedelta(seconds=3 * STEP)
    assert x.resolution_seconds == STEP and x.created_at == T0 + timedelta(hours=1)
    assert old.version == 1 and old.point_count == 3
    assert none is None
