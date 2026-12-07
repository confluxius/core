from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from confluxius.plugin_api import Series, SeriesPoint, as_of, latest

T0 = datetime(2026, 11, 17, 12, 0, tzinfo=UTC)


def make(version, created, values, resolution=timedelta(minutes=15)):
    points = tuple(SeriesPoint(T0 + i * resolution, Decimal(v)) for i, v in enumerate(values))
    return Series(
        key="price", version=version, created_at=created, points=points, resolution=resolution
    )


def test_value_at_uses_validity_interval():
    s = make(1, T0, ["0.30", "0.25"])
    assert s.value_at(T0 + timedelta(minutes=14, seconds=59)) == Decimal("0.30")
    assert s.value_at(T0 + timedelta(minutes=15)) == Decimal("0.25")
    assert s.value_at(T0 + timedelta(minutes=30)) is None
    assert s.value_at(T0 - timedelta(seconds=1)) is None
    assert s.end() == T0 + timedelta(minutes=30)


def test_empty_series_has_no_end_and_no_value():
    s = Series(key="p", version=1, created_at=T0)
    assert s.end() is None
    assert s.value_at(T0) is None


def test_value_at_with_gap_between_points():
    s = Series(
        key="p",
        version=1,
        created_at=T0,
        points=(
            SeriesPoint(T0, Decimal(1)),
            SeriesPoint(T0 + timedelta(hours=1), Decimal(2)),
        ),
    )
    assert s.value_at(T0 + timedelta(minutes=30)) is None
    assert s.value_at(T0 + timedelta(hours=1)) == Decimal(2)


def test_rejects_misaligned_naive_unordered_and_non_finite():
    with pytest.raises(ValueError):
        Series(
            key="p",
            version=1,
            created_at=T0,
            points=(SeriesPoint(T0 + timedelta(minutes=7), Decimal(1)),),
        )
    with pytest.raises(ValueError):
        Series(key="p", version=1, created_at=T0.replace(tzinfo=None))
    with pytest.raises(ValueError):
        make(1, T0, ["1", "NaN"])
    with pytest.raises(ValueError):
        make(1, T0, ["1", "Infinity"])
    with pytest.raises(ValueError):
        Series(
            key="p",
            version=1,
            created_at=T0,
            points=(SeriesPoint(T0, Decimal(1)), SeriesPoint(T0, Decimal(2))),
        )
    with pytest.raises(ValueError):
        Series(
            key="p",
            version=1,
            created_at=T0,
            points=(
                SeriesPoint(T0 + timedelta(minutes=15), Decimal(1)),
                SeriesPoint(T0, Decimal(2)),
            ),
        )


def test_rejects_non_utc_offsets_and_naive_point_start():
    plus_one = timezone(timedelta(hours=1))
    with pytest.raises(ValueError):
        Series(key="p", version=1, created_at=T0.astimezone(plus_one))
    with pytest.raises(ValueError):
        Series(
            key="p",
            version=1,
            created_at=T0,
            points=(SeriesPoint(T0.replace(tzinfo=None), Decimal(1)),),
        )
    assert Series(key="p", version=1, created_at=T0.astimezone(UTC)).version == 1


def test_rejects_version_below_one():
    with pytest.raises(ValueError):
        Series(key="p", version=0, created_at=T0)


def test_latest_and_as_of_keep_old_versions_readable():
    first = make(1, T0, ["0.30"])
    second = make(2, T0 + timedelta(hours=1), ["0.20"])
    assert latest([first, second]) is second
    assert latest([]) is None
    assert as_of([first, second], T0 + timedelta(minutes=30)) is first
    assert as_of([first, second], T0 + timedelta(hours=1)) is second
    assert as_of([first, second], T0 - timedelta(seconds=1)) is None


def test_resolution_must_divide_a_day():
    with pytest.raises(ValueError):
        make(1, T0, ["1"], resolution=timedelta(minutes=7))
    with pytest.raises(ValueError):
        make(1, T0, ["1"], resolution=timedelta(0))
    with pytest.raises(ValueError):
        make(1, T0, ["1"], resolution=timedelta(milliseconds=1500))


def test_float_point_value_is_value_error():
    with pytest.raises(ValueError, match="Decimal"):
        Series(key="p", version=1, created_at=T0, points=(SeriesPoint(T0, 1.5),))


@pytest.mark.parametrize(
    "call", [lambda s: s.value_at(datetime(2026, 1, 1)), lambda s: as_of([s], datetime(2026, 1, 1))]
)
def test_naive_moments_are_value_errors(call):
    with pytest.raises(ValueError):
        call(Series(key="p", version=1, created_at=T0))


def test_mixed_keys_are_rejected():
    a = Series(key="p", version=1, created_at=T0)
    b = Series(key="q", version=2, created_at=T0)
    for function in (latest, lambda s: as_of(s, T0)):
        with pytest.raises(ValueError, match="different keys"):
            function([a, b])


def test_series_unit_defaults_to_empty_and_is_keyword_only():
    plain = Series(key="a/x", version=1, created_at=datetime(2026, 11, 23, tzinfo=UTC))
    named = Series(key="a/x", version=1, created_at=datetime(2026, 11, 23, tzinfo=UTC), unit="ct")
    assert plain.unit == "" and named.unit == "ct"
