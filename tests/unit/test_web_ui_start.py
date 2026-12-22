"""The public start point of the web UI (phase 10a)."""

import asyncio
from dataclasses import dataclass

import pytest
from test_web_access import FakeGate
from web_fakes import FakeProvider, request

from confluxius.config_service import MasterData, Section
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.web.api import create_app

START = "/api/v1/ui/start"


@dataclass
class PendingGate(FakeGate):
    setup_pending: bool = True


@pytest.fixture
def translator():
    result = Translator()
    result.load_namespace("core", CORE_LOCALES)
    return result


class FakeMaster:
    """The master data with the language saved (`version`) or not at all (`default`)."""

    def __init__(self, source):
        self.source = source

    async def read(self):
        return MasterData(1, False, {"language": Section("de", self.source, True)})


def fetch(
    translator, *, gate=None, language="de", client=("127.0.0.1", 50000), headers=None, config=None
):
    app = create_app(
        FakeProvider(),
        translator,
        auth=gate or FakeGate(),
        language=lambda: language,
        config=config,
    )
    return asyncio.run(request(app, START, client=client, headers=headers))


def test_start_is_public_with_login_required(translator):
    reply = fetch(translator)  # no token, a user exists
    assert reply.status_code == 200
    assert reply.headers["cache-control"] == "no-store"


def test_start_has_exactly_these_keys(translator):
    body = fetch(translator, gate=PendingGate()).json()
    assert body == {
        "language": "de",
        "language_explicit": False,
        "setup_pending": True,
        "setup_local": True,
        "version": "0.0.0",
        "restart_available": False,
        "install_kind": "other",
    }


def test_start_language_follows_settings(translator):
    assert fetch(translator, language="en").json()["language"] == "en"


def test_setup_pending_is_false_once_a_user_exists(translator):
    assert fetch(translator, gate=FakeGate()).json()["setup_pending"] is False


def test_setup_local_false_for_remote_client(translator):
    reply = fetch(translator, client=("192.168.1.20", 50000))
    assert reply.json()["setup_local"] is False


def test_forward_headers_do_not_make_a_remote_client_local(translator):
    reply = fetch(translator, headers={"X-Forwarded-For": "192.168.1.20"})
    assert reply.json()["setup_local"] is False


@pytest.mark.parametrize(("source", "explicit"), [("version", True), ("default", False)])
def test_start_tells_whether_the_platform_language_was_set(translator, source, explicit):
    body = fetch(translator, config=FakeMaster(source)).json()
    assert body["language_explicit"] is explicit
    assert body["language"] == "de"  # the language itself stays as it was


def test_start_without_master_data_says_the_language_was_not_set(translator):
    assert fetch(translator).json()["language_explicit"] is False
