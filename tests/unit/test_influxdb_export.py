"""The send loop of the InfluxDB export against fakes of the feed and the server."""

import itertools
import json
import logging
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from influx_fakes import (
    NOW_MS,
    OLD_MS,
    FakeContext,
    accepted,
    answer,
    numbers,
    recorded,
    row,
    rows,
    run_plugin,
)

from confluxius.integrations.influxdb_export.plugin import InfluxdbExport
from confluxius.plugin_api import CommunicationError, Priority
from confluxius.plugin_api.history import HistoryGap
from confluxius.plugin_api.schema import validate

PLUGIN = Path(__file__).parents[2] / "src" / "confluxius" / "integrations" / "influxdb_export"


def done(context):
    return lambda: context.feed.position == len(context.feed.items)


def sent_times(context, count):
    return lambda: len(context.influx.bodies) >= count


def in_turn(*results):
    """Answer with these one after the other, then accept."""
    waiting = list(results)
    return lambda _lines: waiting.pop(0) if waiting else accepted()


def conflict(count=1):
    return recorded(1, "type_conflict_all", dropped=count)


def refusing(bad):
    """Refuses every request that holds one of the numbers in `bad`."""

    def respond(lines):
        found = set(numbers(b"\n".join(lines))) & bad
        return conflict(len(found)) if found else accepted()

    return respond


def states_at_sleeps(context, plugin_states):
    """Collects the state the plugin shows whenever it pauses."""
    holder = {}
    original = InfluxdbExport.setup

    async def setup(self, ctx):
        holder["plugin"] = self
        await original(self, ctx)

    context.on_sleep = lambda: plugin_states.append(holder["plugin"].describe()["state"])
    return setup


@pytest.fixture
def states(monkeypatch):
    def watch(context):
        seen = []
        monkeypatch.setattr(InfluxdbExport, "setup", states_at_sleeps(context, seen))
        return seen

    return watch


# --- the normal way ---------------------------------------------------------------------------


def test_rows_go_out_in_packets_and_are_confirmed_after_204():
    context = FakeContext(rows(2500))

    plugin = run_plugin(context, done(context))

    assert [len(numbers(b)) for b in context.influx.bodies] == [1000, 1000, 500]
    assert context.feed.commits == [1000, 2000, 2500]
    assert plugin.counters() == {"sent": 2500, "refused": 0, "send_errors": 0}
    assert set(context.influx.priorities) == {Priority.MANUAL}
    shown = plugin.describe()
    assert (shown["state"], shown["cause"], shown["backlog_since"]) == ("ok", "", None)
    assert shown["last_success"].startswith("2026-11-27T12:00:0")
    assert context.selections and len(context.selections) == 1


def test_the_request_is_the_one_of_the_target():
    context = FakeContext(rows(1), version=2, database=None, org="o", bucket="b", token="t")

    run_plugin(context, done(context))

    method, path, query, headers = context.influx.requests[0]
    assert (method, path) == ("POST", "/api/v2/write")
    assert query == {"org": "o", "bucket": "b", "precision": "ms"}
    assert ("Authorization", "Token t") in headers


def test_a_batch_without_anything_to_send_is_confirmed_without_a_request():
    context = FakeContext(rows(5))
    context.feed.hidden = {1, 2, 3, 4, 5}

    plugin = run_plugin(context, done(context))

    assert (context.influx.bodies, plugin.describe()["state"]) == ([], "starting")


def test_while_the_feed_holds_rows_back_it_waits():
    context = FakeContext(rows(5))
    context.feed.held = 3

    run_plugin(context, lambda: len(context.sleeps) >= 3)

    assert (context.feed.position, context.sleeps[-1]) == (2, 10.0)


# --- nothing is lost --------------------------------------------------------------------------


def test_a_server_that_refuses_every_write_never_moves_the_position():
    context = FakeContext(rows(10))
    context.influx.answer = lambda _lines: answer(400, b'{"error":"something new"}')

    plugin = run_plugin(context, sent_times(context, 50))

    assert (context.feed.position, context.feed.commits) == (0, [])
    assert plugin.counters()["refused"] == 0
    assert plugin.describe()["state"] == "unreachable"


