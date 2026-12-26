"""Capture for a missing device as the web interface asks for it: drafts in memory, only the
home network, one job at a time and no password anywhere."""

import asyncio
import json
from contextlib import asynccontextmanager

import pytest

from confluxius.core.clock import SystemClock
from confluxius.core.netguard import check_target
from confluxius.core.tool_errors import ToolError
from confluxius.simulator.pi30 import ANSWERS_PI30, Pi30Inverter, serve_pi30_tcp
from confluxius.simulator.slave import ModbusSlave
from confluxius.simulator.tcp import serve_tcp
from confluxius.submission import format as submission_format
from confluxius.submission.format import loads
from confluxius.submission_service import DRAFT_SECONDS, MAX_DRAFTS, SubmissionService


class Clock(SystemClock):
    offset = 0.0

    def monotonic(self) -> float:
        return super().monotonic() + self.offset


PORTS = [
    {"device": "COM1", "path": "/dev/serial/by-id/free", "busy": None},
    {"device": "COM2", "path": "/dev/serial/by-id/bus", "busy": "resource:bus"},
]
READING = {"name": "a", "value": "1", "unit": "", "kind": "other"}
RTU = {
    "unit": 1,
    "baudrate": 9600,
    "bytesize": 8,
    "parity": "N",
    "stopbits": 1,
    "sole_master": True,
    "ranges": [{"table": "holding", "start": 0, "count": 1}],
    "sunspec": False,
}


async def _ports():
    return PORTS


async def _loopback(host, port, **options):
    return "127.0.0.1"


def _forbidden(*args, **kwargs):
    raise AssertionError("nothing must be opened")


def _service(clock=None, **options):
    options.setdefault("netcheck", _loopback)
    options.setdefault("serial_capture", _forbidden)
    options.setdefault("serial_transport", _forbidden)
    return SubmissionService(_ports, clock or Clock(), version="1", **options)


@asynccontextmanager
async def _slave():
    slave = ModbusSlave(1, inputs={0: 17254, 1: 13108})
    server = await serve_tcp([slave], "127.0.0.1", 0)
    try:
        yield slave, server.sockets[0].getsockname()[1]
    finally:
        server.close()


def _body(connection, params, draft=None, readings=()):
    return {
        "draft": draft,
        "connection": connection,
        "label": "",
        "readings": list(readings),
        "params": params,
    }


def _tcp(port, draft=None, **params):
    params = {
        "host": "meter",
        "port": port,
        "unit": 1,
        "ranges": [{"table": "input", "start": 0, "count": 2}],
        "sunspec": False,
        **params,
    }
    return _body("modbus_tcp", params, draft)


def _preview(draft, **facts):
    facts = {"manufacturer": "Acme", "model": "Meter 5", **facts}
    return {"draft": draft, "facts": facts, "edits": {}}


async def _code(work):
    with pytest.raises(ToolError) as error:
        await work
    return error.value.code


def _registers(shown):
    return loads(shown["text"].encode())["snapshots"][0]["data"]["blocks"][0]["registers"]


def test_modbus_capture_then_preview_gives_a_loadable_file():
    async def run():
        service = _service()
        async with _slave() as (_, port):
            body = _tcp(port)
            body["readings"] = [{"name": "U", "value": "230,2", "unit": "V", "kind": "other"}]
            done = await service.capture(body)
        assert done["snapshots"] == 1 and done["state"] == "unchecked"
        shown = service.preview(_preview(done["draft"]))
        assert _registers(shown) == [17254, 13108]
        assert shown["filename"] == "geraet-Acme-Meter5.json" and shown["has_readings"]
        assert "17254" in shown["view"]
        block = {"table": "input", "start": 0, "count": 2}
        assert shown["captures"] == [{"label": "", "dropped": False, "blocks": [block]}]
        edits = {"captures": [{"blank": [{"table": "input", "start": 1, "count": 1}]}]}
        blanked = service.preview({**_preview(done["draft"]), "edits": edits})
        assert _registers(blanked) == [17254, 0x5858]

    asyncio.run(run())


