"""The series routes of the status API (phase 9a), against a fake series service."""

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from test_web_access import OPERATOR, VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.core.series import SeriesInfo, SeriesUnavailable
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.plugin_api.series import Series, SeriesPoint
from confluxius.web.api import create_app

BASE = "/api/v1/series"
T0 = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)
STEP = timedelta(minutes=15)


def make_series(version, values, *, created=T0, unit="ct/kWh", key="awattar/price"):
    return Series(
        key=key,
        version=version,
        created_at=created,
        resolution=STEP,
        points=tuple(SeriesPoint(T0 + i * STEP, Decimal(v)) for i, v in enumerate(values)),
        unit=unit,
    )


def info_of(series, versions=0):
    return SeriesInfo(
        key=series.key,
        version=series.version,
        created_at=series.created_at,
        resolution_seconds=int(series.resolution.total_seconds()),
        unit=series.unit,
        point_count=len(series.points),
        first=series.points[0].start if series.points else None,
        last=series.points[-1].start if series.points else None,
        versions=versions,
    )


@dataclass
class FakeSeries:
    stored: dict = field(default_factory=dict)  # key -> list of Series, oldest first
    broken: bool = False
    asked: list = field(default_factory=list)

    def _check(self):
        if self.broken:
            raise SeriesUnavailable

    async def keys(self):
        self._check()
        return [info_of(v[-1], len(v)) for _, v in sorted(self.stored.items())]

    async def versions(self, key, limit):
        self._check()
        self.asked.append(("versions", key, limit))
        return [info_of(s) for s in reversed(self.stored.get(key, []))][:limit]

    async def info(self, key, version=None):
        self._check()

    async def read(self, key, *, version=None, as_of=None, start=None, end=None):
        self._check()
        self.asked.append(("read", key, version, as_of, start, end))
        found = self.stored.get(key, [])
        if as_of is not None:
            found = [s for s in found if s.created_at <= as_of]
            chosen = found[-1] if found else None
        elif version is not None:
            chosen = next((s for s in found if s.version == version), None)
        else:
            chosen = found[-1] if found else None
        if chosen is None:
            return None
        points = tuple(
            p
            for p in chosen.points
            if (start is None or p.start >= start) and (end is None or p.start < end)
        )
        return Series(
            key=chosen.key,
            version=chosen.version,
            created_at=chosen.created_at,
            resolution=chosen.resolution,
            points=points,
            unit=chosen.unit,
        )


def standard():
    api = FakeSeries()
    api.stored["awattar/price"] = [
        make_series(1, ["10", "11", "12", "13"], created=T0),
        make_series(2, ["10", "12.50", "12", "13"], created=T0 + timedelta(hours=1)),
    ]
    api.stored["sgi_1/forecast"] = [make_series(1, ["0"], unit="W", key="sgi_1/forecast")]
    return api


@pytest.fixture
def translator():
    result = Translator()
    result.load_namespace("core", CORE_LOCALES)
    return result


def app_of(translator, api, gate=None):
    return create_app(
        FakeProvider(), translator, auth=gate if gate is not None else FakeGate(), series=api
    )


def get(app, path, token=VIEWER):
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return asyncio.run(request(app, path, method="GET", headers=headers))


def test_list_shows_the_newest_version_per_key_with_counts(translator):
    reply = get(app_of(translator, standard()), BASE)

    assert reply.status_code == 200
    first, second = reply.json()["items"]
    assert first == {
        "key": "awattar/price",
        "version": 2,
        "created_at": "2026-11-23T13:00:00Z",
        "resolution_seconds": 900,
        "unit": "ct/kWh",
        "point_count": 4,
        "first": "2026-11-23T12:00:00Z",
        "last": "2026-11-23T12:45:00Z",
        "versions": 2,
    }
    assert second["key"] == "sgi_1/forecast" and second["versions"] == 1


def test_latest_version_points_and_decimal_text(translator):
    reply = get(app_of(translator, standard()), f"{BASE}/awattar/price")

    body = reply.json()
    assert reply.status_code == 200
    assert (body["key"], body["version"], body["unit"], body["resolution_seconds"]) == (
        "awattar/price",
        2,
        "ct/kWh",
        900,
    )
    assert body["created_at"] == "2026-11-23T13:00:00Z"
    assert body["points"][1] == {"start": "2026-11-23T12:15:00Z", "value": "12.50"}


def test_a_series_without_a_unit_has_an_empty_one(translator):
    api = FakeSeries()
    api.stored["a/x"] = [make_series(1, ["1"], unit="", key="a/x")]
    assert get(app_of(translator, api), f"{BASE}/a/x").json()["unit"] == ""