@pytest.mark.parametrize(
    ("failure", "counted"),
    [
        (CommunicationError("response_timeout"), 3),
        (CommunicationError("connection_closed"), 2),
        (CommunicationError("resource_unavailable"), 3),
        (ValueError("x"), 3),
    ],
)
def test_a_lost_answer_confirms_nothing_and_the_rows_are_sent_again(failure, counted):
    context = FakeContext(rows(10))
    context.influx.answer = in_turn(failure, failure, failure)

    plugin = run_plugin(context, done(context))

    assert context.influx.bodies[0] == context.influx.bodies[3]
    assert context.feed.commits == [10]
    assert plugin.counters() == {"sent": 10, "refused": 0, "send_errors": counted}


def test_pauses_grow_and_start_over_after_a_success():
    context = FakeContext(rows(1001))
    down = [answer(503)] * 8
    context.influx.answer = in_turn(*down, answer(204), answer(503))

    run_plugin(context, done(context))

    assert context.sleeps[:8] == [5, 10, 20, 40, 80, 160, 300, 300]
    assert context.sleeps[8:] == [1.0, 5, 10.0]  # catching up, the new outage, nothing more


def test_retry_after_is_honoured():
    context = FakeContext(rows(1))
    context.influx.answer = in_turn(answer(429, headers=(("retry-after", "120"),)))

    run_plugin(context, done(context))

    assert context.sleeps[0] == 120


def test_a_value_deselected_during_a_pause_is_not_sent():
    context = FakeContext(rows(3))

    def first(_lines):
        context.influx.answer = accepted
        context.feed.hidden = {2}
        return answer(503)

    context.influx.answer = first

    run_plugin(context, done(context))

    assert [numbers(b) for b in context.influx.bodies] == [[1, 2, 3], [1, 3]]


def test_a_dropped_connection_is_tried_once_more_at_once(caplog):
    context = FakeContext(rows(3))
    context.influx.answer = in_turn(CommunicationError("connection_closed"))

    plugin = run_plugin(context, done(context))

    assert [kind for kind, _ in context.events][:2] == ["read", "read"]
    assert plugin.counters()["send_errors"] == 0
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_a_single_row_that_is_too_large_is_never_discarded():
    context = FakeContext(rows(1))
    context.influx.answer = lambda _lines: answer(413)

    plugin = run_plugin(context, sent_times(context, 20))

    assert (context.feed.position, plugin.describe()["state"]) == (0, "too_large")
    assert plugin.counters()["refused"] == 0


def test_a_packet_too_large_is_sent_smaller():
    context = FakeContext(rows(100))
    context.influx.answer = lambda lines: answer(413) if len(lines) > 30 else accepted()

    plugin = run_plugin(context, done(context))

    assert sorted(n for b in context.influx.accepted for n in numbers(b)) == list(range(1, 101))
    assert plugin.counters() == {"sent": 100, "refused": 0, "send_errors": 0}


def test_a_packet_over_a_megabyte_is_read_smaller_without_a_request():
    context = FakeContext([row(n, "x" * 2000) for n in range(1, 1001)])

    plugin = run_plugin(context, done(context))

    assert context.feed.reads[:3] == [1000, 500, 250]
    assert max(len(b) for b in context.influx.bodies) <= 1_000_000
    assert plugin.counters()["sent"] == 1000


# --- refused rows -----------------------------------------------------------------------------


def test_one_bad_row_is_found_by_reading_less_and_the_rest_arrives():
    context = FakeContext(rows(100))
    context.influx.answer = refusing({37})

    plugin = run_plugin(context, done(context))

    arrived = sorted(n for b in context.influx.accepted for n in numbers(b))
    assert arrived == [n for n in range(1, 101) if n != 37]
    assert plugin.counters() == {"sent": 99, "refused": 1, "send_errors": 0}


def test_a_rejected_row_between_filtered_rows_does_not_stall():
    context = FakeContext(rows(40))
    context.feed.hidden = set(range(1, 41)) - {5, 23, 24}
    context.influx.answer = refusing({23})

    plugin = run_plugin(context, done(context))

    assert sorted(n for b in context.influx.accepted for n in numbers(b)) == [5, 24]
    assert plugin.counters()["refused"] == 1


@pytest.mark.parametrize("version", [1, 2])
def test_type_conflicts_in_every_write_do_not_pass_the_backlog(version, states):
    context = FakeContext(
        rows(500),
        **(
            {}
            if version == 1
            else {"version": 2, "database": None, "org": "o", "bucket": "b", "token": "t"}
        ),
    )
    context.influx.answer = lambda lines: recorded(version, "type_conflict_all", len(lines))
    seen = states(context)

    plugin = run_plugin(context, lambda: 300.0 in context.sleeps)

    assert context.feed.position <= 100
    assert "ok" not in seen and plugin.describe()["state"] == "all_refused"


