"""The HTTP capture asks only the typed addresses, with GET, and keeps no secret."""

import asyncio
import json

import pytest

from confluxius.core.clock import SystemClock
from confluxius.core.tool_errors import ToolError
from confluxius.plugin_api import Credentials, Secret
from confluxius.simulator.http import HttpDevice
from confluxius.submission.capture_http import capture_http, mask_query, parse_url
from confluxius.submission.link import CaptureError


class Canned:
    """Answers every path with the given status, type and body; remembers the request lines."""

    def __init__(self, routes: dict[str, tuple[int, str, bytes]]) -> None:
        self.routes, self.lines = routes, []

    async def serve(self):
        return await asyncio.start_server(self.handle, "127.0.0.1", 0)

    async def handle(self, reader, writer):
        head = await reader.readuntil(b"\r\n\r\n")
        line = head.split(b"\r\n")[0].decode()
        self.lines.append(line)
        path = line.split(" ")[1].split("?")[0]
        status, kind, body = self.routes.get(path, (404, "text/plain", b"no"))
        writer.write(
            f"HTTP/1.1 {status} X\r\nContent-Type: {kind}\r\nLocation: /other\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
            + body
        )
        await writer.drain()
        writer.close()


def _run(device, paths, *, credentials=None):
    async def run():
        if isinstance(device, Canned):
            server = await asyncio.start_server(device.handle, "127.0.0.1", 0)
        else:
            server = await device.serve("127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        targets = [parse_url(f"http://127.0.0.1:{port}{path}") for path in paths]
        try:
            return await capture_http(targets, clock=SystemClock(), credentials=credentials)
        finally:
            server.close()

    return asyncio.run(run())


def test_a_json_answer_is_stored_anonymised():
    device = HttpDevice(routes={"/data": b'{"ssid": "HeimNetz", "power": 12}'})
    data, state, _ = _run(device, ["/data"])
    (response,) = data["responses"]
    assert (response["path"], response["status"], response["error"]) == ("/data", 200, None)
    assert "HeimNetz" not in response["body"] and json.loads(response["body"])["power"] == 12
    assert state == "checked"


def test_secrets_in_the_query_are_nowhere_in_the_result():
    echo = b'{"you": "admin said hunter22", "again": "hunter22"}'
    device = Canned({"/cm": (200, "application/json", echo)})
    data, _, replaced = _run(device, ["/cm?user=admin&password=hunter22&cmnd=Status"])
    text = json.dumps(data)
    assert "hunter22" not in text and "admin" not in text
    assert data["responses"][0]["path"] == "/cm?user=XXX&password=XXX&cmnd=Status"
    assert replaced and "password=hunter22" in device.lines[0]


def test_a_key_in_the_path_is_not_stored():
    device = Canned(
        {"/api/0123456789abcdef0123456789abcdef/lights": (200, "application/json", b"{}")}
    )
    data, _, _ = _run(device, ["/api/0123456789abcdef0123456789abcdef/lights"])
    assert "0123456789abcdef" not in json.dumps(data)
    assert data["responses"][0]["path"] == "/api/[entfernt]/lights"


def test_basic_auth_works_and_leaves_no_trace():
    device = HttpDevice(auth="basic", username="admin", password="geheim-123")
    credentials = Credentials("admin", Secret("geheim-123"))
    data, _, _ = _run(device, ["/status"], credentials=credentials)
    assert data["responses"][0]["status"] == 200 and "geheim-123" not in json.dumps(data)


def test_six_addresses_are_refused_before_any_request():
    device = HttpDevice()
    with pytest.raises(CaptureError) as error:
        _run(device, ["/status"] * 6)
    assert error.value.code == "too_many_addresses" and device.requests == 0


@pytest.mark.parametrize("size", [200 * 1024, 2 * 1024 * 1024])
def test_a_large_answer_is_not_kept(size):
    device = Canned({"/big": (200, "text/plain", b"x" * size)})
    data, _, _ = _run(device, ["/big"])
    (response,) = data["responses"]
    assert response["error"] == "too_large" and response["body"] is None


def test_a_redirect_is_stored_and_not_followed():
    device = Canned({"/old": (302, "text/plain", b"moved")})
    data, _, _ = _run(device, ["/old"])
    assert data["responses"][0]["status"] == 302 and len(device.lines) == 1


def test_what_is_not_text_is_not_kept():
    device = Canned({"/bin": (200, "application/octet-stream", b"\x00\x01\x02")})
    data, _, _ = _run(device, ["/bin"])
    assert data["responses"][0]["error"] == "not_text"


def test_text_that_is_not_json_cannot_be_vouched_for():
    device = Canned({"/page": (200, "text/html", b"<p>Serial 114182345678</p>")})
    _, state, _ = _run(device, ["/page"])
    assert state == "unchecked"


def test_only_get_is_sent():
    device = Canned({"/a": (200, "application/json", b"{}")})
    _run(device, ["/a", "/b"])
    assert [line.split(" ")[0] for line in device.lines] == ["GET", "GET"]


def test_nobody_listening():
    async def run():
        await capture_http([parse_url("http://127.0.0.1:1/x")], clock=SystemClock())

    with pytest.raises(CaptureError) as error:
        asyncio.run(run())
    assert error.value.code == "unreachable"


def test_a_public_address_is_refused():
    async def run():
        await capture_http([parse_url("http://93.184.216.34/")], clock=SystemClock())

    with pytest.raises(ToolError) as error:
        asyncio.run(run())
    assert error.value.code == "address_not_allowed"


@pytest.mark.parametrize(
    "url",
    [
        "http://a:b@192.168.1.2/",
        "https://192.168.1.2/",
        "192.168.1.2/status",
        "http:///x",
        "http://192.168.1.2:99999/",
    ],
)
def test_addresses_that_are_refused(url):
    with pytest.raises(ValueError):
        parse_url(url)


def test_parse_url_and_mask_query():
    target = parse_url("http://192.168.1.2/a b?x=1#frag")
    assert (target.host, target.port, target.path) == ("192.168.1.2", 80, "/a%20b?x=1")
    assert mask_query("/p?apiKey=s%21cret&n=1") == ("/p?apiKey=XXX&n=1", ["s%21cret", "s!cret"])


def test_a_status_answer_marked_checked_holds_no_address_or_credential():
    body = json.dumps(
        {
            "IP6Global": "2a02:8109:9c40:1f2:aabb:ccff:fe11:2233",
            "MqttHost": "mqtt.mueller-family.de",
            "MqttUser": "hansmueller",
            "api_token": "xYz987abcQweRty",
        }
    ).encode()
    data, state, _ = _run(Canned({"/s": (200, "application/json", body)}), ["/s"])
    text = json.dumps(data)
    assert state == "checked"
    for secret in ("2a02:8109", "mueller", "xYz987abcQweRty"):
        assert secret not in text


def test_a_host_name_that_cannot_be_written_into_a_request_is_refused_clearly():
    async def here(host, port):
        return "127.0.0.1"

    async def run():
        server = await Canned({}).serve()
        port = server.sockets[0].getsockname()[1]
        try:
            target = parse_url(f"http://z\u0142.local:{port}/data")
            await capture_http([target], clock=SystemClock(), check=here)
        finally:
            server.close()

    with pytest.raises(CaptureError) as error:
        asyncio.run(run())
    assert error.value.code == "invalid_request"


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_login_is_an_error_and_not_a_capture(status):
    device = Canned({"/status": (status, "text/plain", b"no")})
    with pytest.raises(CaptureError) as error:
        _run(device, ["/status"], credentials=Credentials("admin", Secret("falsch")))
    assert error.value.code == "login_refused"


def test_a_device_with_the_wrong_password_is_refused_by_the_simulator_too():
    device = HttpDevice(auth="basic", username="admin", password="geheim-123")
    with pytest.raises(CaptureError) as error:
        _run(device, ["/status"], credentials=Credentials("admin", Secret("falsch")))
    assert error.value.code == "login_refused"


@pytest.mark.parametrize("status", [404, 500])
def test_every_address_answered_with_an_error_is_rejected(status):
    device = Canned({"/a": (status, "text/plain", b"no"), "/b": (status, "text/plain", b"no")})
    with pytest.raises(CaptureError) as error:
        _run(device, ["/a", "/b"])
    assert error.value.code == "all_rejected"


def test_one_good_answer_among_the_errors_is_a_capture():
    device = Canned(
        {"/a": (200, "application/json", b'{"x": 1}'), "/b": (401, "text/plain", b"no")}
    )
    data, _, _ = _run(device, ["/a", "/b"])
    assert [r["status"] for r in data["responses"]] == [200, 401]


def test_a_redirect_still_counts_as_an_answer():
    device = Canned({"/old": (302, "text/plain", b"moved")})
    data, _, _ = _run(device, ["/old"])
    assert data["responses"][0]["status"] == 302


class Compressed(Canned):
    """Answers with a compressed body, as a device does for its web page."""

    async def handle(self, reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        body = b"\x1f\x8b\x08\x00not-readable"
        writer.write(
            b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nContent-Encoding: gzip\r\n"
            + f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
            + body
        )
        await writer.drain()
        writer.close()


def test_a_compressed_answer_is_an_answer_that_is_not_kept():
    data, _, _ = _run(Compressed({}), ["/"])
    (response,) = data["responses"]
    assert response["error"] == "encoded" and response["body"] is None
