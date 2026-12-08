"""The tests with hourly prices stay away from the end of an hour."""

import pytest

from tests.full_hour import keep_away_from_the_full_hour


@pytest.mark.parametrize(
    ("now", "waited"),
    [
        (7 * 3600.0, []),  # the hour has just begun
        (7 * 3600 + 3509.0, []),  # 91 seconds left
        (7 * 3600 + 3510.0, [91.0]),  # 90 seconds left: on into the next hour
        (7 * 3600 + 3599.5, [1.5]),
    ],
)
def test_only_the_end_of_an_hour_is_waited_out(now, waited):
    slept = []
    keep_away_from_the_full_hour(clock=lambda: now, sleep=slept.append)
    assert slept == waited