def test_after_100_refusals_without_one_accepted_row_the_position_stays():
    context = FakeContext(rows(300))
    context.influx.answer = lambda lines: conflict(len(lines))

    plugin = run_plugin(context, lambda: context.sleeps.count(300.0) >= 3)

    assert (context.feed.position, plugin.counters()["refused"]) == (100, 100)
    assert plugin.counters()["send_errors"] >= 3
    assert plugin.describe()["state"] == "all_refused"


def test_it_goes_on_when_the_server_accepts_again():
    context = FakeContext(rows(300))
    context.influx.answer = lambda lines: conflict(len(lines))

    def repair():
        if context.sleeps[-1] == 300.0:
            context.influx.answer = accepted

    context.on_sleep = repair

    plugin = run_plugin(context, done(context))

    assert plugin.counters()["sent"] == 200 and plugin.describe()["state"] == "ok"


def test_a_rejected_series_among_accepted_ones_never_stops_the_target(states):
    items, bad, number = [], set(), 0
    for _round in range(2):
        number += 1
        items.append(row(number, entity="sensor.good"))
        for _ in range(150):
            number += 1
            items.append(row(number, entity="sensor.bad"))
            bad.add(number)
    items.append(row(number + 1, entity="sensor.good"))
    context = FakeContext(items)
    context.influx.answer = refusing(bad)
    seen = states(context)

    plugin = run_plugin(context, done(context))

    assert "all_refused" not in seen
    assert plugin.counters() == {"sent": 3, "refused": 300, "send_errors": 0}


@pytest.mark.parametrize("version", [1, 2])
def test_an_old_backlog_beyond_the_retention_is_passed(version):
    context = FakeContext(
        rows(2500),
        **(
            {}
            if version == 1
            else {"version": 2, "database": None, "org": "o", "bucket": "b", "token": "t"}
        ),
    )
    context.influx.answer = lambda lines: recorded(version, "retention_all", len(lines))

    plugin = run_plugin(context, done(context))

    assert plugin.counters() == {"sent": 0, "refused": 2500, "send_errors": 0}
    assert (plugin.describe()["state"], plugin.describe()["last_success"]) == ("rejected", None)
    assert len(context.influx.bodies) == 3


def test_old_rows_are_only_skipped_as_beyond_retention_when_they_are_old():
    context = FakeContext(rows(10, ts=NOW_MS - 600_000))
    context.influx.answer = lambda lines: recorded(1, "retention_all", len(lines))

    plugin = run_plugin(context, sent_times(context, 6))

    assert (context.feed.position, context.elapsed < 600) == (0, True)
    shown = plugin.describe()
    assert (shown["state"], shown["cause"]) == ("unreachable", "outside_retention")


@pytest.mark.parametrize("version", [1, 2])
def test_a_partial_write_is_counted_and_passed(version):
    context = FakeContext(
        rows(10),
        **(
            {}
            if version == 1
            else {"version": 2, "database": None, "org": "o", "bucket": "b", "token": "t"}
        ),
    )
    context.influx.answer = in_turn(recorded(version, "retention_mixed", 1))

    plugin = run_plugin(context, done(context))

    assert plugin.counters() == {"sent": 9, "refused": 1, "send_errors": 0}
    assert len(context.influx.bodies) == 1 and plugin.describe()["state"] == "ok"


def test_an_impossible_count_of_dropped_points_is_not_believed():
    context = FakeContext(rows(10))
    context.influx.answer = in_turn(recorded(1, "retention_all", 999))

    plugin = run_plugin(context, done(context))

    assert context.feed.reads[:2] == [1000, 500]
    assert plugin.counters() == {"sent": 10, "refused": 0, "send_errors": 0}


def test_unsendable_unreadable_and_unassigned_rows_count_once_however_often_it_is_sent():
    items = rows(10)
    items[3] = row(4, Decimal("Infinity"))
    context = FakeContext(items)
    context.feed.unreadable, context.feed.unassigned = {5}, {6}
    context.influx.answer = in_turn(answer(503), answer(503))

    plugin = run_plugin(context, done(context))

    assert plugin.counters() == {"sent": 7, "refused": 3, "send_errors": 2}


# --- pace -------------------------------------------------------------------------------------


