"""The geocoder behind the coordinate search: one request per second at most, answers kept for a
day, the text never logged, whatever the service answers turned into a short list or an error."""

import asyncio
import http.client
import http.server
import logging
import threading
from urllib.parse import parse_qs, urlsplit

import pytest

from confluxius.core.clock import FakeClock
from confluxius.core.tool_errors import ToolError
from confluxius.geocode import (
    CACHE_ENTRIES,
    CACHE_SECONDS,
    CONTACT,
    GEOCODE_URL,
    MAX_BYTES,
    Geocoder,
    _get,
    fetch_json,
)

COLOGNE = [
    {
        "display_name": "Köln, Nordrhein-Westfalen, Deutschland",
        "lat": "50.938361",
        "lon": "6.959974",
    }
]


class Recorder:
    """A fetcher that answers from a script and remembers what it was asked."""

    def __init__(self, answer=None, error=None):
        self.answer = COLOGNE if answer is None else answer
        self.error = error
        self.calls = []

    async def __call__(self, url, headers):
        self.calls.append((url, dict(headers)))
        if self.error is not None:
            raise self.error
        return self.answer


def make(fetch=None):
    clock = FakeClock()
    fetch = fetch or Recorder()
    return Geocoder(clock, "9.9", fetch=fetch), clock, fetch


def run(coroutine):
    return asyncio.run(coroutine)


def code_of(coroutine):
    with pytest.raises(ToolError) as caught:
        run(coroutine)
    return caught.value.code


def test_a_search_returns_name_and_rounded_coordinates():
    geocoder, _, _ = make()
    assert run(geocoder.search("Köln", "de")) == [
        {"name": "Köln, Nordrhein-Westfalen, Deutschland", "latitude": 50.9384, "longitude": 6.96}
    ]


def test_the_request_names_the_service_with_query_language_and_contact():
    geocoder, _, fetch = make()
    run(geocoder.search("Köln", "de"))
    url, headers = fetch.calls[0]
    assert url.startswith(GEOCODE_URL + "?")
    query = parse_qs(urlsplit(url).query)
    assert query == {"q": ["Köln"], "format": ["jsonv2"], "limit": ["5"], "accept-language": ["de"]}
    assert "q=K%C3%B6ln" in url
    assert headers["User-Agent"] == f"confluxius/9.9 ({CONTACT})"
    assert CONTACT == "support@confluxius.com"


def test_special_characters_are_encoded():
    geocoder, _, fetch = make()
    run(geocoder.search("A&B #1 100%", "en"))
    url = fetch.calls[0][0]
    assert "q=A%26B+%231+100%25" in url
    assert parse_qs(urlsplit(url).query)["q"] == ["A&B #1 100%"]


@pytest.mark.parametrize(
    ("text", "language"),
    [("", "de"), ("   \n", "de"), ("x" * 101, "de"), ("Köln", "fr"), ("Köln", ""), (None, "de")],
)
def test_an_empty_or_too_long_text_or_unknown_language_is_refused_without_a_request(text, language):
    geocoder, _, fetch = make()
    assert code_of(geocoder.search(text, language)) == "invalid_parameter"
    assert fetch.calls == []


def test_a_text_of_100_characters_is_still_searched():
    geocoder, _, fetch = make()
    run(geocoder.search("x" * 100, "de"))
    assert len(fetch.calls) == 1


@pytest.mark.parametrize(
    "bad",
    [
        {"display_name": "Ohne Lage"},
        {"display_name": "Text", "lat": "x", "lon": "y"},
        {"display_name": "Zu hoch", "lat": "95", "lon": "6"},
        {"display_name": "Zu weit", "lat": "50", "lon": "181"},
        {"display_name": "Keine Zahl", "lat": "NaN", "lon": "6"},
        {"display_name": "Unendlich", "lat": "inf", "lon": "6"},
        "kein Objekt",
    ],
)
def test_entries_without_a_usable_position_are_dropped(bad):
    geocoder, _, _ = make(Recorder([bad]))
    assert code_of(geocoder.search("Köln", "de")) == "geocode_no_results"
    geocoder, _, _ = make(Recorder([bad, *COLOGNE]))
    assert [item["name"] for item in run(geocoder.search("Köln", "de"))] == [
        COLOGNE[0]["display_name"]
    ]


