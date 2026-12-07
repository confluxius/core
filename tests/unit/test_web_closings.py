import asyncio
import json

import pytest
from test_closings_serialize import stored
from web_fakes import FakeProvider, request

from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.web.api import create_app


@pytest.fixture
def translator():
    result = Translator()
    result.load_namespace("core", CORE_LOCALES)
    return result


def call(app, path):
    return asyncio.run(request(app, path))


def day_row(day, version, reason="closed"):
    base = stored(version, reason)
    return base.__class__(
        day,
        version,
        base.closed_at,
        reason,
        base.zone,
        base.start_s,
        base.end_s,
        base.roles,
        base.content,
    )


@pytest.fixture
def provider():
    return FakeProvider(
        closing_rows=[
            day_row("2026-11-19", 1),
            day_row("2026-11-20", 1),
            day_row("2026-11-20", 2, "late_data"),
            day_row("2026-11-21", 1),
        ],
        today_day="2026-11-22",
    )


@pytest.fixture
def app(provider, translator):
    return create_app(provider, translator)


def test_the_list_gives_the_newest_versions_with_the_latest_flag(app):
    body = call(app, "/api/v1/balance/closings?from=2026-11-19&to=2026-11-21").json()

    assert [(i["day"], i["version"], i["latest"]) for i in body["items"]] == [
        ("2026-11-19", 1, True),
        ("2026-11-20", 2, True),
        ("2026-11-21", 1, True),
    ]


def test_all_versions_mark_only_the_newest_as_latest(app):
    body = call(app, "/api/v1/balance/closings?from=2026-11-20&to=2026-11-20&versions=all").json()

    assert [(i["version"], i["latest"]) for i in body["items"]] == [(1, False), (2, True)]


def test_defaults_cover_the_last_30_days_up_to_today(app, provider):
    call(app, "/api/v1/balance/closings")

    assert provider.closings_calls[0] == ("2026-10-23", "2026-11-22", False)


def test_the_list_as_csv(app):
    response = call(app, "/api/v1/balance/closings?from=2026-11-19&to=2026-11-21&format=csv")

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/csv")
    assert "attachment" in response.headers["content-disposition"]
    assert response.text.splitlines()[0].startswith("day,version,closed_at,reason")
    assert len(response.text.splitlines()) == 4


def test_one_day_gives_the_newest_or_the_chosen_version(app):
    newest = call(app, "/api/v1/balance/closings/2026-11-20").json()
    first = call(app, "/api/v1/balance/closings/2026-11-20?version=1").json()
    everything = call(app, "/api/v1/balance/closings/2026-11-20?version=all").json()

    assert (newest["version"], newest["latest"]) == (2, True)
    assert (first["version"], first["latest"]) == (1, False)
    assert [i["version"] for i in everything["items"]] == [1, 2]


def test_one_day_as_csv(app):
    response = call(app, "/api/v1/balance/closings/2026-11-20?version=all&format=csv")

    assert response.status_code == 200 and len(response.text.splitlines()) == 3


def test_an_unknown_day_or_version_is_404(app):
    assert call(app, "/api/v1/balance/closings/2026-01-01").status_code == 404
    response = call(app, "/api/v1/balance/closings/2026-11-20?version=7")
    assert response.status_code == 404
    assert json.loads(response.text)["error"]["code"] == "unknown_closing"


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/balance/closings?from=2026-11-22&to=2026-11-21",
        "/api/v1/balance/closings?from=2016-01-01&to=2026-11-21",
        "/api/v1/balance/closings?from=2026-02-30",
        "/api/v1/balance/closings?from=20261101",
        "/api/v1/balance/closings?format=xml",
        "/api/v1/balance/closings?versions=some",
        "/api/v1/balance/closings/2026-13-01",
        "/api/v1/balance/closings/2026-11-20?version=0",
        "/api/v1/balance/closings/2026-11-20?version=x",
    ],
)
def test_invalid_parameters_are_422(app, path):
    assert call(app, path).status_code == 422


def test_without_the_store_everything_is_503(translator):
    app = create_app(FakeProvider(closings_ready=False), translator)

    for path in ("/api/v1/balance/closings", "/api/v1/balance/closings/2026-11-20"):
        response = call(app, path)
        assert response.status_code == 503
        assert json.loads(response.text)["error"]["code"] == "closings_unavailable"


def test_a_closing_is_not_a_statistics_matter(translator):
    """The closings are readable without the statistics: they sit in their own file."""
    provider = FakeProvider(statistics_ready=False, closing_rows=[day_row("2026-11-20", 1)])

    assert (
        call(create_app(provider, translator), "/api/v1/balance/closings/2026-11-20").status_code
        == 200
    )