def test_every_read_is_paced_also_after_a_rejection():
    context = FakeContext(rows(3000))
    context.influx.answer = refusing({1500})

    run_plugin(context, done(context))

    kinds = [kind for kind, _ in context.events]
    assert not [i for i in range(1, len(kinds)) if kinds[i - 1] == kinds[i] == "read"]
    for (kind, limit), (_next, seconds) in itertools.pairwise(context.events):
        if kind == "read":
            assert seconds >= max(0.05, limit / 1000)


def test_catching_up_is_paced_by_the_rows_read():
    context = FakeContext(rows(3000))
    context.feed.hidden = set(range(1, 3001)) - {1000, 2000, 3000}

    run_plugin(context, done(context))

    assert sum(context.sleeps) >= 2.0
    assert len(context.influx.bodies) == 3


# --- what is shown ----------------------------------------------------------------------------


def test_while_catching_up_the_backlog_follows_what_was_taken(monkeypatch):
    items = [replace(item, ts_ms=OLD_MS + number * 1000) for number, item in enumerate(rows(3500))]
    context = FakeContext(items)
    plugins, at_reads, at_pauses = [], [], []
    original, read = InfluxdbExport.setup, context.feed.read

    async def setup(self, ctx):
        plugins.append(self)
        await original(self, ctx)

    async def watched(limit=5000):
        position = context.feed.position
        at_reads.append((position, plugins[0].describe()["backlog_since"]))
        return await read(limit)

    context.on_sleep = lambda: at_pauses.append(
        (context.feed.position, plugins[0].describe()["backlog_since"])
    )
    context.feed.read = watched
    monkeypatch.setattr(InfluxdbExport, "setup", setup)

    run_plugin(context, done(context))

    def moment(position):
        return datetime.fromtimestamp(items[position].ts_ms / 1000, UTC)

    waiting = [(position, shown) for position, shown in at_reads if position < len(items)]
    assert [position for position, _shown in waiting] == [0, 1000, 2000, 3000]
    assert [datetime.fromisoformat(shown) for _position, shown in waiting] == [
        moment(position) for position, _shown in waiting
    ]
    # never nothing while rows wait: that would read as up to date
    assert all(shown is not None for position, shown in at_pauses if position < len(items))
    assert sum(context.sleeps) < 60  # not by the look once a minute


@pytest.mark.parametrize(
    ("status", "state"),
    [(401, "login_refused"), (403, "login_refused"), (404, "unknown_target"), (503, "unreachable")],
)
def test_the_state_names_the_cause(status, state):
    context = FakeContext(rows(5))
    context.influx.answer = lambda _lines: answer(status)

    plugin = run_plugin(context, sent_times(context, 3))

    shown = plugin.describe()
    assert (shown["state"], context.feed.position) == (state, 0)
    assert shown["backlog_since"].startswith("2026-10-28T")
    if state == "login_refused":
        assert set(context.sleeps) == {300.0}


def test_without_history_it_sends_nothing_and_says_so(caplog):
    context = FakeContext(rows(5), history=False)

    plugin = run_plugin(context, lambda: len(context.sleeps) >= 5)

    assert (context.influx.bodies, context.feed.reads) == ([], [])
    assert plugin.describe()["state"] == "history_off"
    assert len([r for r in caplog.records if r.levelno == logging.WARNING]) == 1


def test_a_gap_is_reported_once(caplog):
    context = FakeContext(rows(5))
    context.feed.gap = HistoryGap(OLD_MS, OLD_MS + 60_000)
    context.influx.answer = lambda _lines: answer(503)

    plugin = run_plugin(context, lambda: context.elapsed > 2000)

    found = [r.getMessage() for r in caplog.records if "gap" in r.getMessage()]
    assert len(found) == 1 and "2026-10-28T12:00:00" in found[0] and "12:01:00" in found[0]
    assert plugin.describe()["gap"][0].startswith("2026-10-28T12:00:00")


def test_a_login_in_the_resource_stops_the_target():
    context = FakeContext(rows(5))
    context.influx.has_credentials = True

    plugin = run_plugin(context, lambda: len(context.sleeps) >= 3)

    assert (context.influx.bodies, context.feed.position) == ([], 0)
    assert plugin.describe()["state"] == "resource_credentials"


def test_one_warning_per_cause(caplog):
    caplog.set_level(logging.INFO)
    context = FakeContext(rows(1001))
    context.influx.answer = in_turn(
        *[answer(503)] * 5, answer(401), answer(401), answer(204), answer(503)
    )

    run_plugin(context, done(context))

    assert [r.levelno for r in caplog.records if r.levelno >= logging.INFO] == [
        logging.WARNING,  # 503
        logging.WARNING,  # 401
        logging.INFO,  # writing again
        logging.WARNING,  # 503 again
        logging.INFO,
    ]


