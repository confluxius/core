import csv
import io
import json
from datetime import UTC, datetime
from decimal import Decimal

from confluxius.core.balance import QUANTITIES, BalancePeriod, Kpi, Quantity
from confluxius.storage.closings import StoredClosing
from confluxius.web.serialize import balance_item_json, closing_json, closings_csv


def period(pv="24.5", complete=True):
    values = {q: Quantity(Decimal(1), "complete") for q in QUANTITIES}
    values["pv_production"] = Quantity(Decimal(pv), "complete" if complete else "partial")
    values["grid_export"] = Quantity(None, "not_computable")
    kpis = {
        "self_consumption": Kpi(Decimal("3.5")),
        "self_consumption_rate": Kpi(None, "no_production"),
        "autarky": Kpi(Decimal("0.5"), "partial"),
    }
    return BalancePeriod("2026-11-20", 24, values, kpis, complete)


def stored(version, reason="closed", **changes):
    content = balance_item_json(period(**changes))
    start = int(datetime(2026, 11, 20, tzinfo=UTC).timestamp())
    return StoredClosing(
        "2026-11-20",
        version,
        "2026-11-21T02:00:00Z",
        reason,
        "Europe/Berlin",
        start,
        start + 86400,
        json.dumps({"pv_production": ["sensor.pv"]}),
        json.dumps(content),
    )


def test_closing_json_carries_latest_roles_and_the_balance():
    body = closing_json(stored(2, "late_data"), latest=True)

    assert (body["day"], body["version"], body["latest"], body["reason"]) == (
        "2026-11-20",
        2,
        True,
        "late_data",
    )
    assert body["closed_at"] == "2026-11-21T02:00:00Z" and body["zone"] == "Europe/Berlin"
    assert (body["start"], body["end"]) == ("2026-11-20T00:00:00Z", "2026-11-21T00:00:00Z")
    assert body["roles"] == {"pv_production": ["sensor.pv"]}
    assert (body["hours"], body["complete"]) == (24, True)
    assert body["values"]["pv_production"]["energy_kwh"] == "24.5"
    assert body["kpis"]["autarky"] == {"value": "0.5", "reason": "partial"}


def parsed(text):
    return list(csv.reader(io.StringIO(text)))


def test_csv_header_and_rows_for_two_versions():
    rows = parsed(closings_csv([stored(1), stored(2, "late_data", pv="25")]))

    header = rows[0]
    assert header[:6] == ["day", "version", "closed_at", "reason", "complete", "hours"]
    assert header[6:8] == ["pv_production_kwh", "pv_production_status"]
    assert header[-6:] == [
        "self_consumption",
        "self_consumption_reason",
        "self_consumption_rate",
        "self_consumption_rate_reason",
        "autarky",
        "autarky_reason",
    ]
    assert len(rows) == 3 and all(len(r) == len(header) for r in rows)
    first, second = (dict(zip(header, r, strict=True)) for r in rows[1:])
    assert (first["version"], first["reason"], first["complete"], first["hours"]) == (
        "1",
        "closed",
        "true",
        "24",
    )
    assert (first["pv_production_kwh"], second["pv_production_kwh"]) == ("24.5", "25")
    assert first["pv_production_status"] == "complete"
    assert first["autarky"] == "0.5" and first["autarky_reason"] == "partial"


def test_csv_has_empty_cells_for_missing_values():
    (_head, row) = parsed(closings_csv([stored(1)]))
    cells = dict(zip(_head, row, strict=True))

    assert cells["grid_export_kwh"] == "" and cells["grid_export_status"] == "not_computable"
    assert cells["self_consumption_rate"] == ""
    assert cells["self_consumption_rate_reason"] == "no_production"


def test_an_empty_list_is_just_the_header():
    (header,) = parsed(closings_csv([]))

    assert header[0] == "day"