def test_an_empty_list_is_no_result():
    geocoder, _, _ = make(Recorder([]))
    assert code_of(geocoder.search("Nirgendwo", "de")) == "geocode_no_results"


@pytest.mark.parametrize("answer", [{"error": "x"}, "Text", 5, {}])
def test_an_answer_that_is_no_list_is_unreachable(answer):
    geocoder, _, _ = make(Recorder(answer))
    assert code_of(geocoder.search("Köln", "de")) == "geocode_unreachable"


@pytest.mark.parametrize("error", [OSError("boom"), TimeoutError(), ValueError("bad json")])
def test_a_network_failure_is_unreachable(error):
    geocoder, _, _ = make(Recorder(error=error))
    assert code_of(geocoder.search("Köln", "de")) == "geocode_unreachable"


def test_a_second_request_within_a_second_is_refused_and_not_sent():
    async def scenario():
        geocoder, clock, fetch = make()
        await geocoder.search("Köln", "de")
        await clock.advance(0.5)
        with pytest.raises(ToolError) as caught:
            await geocoder.search("Bonn", "de")
        assert caught.value.code == "geocode_rate_limited"
        assert len(fetch.calls) == 1
        await clock.advance(0.5)
        await geocoder.search("Bonn", "de")
        assert len(fetch.calls) == 2

    run(scenario())


def test_a_failed_request_also_counts_against_the_limit():
    async def scenario():
        geocoder, clock, fetch = make(Recorder(error=OSError("x")))
        with pytest.raises(ToolError):
            await geocoder.search("Köln", "de")
        await clock.advance(0.2)
        with pytest.raises(ToolError) as caught:
            await geocoder.search("Bonn", "de")
        assert caught.value.code == "geocode_rate_limited"
        assert len(fetch.calls) == 1

    run(scenario())


def test_a_cached_answer_is_served_without_a_request_and_does_not_count():
    async def scenario():
        geocoder, clock, fetch = make()
        first = await geocoder.search("Köln", "de")
        await clock.advance(0.1)
        assert await geocoder.search(" köln ", "de") == first  # spelled differently, same place
        assert len(fetch.calls) == 1
        await clock.advance(0.9)  # a second after the request, not after the cache hit
        await geocoder.search("Bonn", "de")
        assert len(fetch.calls) == 1 + 1
        await clock.advance(CACHE_SECONDS + 1)
        await geocoder.search("Köln", "de")
        assert len(fetch.calls) == 3

    run(scenario())


def test_the_language_belongs_to_the_cache_key():
    async def scenario():
        geocoder, clock, fetch = make()
        await geocoder.search("Köln", "de")
        await clock.advance(1.5)
        await geocoder.search("Köln", "en")
        assert len(fetch.calls) == 2

    run(scenario())


def test_the_cache_keeps_at_most_100_entries():
    async def scenario():
        geocoder, clock, fetch = make()
        for number in range(CACHE_ENTRIES + 1):
            await geocoder.search(f"Ort {number}", "de")
            await clock.advance(1.5)
        assert len(fetch.calls) == CACHE_ENTRIES + 1
        await geocoder.search("Ort 0", "de")  # the oldest one was dropped
        assert len(fetch.calls) == CACHE_ENTRIES + 2
        await clock.advance(1.5)
        await geocoder.search(f"Ort {CACHE_ENTRIES}", "de")  # the newest is still there
        assert len(fetch.calls) == CACHE_ENTRIES + 2

    run(scenario())


def test_an_empty_answer_is_not_kept():
    async def scenario():
        fetch = Recorder([])
        geocoder, clock, _ = make(fetch)
        with pytest.raises(ToolError):
            await geocoder.search("Nirgendwo", "de")
        await clock.advance(1.5)
        fetch.answer = COLOGNE
        assert await geocoder.search("Nirgendwo", "de")

    run(scenario())