def test_server_text_and_secrets_stay_out_of_log_and_description(caplog):
    caplog.set_level(logging.DEBUG)
    context = FakeContext(rows(3), username="u", password="hunter2")
    leak = b'{"error":"hunter2 sensor.geheim"}'
    context.influx.answer = in_turn(
        answer(400, leak),
        answer(401, leak),
        answer(404, leak),
        answer(400, b'{"error":"partial write: field type conflict: hunter2 sensor.geheim"}'),
        ValueError("hunter2 sensor.geheim"),
    )

    plugin = run_plugin(context, done(context))

    shown = json.dumps(plugin.describe()) + caplog.text
    assert "hunter2" not in shown and "geheim" not in shown


# --- settings and texts -----------------------------------------------------------------------


V2 = {"version": 2, "org": "o", "bucket": "b", "token": "t"}


@pytest.mark.parametrize(
    ("given", "ok"),
    [
        ({"version": 1, "database": "db"}, True),
        ({"version": 1, "database": "db", "username": "u", "password": "p"}, True),
        ({"version": 1}, False),
        ({"version": 1, "database": ""}, False),
        (V2, True),
        ({"version": 2, "org": "o", "bucket": "b"}, False),
        ({**V2, "token": "a b"}, False),
        ({**V2, "database": "db"}, False),
        ({"version": 1, "database": "db", "token": "t"}, False),
        ({"version": 3, "database": "db"}, False),
        ({"database": "db"}, False),
    ],
)
def test_settings(given, ok):
    _result, issues = validate(InfluxdbExport.settings_schema, given)

    assert (not issues) is ok, issues


@pytest.mark.parametrize("language", ["de", "en"])
def test_every_label_has_a_text(language):
    texts = json.loads((PLUGIN / "locales" / f"{language}.json").read_text("utf-8"))
    wanted = {"name", "description"}
    for field in InfluxdbExport.settings_schema.fields.values():
        wanted |= {field.label_key, field.help_key, *field.option_keys.values()}
    wanted.discard("")

    assert wanted <= set(texts)
    assert all(texts[key] for key in wanted)


def test_rows_waiting_past_an_hour_on_that_answer_are_then_skipped():
    # the limit of the rule: the age only delays; a server clock far ahead costs these rows
    context = FakeContext(rows(10, ts=NOW_MS - 600_000))
    context.influx.answer = lambda lines: recorded(1, "retention_all", len(lines))

    plugin = run_plugin(context, done(context))

    assert context.elapsed >= 3000
    assert (plugin.counters()["refused"], plugin.describe()["state"]) == (10, "rejected")


def retention_of_a_server(lines):
    """As a server with a retention of 24 hours answers, judged by the times of the lines."""
    too_old = sum(int(x.rsplit(b" ", 1)[1]) < NOW_MS - 86_400_000 for x in lines)
    return recorded(1, "retention_mixed", too_old) if too_old else accepted()


def test_old_rows_beside_new_ones_do_not_stall_the_target():
    # a small choice of values: every packet holds the backlog beyond the retention together
    # with rows of the last minutes, and new rows keep coming
    items = rows(40) + [row(41, ts=NOW_MS)]
    context = FakeContext(items)
    context.influx.answer = retention_of_a_server

    def grow():
        number = len(context.feed.items) + 1
        context.feed.items.append(row(number, ts=NOW_MS + int(context.elapsed * 1000)))

    context.on_sleep = grow

    plugin = run_plugin(context, lambda: context.feed.position >= 41, steps=200)

    assert context.elapsed < 60
    assert plugin.counters()["refused"] == 40
    assert plugin.counters()["send_errors"] == 0
    assert plugin.describe()["state"] == "ok"


def test_more_dropped_points_than_old_rows_means_a_clock_is_wrong():
    # the server drops five, but only four rows are old enough for any retention
    context = FakeContext(rows(4) + [row(n, ts=NOW_MS - 60_000) for n in range(5, 11)])
    context.influx.answer = lambda _lines: recorded(1, "retention_mixed", 5)

    plugin = run_plugin(context, sent_times(context, 5))

    assert (context.feed.position, plugin.counters()["refused"]) == (0, 0)
    assert plugin.describe()["cause"] == "outside_retention"