def test_version_and_as_of_select_older_stands(translator):
    app = app_of(translator, standard())

    by_version = get(app, f"{BASE}/awattar/price?version=1").json()
    by_time = get(app, f"{BASE}/awattar/price?as_of=2026-11-23T12:30:00Z").json()
    later = get(app, f"{BASE}/awattar/price?as_of=2026-11-23T14:00:00Z").json()

    assert by_version["version"] == 1 and by_version["points"][1]["value"] == "11"
    assert by_time["version"] == 1
    assert later["version"] == 2


def test_a_plus_in_the_zone_offset_that_arrived_as_a_space_still_counts(translator):
    app = app_of(translator, standard())

    plus = get(app, f"{BASE}/awattar/price?as_of=2026-11-23T14:30:00+02:00")  # '+' is a space here

    assert plus.status_code == 200 and plus.json()["version"] == 1  # 12:30 UTC


def test_version_together_with_as_of_is_422_invalid_parameter(translator):
    reply = get(
        app_of(translator, standard()), f"{BASE}/awattar/price?version=1&as_of=2026-11-23T12:30:00Z"
    )

    assert reply.status_code == 422
    assert reply.json()["error"]["code"] == "invalid_parameter"
    assert reply.json()["error"]["params"]["name"] == "as_of"


def test_from_to_window_is_half_open_and_from_after_to_is_422(translator):
    app = app_of(translator, standard())

    window = get(app, f"{BASE}/awattar/price?from=2026-11-23T12:15:00Z&to=2026-11-23T12:45:00Z")
    backwards = get(app, f"{BASE}/awattar/price?from=2026-11-23T13:00:00Z&to=2026-11-23T12:00:00Z")

    assert [p["start"] for p in window.json()["points"]] == [
        "2026-11-23T12:15:00Z",
        "2026-11-23T12:30:00Z",
    ]
    assert backwards.status_code == 422 and backwards.json()["error"]["params"]["name"] == "from"


@pytest.mark.parametrize(
    "query",
    [
        "as_of=2026-11-23T10:00:00",
        "as_of=gestern",
        "from=nonsense",
        "to=2026-13-45T00:00:00Z",
        "as_of=0001-01-01T00:00:00%2B01:00",
        "from=9999-12-31T23:59:59-01:00",
        "version=abc",
        "version=-1",
        "version=1.5",
    ],
)
def test_naive_or_unparseable_values_are_422(translator, query):
    reply = get(app_of(translator, standard()), f"{BASE}/awattar/price?{query}")

    assert reply.status_code == 422
    assert reply.json()["error"]["code"] == "invalid_parameter"


@pytest.mark.parametrize(
    "path",
    [
        f"{BASE}/nobody/price",
        f"{BASE}/awattar/nothing",
        f"{BASE}/awattar/price?version=9",
        f"{BASE}/awattar/price?version=0",
        f"{BASE}/awattar/price?version=99999999999999999999",
        f"{BASE}/Preis/x",
        f"{BASE}/awattar/{'a' * 65}",
        f"{BASE}/awattar/price?as_of=2000-01-01T00:00:00Z",
        f"{BASE}/nobody/price/versions",
    ],
)
def test_unknown_series_versions_and_bad_keys_are_404(translator, path):
    reply = get(app_of(translator, standard()), path)

    assert reply.status_code == 404
    assert reply.json()["error"]["code"] == "series_not_found"


def test_versions_list_newest_first_and_limit_is_capped(translator):
    api = standard()
    app = app_of(translator, api)

    reply = get(app, f"{BASE}/awattar/price/versions")
    huge = get(app, f"{BASE}/awattar/price/versions?limit=99999999999999999999")
    zero = get(app, f"{BASE}/awattar/price/versions?limit=0")

    assert [v["version"] for v in reply.json()["items"]] == [2, 1]
    assert "versions" not in reply.json()["items"][0]
    assert huge.status_code == 200 and ("versions", "awattar/price", 500) in api.asked
    assert zero.status_code == 422


def test_an_unavailable_service_is_503_and_a_read_error_too(translator):
    app_off = app_of(translator, None)
    api = standard()
    api.broken = True
    app_broken = app_of(translator, api)

    for app in (app_off, app_broken):
        for path in (BASE, f"{BASE}/awattar/price", f"{BASE}/awattar/price/versions"):
            reply = get(app, path)
            assert reply.status_code == 503
            assert reply.json()["error"]["code"] == "series_unavailable"


def test_all_routes_need_a_token_and_viewer_suffices_and_there_is_no_write(translator):
    app = app_of(translator, standard())

    for path in (BASE, f"{BASE}/awattar/price", f"{BASE}/awattar/price/versions"):
        assert get(app, path, token=None).status_code == 401
        assert get(app, path, token="cx_wrong").status_code == 401
        assert get(app, path, token=VIEWER).status_code == 200
        assert get(app, path, token=OPERATOR).status_code == 200
    post = asyncio.run(
        request(
            app,
            f"{BASE}/awattar/price",
            method="POST",
            headers={"Authorization": f"Bearer {OPERATOR}"},
            json={},
        )
    )
    assert post.status_code == 405
