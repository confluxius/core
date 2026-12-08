"""Series in the plugin context (API 0.14.0)."""

import asyncio
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal

import pytest

from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.registry import Registry
from confluxius.core.series import SeriesUnavailable
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.plugin_api import API_VERSION, PluginError, PluginKind, SeriesPoint, SeriesResult
from confluxius.plugins.context import HostContext
from confluxius.series_service import SeriesService
from confluxius.storage.database import Database
from confluxius.storage.series import SERIES_DB, SERIES_MIGRATIONS
from confluxius.storage.series_settings import SeriesSettings

T0 = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
STEP = timedelta(minutes=15)


def pts(values, start=T0):
    return [SeriesPoint(start + i * STEP, Decimal(v)) for i, v in enumerate(values)]


def make_context(series, *, instance_id="awattar", kind=PluginKind.SERVICE):
    clock = FakeClock(T0)
    bus = EventBus()
    selector = SourceSelector(clock, bus, hold_seconds=60)
    states = StateManager(clock, bus, observer=selector.observe)
    return HostContext(
        plugin_id="svc",
        instance_id=instance_id,
        settings={},
        profiles=(),
        kind=kind,
        clock=clock,
        bus=bus,
        registry=Registry(default_catalog()),
        states=states,
        sources=selector,
        series=series,
    )


def with_service(tmp_path, body, **ctx_kwargs):
    async def main():
        db = Database(
            tmp_path / SERIES_DB, migrations=SERIES_MIGRATIONS, thread_name="plugin-series"
        )
        await db.open(T0)
        try:
            service = SeriesService(db, clock=FakeClock(T0), settings=SeriesSettings(True, 90))
            return await body(make_context(service, **ctx_kwargs), service)
        finally:
            await db.close()

    return asyncio.run(main())


def test_publish_series_builds_the_key_from_the_instance_id(tmp_path):
    async def body(ctx, _service):
        return await ctx.publish_series("pv_forecast", pts(["1", "2"]), unit="W")

    assert with_service(tmp_path, body, instance_id="sgi_1") == SeriesResult(
        key="sgi_1/pv_forecast", version=1, created=True
    )


def test_two_instances_with_the_same_name_do_not_collide(tmp_path):
    async def body(ctx, service):
        other = make_context(service, instance_id="sgi_2")
        return (
            await ctx.publish_series("x", pts(["1"])),
            await other.publish_series("x", pts(["2"])),
        )

    first, second = with_service(tmp_path, body, instance_id="sgi_1")
    assert (first.key, first.version) == ("sgi_1/x", 1)
    assert (second.key, second.version) == ("sgi_2/x", 1)


def test_republishing_equal_points_reports_created_false(tmp_path):
    async def body(ctx, _service):
        await ctx.publish_series("price", pts(["1", "2"]), unit="ct/kWh")
        return await ctx.publish_series("price", pts(["1", "2"]), unit="ct/kWh")

    result = with_service(tmp_path, body)
    assert (result.version, result.created) == (1, False)


@pytest.mark.parametrize(
    ("kwargs", "field"),
    [
        ({"name": "price", "points": []}, "points"),
        ({"name": "price", "points": "many"}, "points"),
        ({"name": "price", "points": "skew"}, "points"),
        ({"name": "price", "points": "descending"}, "points"),
        ({"name": "price", "points": "nan"}, "points"),
        ({"name": "price", "points": "naive"}, "points"),
        ({"name": "Price"}, "name"),
        ({"name": "a" * 65}, "name"),
        ({"name": "1price"}, "name"),
        ({"name": "price", "unit": "x" * 17}, "unit"),
        ({"name": "price", "unit": "a\x00"}, "unit"),
        ({"name": "price", "resolution": timedelta(seconds=7)}, "resolution"),
        ({"name": "price", "resolution": timedelta(0)}, "resolution"),
    ],
)
def test_invalid_inputs_have_stable_codes(tmp_path, kwargs, field):
    kwargs = dict(kwargs)
    shape = kwargs.pop("points", "ok")
    if shape == "ok":
        points = pts(["1", "2"])
    elif shape == "many":
        points = [SeriesPoint(T0 + i * STEP, Decimal(1)) for i in range(10_001)]
    elif shape == "skew":
        points = [SeriesPoint(T0 + timedelta(minutes=1), Decimal(1))]
    elif shape == "descending":
        points = [SeriesPoint(T0 + STEP, Decimal(1)), SeriesPoint(T0, Decimal(1))]
    elif shape == "nan":
        points = [SeriesPoint(T0, Decimal("NaN"))]
    elif shape == "naive":
        points = [SeriesPoint(datetime(2026, 11, 23, 12, 0), Decimal(1))]
    elif shape == "local":
        points = [SeriesPoint(T0.astimezone(timezone(timedelta(hours=1))), Decimal(1))]
    else:
        points = []

    async def body(ctx, _service):
        with pytest.raises(PluginError) as caught:
            await ctx.publish_series(kwargs.pop("name"), points, **kwargs)
        return caught.value

    error = with_service(tmp_path, body)
    assert error.code == "invalid_series" and error.params == {"field": field}


