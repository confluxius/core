"""GET /api/v1/system/update: the state of the update check, readable by every login."""

import asyncio

from test_web_access import OPERATOR, VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.web.api import create_app

UPDATE = "/api/v1/system/update"
STATUS = {
    "current": "0.1.0",
    "latest": "0.2.0",
    "newer": True,
    "checked_at": "2026-12-06T10:00:00+00:00",
    "url": "https://github.com/confluxius/core/releases/tag/v0.2.0",
    "enabled": True,
}


class FakeUpdates:
    def status(self):
        return STATUS


UNSET = object()


def call(token, updates=UNSET, gate=None):
    updates = FakeUpdates() if updates is UNSET else updates
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    app = create_app(
        FakeProvider(),
        translator,
        auth=gate if gate is not None else FakeGate(),
        updates=updates,
    )
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return asyncio.run(request(app, UPDATE, headers=headers))


def test_a_viewer_reads_the_status():
    for token in (VIEWER, OPERATOR):
        reply = call(token)
        assert reply.status_code == 200 and reply.json() == STATUS


def test_without_a_login_it_is_refused():
    assert call(None).status_code == 401
    assert call("cx_bogus").status_code == 401


def test_without_a_checker_it_is_unavailable():
    assert call(VIEWER, updates=None).status_code == 503
