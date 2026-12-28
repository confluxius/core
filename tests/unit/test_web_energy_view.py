"""GET /api/v1/balance/view: the answer of the energy page."""

from datetime import date, datetime
from decimal import Decimal

import pytest
from test_balance import BERLIN, H, entity, grid_meters, row
from test_balance_view import CAL, WINDOWS
from test_web_api import call
from web_fakes import FakeProvider

from confluxius.core.balance import assign, balance_view
from confluxius.core.balance_hints import Hint
from confluxius.core.energy import EnergyView
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.web.api import create_app
from confluxius.web.serialize import balance_item_json

PATH = "/api/v1/balance/view"


@pytest.fixture
def translator():
    result = Translator()
    result.load_namespace("core", CORE_LOCALES)
    return result


def energy_view(**changes):
    start = WINDOWS["day"][0]
    records = [entity("wr", "ac", "pv_production"), *grid_meters()]
    rows = {
        "wr:ac": [row("wr:ac", start + i * H, positive=1500) for i in range(2)],
        "meter:import": [row("meter:import", start + i * H, increase=1) for i in range(2)],
        "meter:export": [row("meter:export", start + i * H, increase="0.25") for i in range(2)],
    }
    values = {
        "span": "day",
        "day": "2026-06-21",
        "zone": "Europe/Berlin",
        "start": datetime(2026, 6, 21, tzinfo=BERLIN),
        "until": datetime(2026, 6, 21, 2, tzinfo=BERLIN),
        "first_day": "2026-01-02",
        "view": balance_view(
            assign(records), rows, start, start + 2 * H, "day", calendar=CAL, zone=BERLIN
        ),
        "curve": {"pv_production": [Decimal(1500), None]},
        "hints": [Hint("coarse_meter")],
    }
    return EnergyView(**{**values, **changes})


def test_the_answer_holds_everything_of_a_view(translator):
    view = energy_view()
    provider = FakeProvider(energy_result=view)
    body = call(create_app(provider, translator), f"{PATH}?span=day&date=2026-06-21").json()
    assert provider.energy_calls == [("day", date(2026, 6, 21))]
    assert body["total"] == balance_item_json(view.view.total)
    assert body["items"] == [balance_item_json(item) for item in view.view.items]
    assert {k: body[k] for k in ("span", "date", "start", "until", "first_day", "zone")} == {
        "span": "day",
        "date": "2026-06-21",
        "start": "2026-06-20T22:00:00Z",
        "until": "2026-06-21T00:00:00Z",
        "first_day": "2026-01-02",
        "zone": "Europe/Berlin",
    }
    assert body["today"] == "2026-11-22"
    assert body["curve"] == {"slot_seconds": 900, "values": {"pv_production": ["1500", None]}}
    assert body["hints"] == [{"code": "coarse_meter", "params": {}}]
    assert body["plausible"] is True
    assert body["compared"] == {
        "pv_production": "3.000000000",
        "grid_import": "2.000000000",
        "grid_export": "0.500000000",
        "house_consumption": "4.500000000",
    }
    assert body["sources"][1] == {
        "quantity": "grid_import",
        "device_uid": "meter",
        "entity_id": "sensor.meter_import",
        "kind": "counter",
        "energy_kwh": "2.000000000",
        "whole_kwh": True,
    }


def test_implausible_numbers_are_marked(translator):
    view = energy_view(hints=[Hint("export_exceeds", {"export": "9"})], curve=None)
    body = call(create_app(FakeProvider(energy_result=view), translator), PATH).json()
    assert body["plausible"] is False
    assert body["curve"] is None


def test_without_parameters_it_is_today(translator):
    provider = FakeProvider(energy_result=energy_view())
    assert call(create_app(provider, translator), PATH).status_code == 200
    assert provider.energy_calls == [("day", date(2026, 11, 22))]


@pytest.mark.parametrize(
    ("query", "name"),
    [
        ("span=week", "span"),
        ("date=2026-13-01", "date"),
        ("date=2026-11-23", "date"),
        ("date=0001-01-01", "date"),
        ("span=year&date=9999-01-01", "date"),
    ],
)
def test_wrong_parameters_are_refused(translator, query, name):
    provider = FakeProvider(energy_result=energy_view())
    response = call(create_app(provider, translator), f"{PATH}?{query}")
    assert response.status_code == 422
    assert response.json()["error"]["params"] == {"name": name}
    assert provider.energy_calls == []


def test_without_statistics(translator):
    response = call(create_app(FakeProvider(statistics_ready=False), translator), PATH)
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "statistics_unavailable"