def test_read_series_latest_by_version_by_as_of_and_foreign_keys(tmp_path):
    async def body(ctx, service):
        await ctx.publish_series("price", pts(["1"]), unit="ct")
        foreign = make_context(service, instance_id="other")
        await foreign.publish_series("price", pts(["9"]))
        return (
            await ctx.read_series("awattar/price"),
            await ctx.read_series("awattar/price", version=1),
            await ctx.read_series("awattar/price", as_of=T0 + timedelta(hours=1)),
            await ctx.read_series("other/price"),
            await ctx.read_series("nobody/price"),
            await ctx.read_series("awattar/price", version=2),
        )

    latest, by_version, by_time, foreign, unknown, no_version = with_service(tmp_path, body)
    assert latest.version == by_version.version == by_time.version == 1
    assert latest.unit == "ct" and foreign.points[0].value == Decimal(9)
    assert unknown is None and no_version is None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"version": 1, "as_of": T0},
        {"version": 0},
        {"version": -3},
        {"as_of": datetime(2026, 11, 23, 12, 0)},
        {"version": "1"},
        {"version": 1.5},
        {"as_of": "2026-11-23"},
        {"as_of": 12},
    ],
)
def test_bad_read_parameters_are_invalid_parameter(tmp_path, kwargs):
    async def body(ctx, _service):
        with pytest.raises(PluginError) as caught:
            await ctx.read_series("awattar/price", **kwargs)
        return caught.value.code

    assert with_service(tmp_path, body) == "invalid_parameter"


def test_protocol_plugins_may_not_publish_or_read(tmp_path):
    async def body(ctx, _service):
        codes = []
        with pytest.raises(PluginError) as caught:
            await ctx.publish_series("price", pts(["1"]))
        codes.append(caught.value.code)
        with pytest.raises(PluginError) as caught:
            await ctx.read_series("awattar/price")
        codes.append(caught.value.code)
        return codes

    assert with_service(tmp_path, body, kind=PluginKind.PROTOCOL) == [
        "series_not_allowed",
        "series_not_allowed",
    ]


def test_storage_failure_is_series_unavailable_and_without_a_service_too():
    class Broken:
        async def publish(self, *args, **kwargs):
            raise SeriesUnavailable

        async def read(self, *args, **kwargs):
            raise SeriesUnavailable

    async def main():
        codes = []
        for series in (Broken(), None):
            ctx = make_context(series)
            for call in (
                lambda c=ctx: c.publish_series("price", pts(["1"])),
                lambda c=ctx: c.read_series("a/b"),
            ):
                with pytest.raises(PluginError) as caught:
                    await call()
                codes.append(caught.value.code)
        return codes

    assert asyncio.run(main()) == ["series_unavailable"] * 4


def test_a_stopped_instance_cannot_publish_or_read(tmp_path):
    async def body(ctx, _service):
        ctx.close()
        codes = []
        with pytest.raises(PluginError) as caught:
            await ctx.publish_series("price", pts(["1"]))
        codes.append(caught.value.code)
        with pytest.raises(PluginError) as caught:
            await ctx.read_series("awattar/price")
        codes.append(caught.value.code)
        return codes

    assert with_service(tmp_path, body) == ["closed", "closed"]


def test_the_api_version_is_0_14_0():
    assert API_VERSION == "0.30.0"