def test_at_most_five_results():
    many = [{"display_name": f"Ort {n}", "lat": "50", "lon": "6"} for n in range(9)]
    geocoder, _, _ = make(Recorder(many))
    assert len(run(geocoder.search("Ort", "de"))) == 5


def test_the_text_is_not_logged(caplog):
    caplog.set_level(logging.DEBUG)
    secret = "Geheimweg 7 in Musterstadt"
    geocoder, _, _ = make()
    run(geocoder.search(secret, "de"))
    geocoder, _, _ = make(Recorder(error=OSError(secret)))
    with pytest.raises(ToolError):
        run(geocoder.search(secret, "de"))
    assert secret not in caplog.text
    assert "Musterstadt" not in caplog.text


class Server:
    """A local HTTP server with a scripted answer, in a thread."""

    def __init__(self, status=200, body=b"[]", location=None):
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                outer.paths.append(self.path)
                outer.agents.append(self.headers.get("User-Agent"))
                self.send_response(status)
                if location:
                    self.send_header("Location", location)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self.paths, self.agents = [], []
        self.httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_port}/search"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()


def test_fetch_json_reads_a_json_answer():
    server = Server(body=b'[{"lat": "1", "lon": "2"}]')
    try:
        answer = run(fetch_json(server.url + "?q=x", {"User-Agent": "test/1"}))
    finally:
        server.close()
    assert answer == [{"lat": "1", "lon": "2"}]
    assert server.agents == ["test/1"]


def test_fetch_json_does_not_follow_a_redirect():
    target = Server(body=b"[]")
    server = Server(status=302, location=target.url)
    try:
        with pytest.raises(OSError):
            run(fetch_json(server.url, {}))
    finally:
        server.close()
        target.close()
    assert target.paths == []


def test_fetch_json_refuses_an_answer_that_is_too_big():
    server = Server(body=b"[" + b" " * (MAX_BYTES + 10) + b"]")
    try:
        with pytest.raises(ValueError):
            run(fetch_json(server.url, {}))
    finally:
        server.close()


def test_fetch_json_refuses_an_answer_that_is_no_json():
    server = Server(body=b"<html>no</html>")
    try:
        with pytest.raises(ValueError):
            run(fetch_json(server.url, {}))
    finally:
        server.close()


def test_fetch_json_refuses_an_error_status():
    server = Server(status=500, body=b"[]")
    try:
        with pytest.raises(OSError):
            run(fetch_json(server.url, {}))
    finally:
        server.close()


def test_a_lone_surrogate_is_invalid_and_does_not_use_the_slot():
    async def scenario():
        geocoder, _, fetch = make()
        with pytest.raises(ToolError) as caught:
            await geocoder.search("\ud800", "de")
        assert caught.value.code == "invalid_parameter"
        await geocoder.search("Köln", "de")  # the slot was not used
        assert len(fetch.calls) == 1

    run(scenario())


@pytest.mark.parametrize(
    "error", [http.client.IncompleteRead(b"x"), http.client.BadStatusLine("x"), RecursionError()]
)
def test_a_broken_answer_is_unreachable(error):
    geocoder, _, _ = make(Recorder(error=error))
    assert code_of(geocoder.search("Köln", "de")) == "geocode_unreachable"


CRLF = bytes((13, 10))


def test_the_whole_request_has_one_deadline_not_one_per_read():
    """A service that sends one byte at a time, each well inside the time of a single read,
    still ends the request after the total time."""
    import socket
    import time

    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(1)

    def trickle():
        connection, _ = listener.accept()
        connection.recv(4096)
        connection.sendall(b"HTTP/1.1 200 OK" + CRLF + b"Content-Length: 40" + CRLF + CRLF)
        for _ in range(40):
            time.sleep(0.2)
            try:
                connection.sendall(b" ")
            except OSError:
                break
        connection.close()

    threading.Thread(target=trickle, daemon=True).start()
    started = time.monotonic()
    try:
        with pytest.raises(TimeoutError):
            _get(f"http://127.0.0.1:{listener.getsockname()[1]}/", {}, 0.7)
    finally:
        listener.close()
    assert time.monotonic() - started < 2.0
