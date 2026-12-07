"""The language of the page decides the texts of the catalogs, the platform language is the fallback."""

import asyncio

import pytest
from test_web_access import OPERATOR, FakeGate
from test_web_setup import PLUGINS, FakeSetup
from web_fakes import FakeProvider, request

from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.web.api import create_app

START = "/api/v1/ui/start"


def call(path, setup=None, header=None, platform="de"):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    app = create_app(
        FakeProvider(), translator, auth=FakeGate(), setup=setup, language=lambda: platform
    )
    headers = {"Authorization": f"Bearer {OPERATOR}"}
    if header is not None:
        headers["X-UI-Language"] = header
    return asyncio.run(request(app, path, headers=headers))


def test_the_catalog_is_asked_for_in_the_language_of_the_page():
    setup = FakeSetup()
    assert call(PLUGINS, setup, header="en").status_code == 200
    assert setup.languages == ["en"]


@pytest.mark.parametrize("value", ["fr", "", "de-DE", "e n", "x" * 200])
def test_a_language_the_platform_does_not_know_falls_back_to_the_platform(value):
    setup = FakeSetup()
    call(PLUGINS, setup, header=value)
    assert setup.languages == ["de"]


def test_without_the_header_the_platform_language_counts():
    setup = FakeSetup()
    call(PLUGINS, setup)
    assert setup.languages == ["de"]


def test_the_start_point_keeps_telling_the_platform_language():
    assert call(START, header="en").json()["language"] == "de"


def test_the_choice_of_one_request_does_not_leak_into_the_next():
    setup = FakeSetup()
    call(PLUGINS, setup, header="en")
    call(PLUGINS, setup)
    assert setup.languages == ["en", "de"]