def test_further_captures_join_the_draft_until_three():
    async def run():
        service = _service()
        async with _slave() as (slave, port):
            first = await service.capture(_tcp(port))
            for number in (2, 3):
                done = await service.capture(_tcp(port, first["draft"]))
                assert (done["draft"], done["snapshots"]) == (first["draft"], number)
            asked = slave.requests
            assert await _code(service.capture(_tcp(port, first["draft"]))) == "too_many_snapshots"
            other = _body("other", {}, first["draft"])
            assert await _code(service.capture(other)) == "connection_differs"
            assert slave.requests == asked

    asyncio.run(run())


@pytest.mark.parametrize("host", ["127.0.0.1", "localhost"])
@pytest.mark.parametrize("connection", ["modbus_tcp", "http", "pi_query"])
def test_loopback_is_refused_and_nothing_is_asked(host, connection):
    async def run():
        service = _service(netcheck=check_target)
        async with _slave() as (slave, port):
            if connection == "http":
                body = _body("http", {"urls": [f"http://{host}:{port}/"]})
            elif connection == "pi_query":
                body = _body("pi_query", {"host": host, "port": port})
            else:
                body = _tcp(port, host=host)
            assert await _code(service.capture(body)) == "address_not_allowed"
            assert slave.requests == 0

    asyncio.run(run())


@pytest.mark.parametrize("connection", ["modbus_tcp", "http", "pi_query"])
def test_the_own_port_is_refused(connection):
    async def own(host, port, **options):
        return await check_target(host, port, local_addresses=lambda: [host], **options)

    service = _service(netcheck=own, own_ports=lambda: {8470})
    body = _tcp(8470, host="192.168.50.5")
    if connection == "http":
        body = _body("http", {"urls": ["http://192.168.50.5:8470/api"]})
    if connection == "pi_query":
        body = _body("pi_query", {"host": "192.168.50.5", "port": 8470})
    assert asyncio.run(_code(service.capture(body))) == "own_port"


@pytest.mark.parametrize("device,code", [("COM9", "unknown_port"), ("COM2", "port_busy")])
@pytest.mark.parametrize("connection", ["serial_listen", "modbus_rtu"])
def test_a_serial_port_must_be_listed_and_free(connection, device, code):
    params = {"device": device}
    if connection == "modbus_rtu":
        params |= RTU
    assert asyncio.run(_code(_service().capture(_body(connection, params)))) == code


@pytest.mark.parametrize("connection", ["serial_listen", "modbus_rtu"])
def test_a_serial_port_without_permission_is_told(connection, monkeypatch):
    monkeypatch.setattr("confluxius.submission_service.port_denied", lambda device: True)
    params = {"device": "COM1"}
    if connection == "modbus_rtu":
        params |= RTU
    assert asyncio.run(_code(_service().capture(_body(connection, params)))) == "port_denied"


@pytest.mark.parametrize("confirmed", [False, None, "yes", 1])
def test_rtu_needs_the_confirmation(confirmed):
    params = {"device": "COM1", **RTU, "sole_master": confirmed}
    code = asyncio.run(_code(_service().capture(_body("modbus_rtu", params))))
    assert code == "sole_master_required"


def test_listening_goes_to_the_serial_capture():
    async def heard(device, *, clock):
        assert device == "/dev/serial/by-id/free"
        return {"captures": []}, "checked", ["meter number"]

    body = _body("serial_listen", {"device": "/dev/serial/by-id/free"})
    done = asyncio.run(_service(serial_capture=heard).capture(body))
    assert done["replaced"] == ["meter number"] and done["suspect"] is False


_LINE = {"baudrate": 19200, "bytesize": 8, "parity": "E", "stopbits": 1}


def test_listening_with_the_settings_of_the_device_tries_only_those():
    seen = {}

    async def heard(device, *, clock, settings, seconds, timed):
        seen.update(device=device, settings=settings, seconds=seconds, timed=timed)
        return {"captures": [{"pieces": [], "suspect": "zero_bytes"}]}, "unchecked", []

    body = _body("serial_listen", {"device": "/dev/serial/by-id/free", "settings": _LINE})
    done = asyncio.run(_service(serial_capture=heard).capture(body))
    assert seen["device"] == "/dev/serial/by-id/free" and seen["seconds"] == 60.0
    assert seen["timed"] is True and done["suspect"] is True
    assert [(x.baudrate, x.bytesize, x.parity, x.stopbits) for x in seen["settings"]] == [
        (19200, 8, "E", 1)
    ]


