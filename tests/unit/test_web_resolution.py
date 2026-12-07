from datetime import UTC, datetime, timedelta

import pytest

from confluxius.core.registry import EntityRecord
from confluxius.plugin_api.vocabulary import EntityDescription, EntityType
from confluxius.web.resolution import NoLevel, choose_level, is_numeric

NOW = datetime(2026, 11, 22, 12, tzinfo=UTC)


def pick(hours, *, back=0, max_points=1000, numeric=True, keep=7, stats=True):
    end = NOW - timedelta(hours=back)
    start = end - timedelta(hours=hours)
    return choose_level(
        start=start,
        end=end,
        now=NOW,
        max_points=max_points,
        numeric=numeric,
        raw_keep_days=keep,
        statistics=stats,
    )


def code_of(**kwargs):
    hours = kwargs.pop("hours")
    with pytest.raises(NoLevel) as caught:
        pick(hours, **kwargs)
    return caught.value.code


def test_short_window_inside_retention_is_raw():
    assert pick(24) == "raw"
    assert pick(48) == "raw"  # 48 hours inclusive


def test_longer_than_48_hours_is_statistics():
    assert pick(49) == "hour"


def test_window_partly_before_retention_is_statistics():
    assert pick(2, back=7 * 24 - 1) == "hour"  # from = now - 7 days - 1 hour
    assert pick(2, back=7 * 24 - 2) == "raw"  # from = now - 7 days exactly


def test_the_retention_boundary_has_a_few_minutes_of_grace():
    # a client computes from = its clock - keep_days; the server's now is a little later
    assert pick(2 + 1 / 60, back=7 * 24 - 2) == "raw"  # one minute before the boundary
    assert pick(2 + 10 / 60, back=7 * 24 - 2) == "hour"  # ten minutes before it


def test_finest_period_within_max_points():
    assert pick(1000) == "hour"
    assert pick(1001) == "day"
    assert pick(24 * 999) == "day"  # 999 days may touch 1000 calendar days
    assert pick(24 * 1000) == "month"  # 1000 days may touch 1001 calendar days
    assert pick(24 * 365 * 2, max_points=3) == "year"  # two years touch at most three


def test_a_cut_first_period_counts_so_max_points_holds():
    assert pick(24 * 3, max_points=3) == "month"  # three days may touch four dates
    assert pick(24 * 2, max_points=3) == "raw"
    assert pick(24 * 28 * 2, max_points=3) == "month"  # 56 days touch at most three months
    assert pick(24 * 28 * 3, max_points=3) == "year"  # 84 days may touch four months


def test_too_long_for_max_points_is_invalid_from():
    assert code_of(hours=24 * 365 * 20, max_points=3) == "invalid_from"


def test_non_numeric_is_always_raw():
    assert pick(24 * 365, numeric=False) == "raw"


def test_non_numeric_without_raw_history_is_unavailable():
    assert code_of(hours=1, numeric=False, keep=None) == "history_unavailable"


def test_without_raw_history_a_short_window_uses_statistics():
    assert pick(1, keep=None) == "hour"


def test_without_statistics_a_long_window_is_unavailable():
    assert code_of(hours=49, stats=False) == "statistics_unavailable"


def test_without_statistics_a_short_window_stays_raw():
    assert pick(24, stats=False) == "raw"


def _record(entity_type, unit):
    return EntityRecord(
        uid="demo:d:x",
        device_uid="demo:d",
        entity_id="sensor.d_x",
        description=EntityDescription(
            point="x",
            name="plugin.demo.entity.x",
            entity_type=entity_type,
            measurement_class="power" if unit == "W" else "other",
            unit=unit,
        ),
    )


def test_is_numeric():
    assert is_numeric(_record(EntityType.SENSOR, "W")) is True
    assert is_numeric(_record(EntityType.NUMBER, "W")) is True
    assert is_numeric(_record(EntityType.SENSOR, None)) is False
    assert is_numeric(_record(EntityType.SWITCH, None)) is False
