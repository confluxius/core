import zoneinfo
from datetime import UTC, datetime, timedelta

import pytest

from confluxius.core.timezones import use_bundled_timezones, zone


@pytest.fixture(autouse=True)
def restore_tzpath():
    yield
    zoneinfo.reset_tzpath()


def test_bundled_timezones_only():
    use_bundled_timezones()
    assert zoneinfo.TZPATH == ()
    local = datetime(2026, 7, 1, 12, tzinfo=UTC).astimezone(zone("Europe/Berlin"))
    assert local.utcoffset() == timedelta(hours=2)
    assert local.hour == 14


@pytest.mark.parametrize("name", ["Mars/Base", "", "../etc", "Europe"])
def test_bad_zone_names(name):
    use_bundled_timezones()
    with pytest.raises(KeyError):
        zone(name)