@pytest.mark.parametrize(
    "settings",
    [
        {**_LINE, "baudrate": 0},
        {**_LINE, "baudrate": 4_000_001},
        {**_LINE, "bytesize": 9},
        {**_LINE, "parity": "X"},
        {**_LINE, "stopbits": 3},
        {**_LINE, "baudrate": "9600"},
        {"baudrate": 9600},
        {**_LINE, "extra": 1},
        "9600 8N1",
    ],
)
def test_malformed_settings_of_a_listening_capture(settings):
    body = _body("serial_listen", {"device": "/dev/serial/by-id/free", "settings": settings})
    assert asyncio.run(_code(_service().capture(body))) == "invalid_parameter"


def test_one_job_at_a_time_and_the_flag_is_cleared():
    async def run():
        blocked = [True]
        service = _service(blocked=lambda: blocked[0])
        assert await _code(service.capture(_body("other", {}))) == "setup_busy"
        blocked[0] = False
        async with _slave() as (_, port):
            first = asyncio.ensure_future(service.capture(_tcp(port)))
            await asyncio.sleep(0)
            assert service.capturing
            assert await _code(service.capture(_body("other", {}))) == "setup_busy"
            await first
        assert not service.capturing
        assert await _code(service.capture(_tcp(1))) == "unreachable"
        assert not service.capturing
        await service.capture(_body("other", {}))

    asyncio.run(run())


def test_unknown_expired_evicted_and_discarded_drafts():
    async def run():
        clock = Clock()
        service = _service(clock)
        assert await _code(service.capture(_body("other", {}, "nothing"))) == "unknown_draft"
        old = (await service.capture(_body("other", {})))["draft"]
        for _ in range(2):  # used: lives on
            clock.offset += DRAFT_SECONDS - 60
            service.preview(_preview(old))
        clock.offset += DRAFT_SECONDS + 1
        with pytest.raises(ToolError, match="unknown_draft"):
            service.preview(_preview(old))
        drafts = []
        for _ in range(MAX_DRAFTS + 1):
            drafts.append((await service.capture(_body("other", {})))["draft"])
            clock.offset += 1
        assert len(set(drafts)) == len(drafts) and len(drafts[0]) >= 20
        with pytest.raises(ToolError, match="unknown_draft"):
            service.preview(_preview(drafts[0]))
        service.discard(drafts[1])
        service.discard(drafts[1])
        with pytest.raises(ToolError, match="unknown_draft"):
            service.preview(_preview(drafts[1]))

    asyncio.run(run())


