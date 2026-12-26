"""The routes of the capture for a missing device, and that the three jobs on the ports
exclude each other."""

import asyncio
import json

import httpx
import pytest
from test_app import RecordingPlatform
from test_web_access import OPERATOR, VIEWER, FakeGate
from web_fakes import FakeProvider, request

from confluxius.app import App
from confluxius.core.tool_errors import ToolError
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.web.api import create_app

CAPTURE = "/api/v1/setup/submission/capture"
PREVIEW = "/api/v1/setup/submission/preview"
CHECK = "/api/v1/setup/submission/check"
DRAFT = "/api/v1/setup/submission/AbC_-123"
CALLS = [("POST", CAPTURE), ("POST", CHECK), ("POST", PREVIEW), ("DELETE", DRAFT)]
CODES = {
    "setup_busy": 409,
    "port_busy": 409,
    "too_many_snapshots": 409,
    "connection_differs": 409,
    "unknown_draft": 404,
    "file_too_large": 413,
    "resource_unavailable": 503,
    "timeout": 504,
    "invalid_range": 422,
    "sole_master_required": 422,
    "unknown_port": 422,
    "port_denied": 422,
    "unsupported_host": 422,
    "address_not_allowed": 422,
    "own_port": 422,
    "unreachable": 422,
    "no_answer": 422,
    "all_rejected": 422,
    "no_sunspec": 422,
    "login_refused": 422,
    "too_many_registers": 422,
    "too_many_addresses": 422,
    "document_not_public": 422,
    "invalid_facts": 422,
    "invalid_request": 422,
    "invalid_parameter": 422,
}


class FakeSubmission:
    def __init__(self, error=None):
        self.error, self.calls = error, []

    async def capture(self, body):
        return self._called("capture", body, {"draft": "d", "snapshots": 1})

    async def check(self, body):
        return self._called("check", body, {"ok": True})

    def preview(self, body):
        return self._called("preview", body, {"text": "{}"})

    def discard(self, draft_id):
        self._called("discard", draft_id, None)

    def _called(self, name, given, answer):
        self.calls.append((name, given))
        if self.error:
            raise self.error
        return answer


def _translator(language="de"):
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    return translator


def call(service, method, path, token=OPERATOR, body=None):
    app = create_app(
        FakeProvider(), _translator(), auth=FakeGate(), submission=service, language=lambda: "de"
    )
    headers = {} if token is None else {"Authorization": f"Bearer {token}"}
    return asyncio.run(request(app, path, method=method, headers=headers, json=body))


def test_the_calls_reach_the_service():
    service = FakeSubmission()
    assert call(service, "POST", CAPTURE, body={"a": 1}).json() == {"draft": "d", "snapshots": 1}
    assert call(service, "POST", PREVIEW, body={"b": 2}).json() == {"text": "{}"}
    assert call(service, "POST", CHECK, body={"c": 3}).json() == {"ok": True}
    reply = call(service, "DELETE", DRAFT)
    assert reply.status_code == 204 and not reply.content
    assert service.calls == [
        ("capture", {"a": 1}),
        ("preview", {"b": 2}),
        ("check", {"c": 3}),
        ("discard", "AbC_-123"),
    ]


@pytest.mark.parametrize("method,path", CALLS)
def test_only_the_operator(method, path):
    service = FakeSubmission()
    assert call(service, method, path, token=None).status_code == 401
    assert call(service, method, path, token=VIEWER).status_code == 403
    assert service.calls == []


@pytest.mark.parametrize("method,path", CALLS)
def test_without_a_service(method, path):
    reply = call(None, method, path, body={})
    assert reply.status_code == 503 and reply.json()["error"]["code"] == "setup_unavailable"


@pytest.mark.parametrize("code,status", sorted(CODES.items()))
def test_every_refusal_has_a_status_and_a_text(code, status):
    reply = call(FakeSubmission(ToolError(code)), "POST", CAPTURE, body={})
    assert reply.status_code == status and reply.json()["error"]["code"] == code
    for language in ("de", "en"):
        text = _translator().translate(f"core.api.error.{code}", language, name="x")
        assert text != f"core.api.error.{code}" and "{" not in text
    assert "{" not in reply.json()["error"]["message"]


@pytest.mark.parametrize("draft", ["a.b", "x" * 65, "%7Bdraft%7D"])
def test_an_ill_formed_draft_id_never_reaches_the_service(draft):
    service = FakeSubmission()
    reply = call(service, "DELETE", f"/api/v1/setup/submission/{draft}")
    assert reply.status_code == 404 and service.calls == []


@pytest.mark.parametrize("content", [b"{", b"[" * 100000, b'{"a": "' + b"x" * 70000 + b'"}'])
def test_a_broken_or_large_body_is_refused(content):
    service = FakeSubmission()
    app = create_app(FakeProvider(), _translator(), auth=FakeGate(), submission=service)

    async def post():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8470") as c:
            headers = {"Authorization": f"Bearer {OPERATOR}", "Content-Type": "application/json"}
            return await c.post(CAPTURE, content=content, headers=headers)

    reply = asyncio.run(post())
    assert reply.status_code == 422 and service.calls == []
    assert json.loads(reply.content)["error"]["code"] == "invalid_parameter"


def test_capture_listening_and_connection_test_exclude_each_other(tmp_path):
    other = {"draft": None, "connection": "other", "label": "", "readings": [], "params": {}}

    async def refused(work):
        with pytest.raises(ToolError) as error:
            await work
        return error.value.code

    async def run():
        tools, setup, submission = App(RecordingPlatform(tmp_path), start_web=False)._job_services(
            8470
        )
        submission._capturing = True
        assert await refused(tools.listen("COM1", None)) == "listen_busy"
        assert await refused(setup.test({})) == "setup_busy"
        submission._capturing = False
        tools._running = True
        assert await refused(submission.capture(other)) == "setup_busy"
        tools._running = False
        setup._testing = True
        assert await refused(submission.capture(other)) == "setup_busy"
        assert await refused(tools.listen("COM1", None)) == "listen_busy"

    asyncio.run(run())
