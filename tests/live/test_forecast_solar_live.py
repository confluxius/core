"""Forecast.Solar live: one real request to the public API, only with CONFLUXIUS_LIVE=1.

Skipped by default so that the CI never depends on the service and never uses its limit
(12 requests per hour and IP)."""

import json
import os
import urllib.request
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from confluxius.integrations.forecast_solar.estimate import parse_estimate

pytestmark = pytest.mark.skipif(
    os.environ.get("CONFLUXIUS_LIVE") != "1",
    reason="fragt api.forecast.solar ab; CONFLUXIUS_LIVE=1 setzen",
)

URL = "https://api.forecast.solar/estimate/52/12/37/0/5.67"


def test_the_public_api_still_answers_as_we_parse_it():
    with urllib.request.urlopen(URL, timeout=30) as answer:
        document = json.loads(answer.read())

    estimate = parse_estimate(document)

    berlin = ZoneInfo("Europe/Berlin")
    today = datetime.now(UTC).astimezone(berlin).date()
    assert estimate.zone == berlin
    assert set(estimate.days) == {today, today + timedelta(days=1)}
    assert {start.astimezone(berlin).date() for start in estimate.hours} == set(estimate.days)