@pytest.mark.parametrize("status", ["200 OK", "401 Unauthorized"])
def test_the_password_appears_nowhere(status, caplog):
    caplog.set_level("DEBUG")

    async def handle(reader, writer):
        await reader.readuntil(b"\r\n\r\n")
        body = b'{"you": "Zr9-secret-pw"}'
        writer.write(
            f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n".encode()
            + body
        )
        await writer.drain()
        writer.close()

    async def run():
        server = await asyncio.start_server(handle, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        service = _service()
        params = {
            "urls": [f"http://meter:{port}/status"],
            "username": "admin",
            "password": "Zr9-secret-pw",
        }
        try:
            if status.startswith(
                "401"
            ):  # a refused login is an error, which must not name the password
                with pytest.raises(ToolError, match="login_refused") as refused:
                    await service.capture(_body("http", params))
                assert (
                    "Zr9-secret-pw" not in str(refused.value) and "Zr9-secret-pw" not in caplog.text
                )
                return
            done = await service.capture(_body("http", params))
        finally:
            server.close()
        shown = service.preview(_preview(done["draft"]))
        for text in (json.dumps(done), shown["text"], shown["view"], repr(service._drafts)):
            assert "Zr9-secret-pw" not in text
        assert "Zr9-secret-pw" not in caplog.text

    asyncio.run(run())


def test_the_view_holds_no_direction_characters():
    async def heard(device, *, clock):
        response = {"path": "/", "status": 200, "body": "a\u202eb", "error": None}
        return {"responses": [response]}, "checked", []

    async def run():
        service = _service(serial_capture=heard)
        done = await service.capture(_body("serial_listen", {"device": "COM1"}))
        shown = service.preview(_preview(done["draft"]))
        assert "\u202e" not in shown["view"] and "\u202e" in shown["text"]

    asyncio.run(run())


def test_a_capture_that_makes_the_file_too_large_leaves_the_draft(monkeypatch):
    async def run():
        service = _service()
        draft = (await service.capture(_body("other", {})))["draft"]
        monkeypatch.setattr(submission_format, "MAX_FILE_BYTES", 700)
        reading = {**READING, "name": "n" * 300}
        body = _body("other", {}, draft, [reading] * 5)
        assert await _code(service.capture(body)) == "file_too_large"
        monkeypatch.undo()
        assert len(loads(service.preview(_preview(draft))["text"].encode())["snapshots"]) == 1

    asyncio.run(run())


@pytest.mark.parametrize(
    "body,code",
    [
        (None, "invalid_parameter"),
        ([], "invalid_parameter"),
        ({**_body("other", {}), "extra": 1}, "invalid_parameter"),
        (_body("other", {"host": "x"}), "invalid_parameter"),
        (_body("carrier pigeon", {}), "invalid_parameter"),
        (_body("other", {}, 5), "invalid_parameter"),
        (_body("other", {}, readings=[READING] * 51), "invalid_parameter"),
        (_body("other", {}, readings=[{**READING, "value": " "}]), "invalid_parameter"),
        (_body("other", {}, readings=[{**READING, "kind": "watts"}]), "invalid_parameter"),
        (_tcp(502, unit=True), "invalid_parameter"),
        (_tcp(502, unit=248), "invalid_parameter"),
        (_tcp(0), "invalid_parameter"),
        (_tcp(502, ranges=[{"table": "coil", "start": 0, "count": 1}]), "invalid_range"),
        (_tcp(502, ranges=[]), "invalid_range"),
        (_tcp(502, ranges=[{"table": "input", "start": 0, "count": 2001}]), "too_many_registers"),
        (_body("http", {"urls": []}), "invalid_parameter"),
        (_body("http", {"urls": ["http://a/"] * 6}), "too_many_addresses"),
        (_body("http", {"urls": ["https://a/"]}), "unsupported_host"),
        (_body("http", {"urls": ["http://a/"], "password": "x"}), "invalid_parameter"),
    ],
)
def test_malformed_captures(body, code):
    assert asyncio.run(_code(_service().capture(body))) == code


@pytest.mark.parametrize(
    "change,code",
    [
        ({"facts": {"manufacturer": "Acme"}}, "invalid_facts"),
        ({"facts": {"manufacturer": "Acme", "model": "X", "colour": "red"}}, "invalid_parameter"),
        (
            {"facts": {"manufacturer": "A", "model": "X", "document_url": "http://nas/a"}},
            "document_not_public",
        ),
        ({"edits": {"words": ["ab"]}}, "invalid_parameter"),
        ({"edits": {"words": ['a"b c']}}, "invalid_parameter"),
        ({"edits": {"words": ["abc\\def"]}}, "invalid_parameter"),
        ({"edits": {"captures": [{}, {}]}}, "invalid_parameter"),
        (
            {"edits": {"captures": [{"blank": [{"table": "input", "start": 0, "count": 1}]}]}},
            "invalid_range",
        ),
    ],
)
def test_malformed_previews(change, code):
    async def run():
        service = _service()
        draft = (await service.capture(_body("other", {})))["draft"]
        with pytest.raises(ToolError) as error:
            service.preview({**_preview(draft), **change})
        assert error.value.code == code

    asyncio.run(run())


def test_the_capture_heading_loses_a_blanked_word_too():
    async def run():
        service = _service()
        body = {**_body("other", {}), "label": "bei Mueller"}
        done = await service.capture(body)
        shown = service.preview({**_preview(done["draft"]), "edits": {"words": ["Mueller"]}})
        assert shown["captures"][0]["label"] == "bei [entfernt]"

    asyncio.run(run())


def _check(body):
    return {"connection": body["connection"], "params": body["params"]}


def test_a_check_reads_the_device_and_keeps_nothing():
    async def run():
        service = _service()
        async with _slave() as (slave, port):
            assert await service.check(_check(_tcp(port))) == {"ok": True}
            assert slave.requests > 0
        assert service._drafts == {} and not service.capturing

    asyncio.run(run())


def test_a_check_says_why_the_device_cannot_be_read():
    async def run():
        service = _service()
        assert await _code(service.check(_check(_tcp(1)))) == "unreachable"
        assert not service.capturing

    asyncio.run(run())


@pytest.mark.parametrize(
    "connection,params", [("other", {}), ("serial_listen", {"device": "COM1"})]
)
def test_a_check_asks_nothing_of_what_cannot_be_asked(connection, params):
    async def run():
        service = _service()  # a serial capture or port check would raise here
        assert await service.check({"connection": connection, "params": params}) == {"ok": True}

    asyncio.run(run())


def test_a_check_is_one_job_with_the_others():
    async def run():
        blocked = [True]
        service = _service(blocked=lambda: blocked[0])
        assert await _code(service.check(_check(_tcp(1)))) == "setup_busy"
        blocked[0] = False
        async with _slave() as (_, port):
            first = asyncio.ensure_future(service.check(_check(_tcp(port))))
            await asyncio.sleep(0)
            assert await _code(service.capture(_body("other", {}))) == "setup_busy"
            await first
        assert not service.capturing

    asyncio.run(run())


@pytest.mark.parametrize(
    "body", [{}, {"connection": "x", "params": {}}, {"connection": "http", "params": {"urls": []}}]
)
def test_a_malformed_check_is_refused(body):
    async def run():
        service = _service()
        with pytest.raises(ToolError):
            await service.check(body)

    asyncio.run(run())


@asynccontextmanager
async def _inverter():
    inverter = Pi30Inverter(ANSWERS_PI30)
    server = await serve_pi30_tcp(inverter, "127.0.0.1", 0)
    try:
        yield inverter, server.sockets[0].getsockname()[1]
    finally:
        server.close()


def test_a_pi_capture_over_a_network_adapter():
    async def run():
        service = _service()
        async with _inverter() as (_, port):
            taken = await service.capture(_body("pi_query", {"host": "inverter", "port": port}))
        shown = service.preview(_preview(taken["draft"], manufacturer="MPP Solar", model="PIP"))
        doc = loads(shown["text"].encode())
        assert doc["device"]["connection"] == "pi_query"
        answers = {a["command"]: a for a in doc["snapshots"][0]["data"]["answers"]}
        assert answers["QPIGS"]["outcome"] == "answer" and answers["QPIGS"]["checksum"] == "ok"
        assert answers["QID"]["checksum"] == "anonymized"
        assert "92931909100412" not in shown["text"]
        assert b"92931909100412".hex() not in shown["text"]
        assert "QPIGS" in shown["view"] and "28 32" in shown["view"]  # "(2" of the answer, as hex

    asyncio.run(run())


def test_a_pi_check_asks_only_for_the_protocol():
    async def run():
        service = _service()
        async with _inverter() as (inverter, port):
            body = {"connection": "pi_query", "params": {"host": "inverter", "port": port}}
            assert await service.check(body) == {"ok": True}
            assert set(inverter.requests) <= {"QPI", "^P005PI"}
        assert service._drafts == {}

    asyncio.run(run())


@pytest.mark.parametrize(
    "params",
    [
        {"host": "x", "port": 8899, "device": "/dev/ttyUSB0", "baudrate": 2400},
        {},
        {"host": "x"},
        {"device": "/dev/ttyUSB0"},
        {"host": "x", "port": 0},
    ],
)
def test_pi_params_are_either_serial_or_network(params):
    assert asyncio.run(_code(_service().capture(_body("pi_query", params)))) == "invalid_parameter"
