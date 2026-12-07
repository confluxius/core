import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from confluxius.core.balance import Assignment, BalancePeriod, Kpi, Quantity, Source
from confluxius.core.closings import (
    canonical,
    closable_days,
    day_bounds,
    day_has_data,
    revision_reason,
    roles_of,
)
from confluxius.core.statistics import StatRow
from confluxius.web.serialize import balance_item_json, balance_json

BERLIN = ZoneInfo("Europe/Berlin")
WAIT = timedelta(hours=2)


def local(year, month, day, hour, minute=0):
    return datetime(year, month, day, hour, minute, tzinfo=BERLIN).astimezone(UTC)


def test_a_day_closes_after_midnight_plus_the_wait():
    before = closable_days(local(2026, 11, 22, 1, 59), BERLIN, WAIT, 3)
    after = closable_days(local(2026, 11, 22, 2, 0), BERLIN, WAIT, 3)

    assert before[-1] == date(2026, 11, 20)
    assert after[-1] == date(2026, 11, 21)


def test_the_lookback_limits_the_days():
    days = closable_days(local(2026, 11, 22, 12), BERLIN, WAIT, 3)

    assert days == [date(2026, 11, 19), date(2026, 11, 20), date(2026, 11, 21)]


def test_day_bounds_of_the_changeover_days():
    def hours(day):
        start, end = day_bounds(day, BERLIN)
        return (end - start) / 3600

    assert hours(date(2025, 3, 30)) == 23
    assert hours(date(2025, 10, 26)) == 25
    assert hours(date(2025, 6, 1)) == 24


def assignment(**roles):
    def source(uid, entity_id):
        return Source(uid, entity_id, "dev", "q", "r", "counter", "kWh", 0, "increase", Decimal(1))

    sources = {q: [source(uid, eid) for uid, eid in found] for q, found in roles.items()}
    return Assignment(sources=sources, missing=[], findings=[], power={})


def test_roles_of_lists_entity_ids_per_quantity_sorted():
    found = assignment(
        pv_production=[("u2", "sensor.b"), ("u1", "sensor.a")], grid_import=[("u3", "sensor.c")]
    )

    assert roles_of(found) == {
        "pv_production": ["sensor.a", "sensor.b"],
        "grid_import": ["sensor.c"],
    }


def stored(content, roles):
    return json.dumps(roles), json.dumps(content)


def test_revision_reason_cases():
    roles = {"pv_production": ["a"]}
    content = {"hours": 24, "complete": True}
    latest = stored(content, roles)

    assert revision_reason(None, content, roles) == "closed"
    assert revision_reason(latest, dict(reversed(list(content.items()))), roles) is None
    assert revision_reason(latest, {"hours": 24, "complete": False}, roles) == "late_data"
    assert revision_reason(latest, content, {"pv_production": ["b"]}) == "roles_changed"
    assert revision_reason(latest, {"hours": 1}, {"pv_production": ["b"]}) == "roles_changed"
    assert canonical({"b": 1, "a": 2}) == canonical({"a": 2, "b": 1})


def row(uid, start, offset):
    return StatRow(uid, start, offset, 3_600_000, None, None, None, Decimal(1), None, None)


def test_day_has_data_uses_the_stored_offset_of_the_row():
    late_evening = int(datetime(2026, 6, 1, 23, 0, tzinfo=UTC).timestamp())  # 01:00 local, next day
    rows = {"u": [row("u", late_evening, 7200)]}

    assert day_has_data(rows, date(2026, 6, 2)) is True
    assert day_has_data(rows, date(2026, 6, 1)) is False
    assert day_has_data({"u": []}, date(2026, 6, 2)) is False


def test_balance_item_json_is_what_balance_json_lists():
    item = BalancePeriod(
        start="2026-11-20",
        hours=24,
        values={"pv_production": Quantity(Decimal("1.5"), "complete")},
        kpis={"autarky": Kpi(Decimal("0.5"))},
        complete=True,
    )
    start = datetime(2026, 11, 20, tzinfo=UTC)

    listed = balance_json("day", start, start + timedelta(days=1), [item])["items"]

    assert listed == [balance_item_json(item)]
    assert balance_item_json(item)["values"]["pv_production"]["energy_kwh"] == "1.5"
