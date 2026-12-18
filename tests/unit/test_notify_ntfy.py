"""One request to an ntfy server: what it carries, and what becomes of the answer."""

import asyncio
import contextlib
import json
import logging
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from confluxius.config.notifications import NtfyTarget
from confluxius.core.tool_errors import ToolError
from confluxius.notify_ntfy import NtfySender, SendError
from confluxius.notify_text import Message

MESSAGE = Message("⚠ Dach antwortet nicht", "Seit 11:42 Uhr", 4)


@contextlib.contextmanager
def ntfy(status=200, headers=(), body=b"geheime Antwort"):
    """A server that notes the requests and answers all of them alike."""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            content = self.rfile.read(int(self.headers["Content-Length"]))
            seen.append((self.path, dict(self.headers), content))
            self.send_response(status)
            for name, value in headers:
                self.send_header(name, value)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        do_GET = do_POST

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield server.server_port, seen
    finally:
        server.shutdown()
        server.server_close()


async def local(host, port):
    return "127.0.0.1"


def send(target, check=local, **kwargs):
    sender = NtfySender("1.2.3", check=check, **kwargs)
    asyncio.run(sender.send(target, MESSAGE))


def refused(target, check=local, **kwargs):
    with pytest.raises(SendError) as caught:
        send(target, check, **kwargs)
    return caught.value


def test_a_message_is_posted_as_json_to_the_root():
    with ntfy() as (port, seen):
        send(NtfyTarget(f"http://ntfy.lan:{port}", "thema"))
    ((path, headers, content),) = seen
    assert path == "/"
    assert json.loads(content) == {
        "topic": "thema",
        "title": "⚠ Dach antwortet nicht",
        "message": "Seit 11:42 Uhr",
        "priority": 4,
    }
    assert headers["Host"] == f"ntfy.lan:{port}"  # the checked address is used, the name told
    assert headers["User-Agent"] == "confluxius/1.2.3"
    assert "Authorization" not in headers


def test_a_token_goes_in_the_header():
    with ntfy() as (port, seen):
        send(NtfyTarget(f"http://ntfy.lan:{port}/", "thema", "tk_1"))
    assert seen[0][1]["Authorization"] == "Bearer tk_1"


@pytest.mark.parametrize(
    ("status", "code", "temporary"),
    [
        (429, "notifications_busy", True),
        (500, "notifications_busy", True),
        (503, "notifications_busy", True),
        (401, "notifications_refused", False),
        (403, "notifications_refused", False),
        (400, "notifications_rejected", False),
        (404, "notifications_rejected", False),
        (413, "notifications_rejected", False),
    ],
)
def test_an_error_status(status, code, temporary):
    with ntfy(status) as (port, _):
        error = refused(NtfyTarget(f"http://ntfy.lan:{port}", "thema"))
    assert (error.code, error.temporary) == (code, temporary)


def test_a_redirect_is_not_followed():
    with (
        ntfy() as (other, reached),
        ntfy(302, [("Location", f"http://127.0.0.1:{other}/")]) as (
            port,
            seen,
        ),
    ):
        error = refused(NtfyTarget(f"http://ntfy.lan:{port}", "thema"))
    assert (error.code, error.temporary) == ("notifications_rejected", False)
    assert len(seen) == 1
    assert reached == []


def test_nobody_listens():
    with ntfy() as (port, _):
        pass
    error = refused(NtfyTarget(f"http://ntfy.lan:{port}", "thema"))
    assert (error.code, error.temporary) == ("notifications_unreachable", True)


@pytest.mark.parametrize("failure", [TimeoutError(), OSError("tk_geheim"), ValueError("x")])
def test_a_failure_of_the_connection_is_temporary(failure):
    async def post(url, headers, body):
        raise failure

    error = refused(NtfyTarget("https://ntfy.sh", "thema"), post=post)
    assert (error.code, error.temporary) == ("notifications_unreachable", True)
    assert error.__cause__ is None


@pytest.mark.parametrize(
    ("code", "expected", "temporary"),
    [
        ("address_not_allowed", "notifications_address_not_allowed", False),
        ("unsupported_host", "notifications_address_not_allowed", False),
        ("unreachable", "notifications_unreachable", True),
    ],
)
def test_plain_http_only_in_the_home_network(code, expected, temporary):
    async def check(host, port):
        raise ToolError(code)

    error = refused(NtfyTarget("http://ntfy.sh", "thema"), check)
    assert (error.code, error.temporary) == (expected, temporary)


def test_the_real_check_refuses_the_internet():
    with pytest.raises(SendError) as caught:
        asyncio.run(NtfySender("1").send(NtfyTarget("http://8.8.8.8", "t"), MESSAGE))
    assert caught.value.code == "notifications_address_not_allowed"


def test_https_is_not_checked_and_keeps_its_name():
    urls = []

    async def check(host, port):
        raise AssertionError("not asked")

    async def post(url, headers, body):
        urls.append(url)
        return 200

    send(NtfyTarget("https://ntfy.sh", "thema"), check, post=post)
    assert urls == ["https://ntfy.sh/"]


def test_nothing_secret_in_log_or_error(caplog):
    caplog.set_level(logging.DEBUG)
    with ntfy(403) as (port, _):
        error = refused(NtfyTarget(f"http://ntfy.lan:{port}", "geheimthema", "tk_geheim"))
    shown = repr(error) + str(error) + caplog.text
    assert "geheim" not in shown
    assert "ntfy.lan" not in shown


def test_a_name_that_cannot_be_looked_up_is_no_crash():
    async def check(host, port):
        raise UnicodeError("label empty or too long")

    error = refused(NtfyTarget("http://a..b", "thema"), check=check)
    assert (error.code, error.temporary) == ("notifications_unreachable", True)
