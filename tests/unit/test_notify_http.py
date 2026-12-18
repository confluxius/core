"""One HTTP request of a notification: status and answer, and never a redirect."""

import asyncio

from test_notify_ntfy import ntfy

from confluxius.notify_http import BODY_LIMIT, request_json


def ask(port, body=b"{}"):
    url = f"http://127.0.0.1:{port}/pfad"
    return asyncio.run(request_json(url, {"Content-Type": "application/json"}, body))


def test_status_and_answer():
    with ntfy(201, body=b'{"ok": true}') as (port, seen):
        assert ask(port, b'{"a": 1}') == (201, b'{"ok": true}')
    assert [(path, content) for path, _, content in seen] == [("/pfad", b'{"a": 1}')]


def test_the_answer_of_an_error_is_read_too():
    with ntfy(400, body=b'{"ok": false}') as (port, _):
        assert ask(port) == (400, b'{"ok": false}')


def test_a_redirect_is_not_followed():
    with ntfy(302, headers=[("Location", "http://127.0.0.1:1/weg")], body=b"") as (port, seen):
        assert ask(port)[0] == 302
    assert len(seen) == 1


def test_a_long_answer_is_cut():
    with ntfy(200, body=b"x" * (BODY_LIMIT + 10)) as (port, _):
        assert len(ask(port)[1]) == BODY_LIMIT
