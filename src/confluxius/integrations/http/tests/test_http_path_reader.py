import asyncio
from decimal import Decimal

import pytest

from confluxius.integrations.http.plugin import HttpAdapter
from confluxius.integrations.http.reading import PathReader
from confluxius.plugin_api import CommunicationError, HttpResponse, PointAddress


class FakeClient:
    def __init__(self, body=b"{}", status=200, credentials=False):
        self.body = body
        self.status = status
        self.has_credentials = credentials
        self.paths = []

    async def get(self, path, *, query=None, headers=()):
        self.paths.append(path)
        return HttpResponse(status=self.status, reason="", headers=(), body=self.body)


def address(point, path, request=None):
    data = {"path": path}
    if request:
        data["request"] = request
    return PointAddress(point, data, 1, "f64")


def read(client, *items, options=None):
    reader = PathReader()
    requests = reader.plan(list(items), options or {"request": "/status"})
    assert len(requests) == 1
    return asyncio.run(reader.read(client, requests[0]))


def test_adapter_offers_the_reader_for_http_only():
    adapter = HttpAdapter()
    assert isinstance(adapter.reader("http"), PathReader)
    assert adapter.reader("modbus_tcp") is None


def test_plan_groups_by_target():
    items = [
        address("a", "x", "/status"),
        address("b", "y", "/settings"),
        address("c", "z", "/status"),
    ]
    requests = PathReader().plan(items, {})
    assert {r.key: r.points for r in requests} == {"/status": ("a", "c"), "/settings": ("b",)}
    assert requests[0].data == {"target": "/status", "paths": {"a": "x", "c": "z"}}


def test_plan_falls_back_to_the_option_and_fails_without_target():
    assert PathReader().plan([address("a", "x")], {"request": "/s"})[0].key == "/s"
    with pytest.raises(ValueError, match="no_request"):
        PathReader().plan([address("a", "x")], {})


def test_read_paths_with_colon_keys():
    client = FakeClient(b'{"switch:0": {"apower": 12.5, "output": true, "n": 3, "t": "x"}}')
    result = read(
        client,
        address("p", "switch:0.apower"),
        address("o", "switch:0.output"),
        address("n", "switch:0.n"),
        address("t", "switch:0.t"),
    )
    assert result == {"p": Decimal("12.5"), "o": True, "n": 3, "t": "x"}
    assert isinstance(result["n"], int) and client.paths == ["/status"]


def test_list_index_path():
    client = FakeClient(b'{"meters": [{"power": 1}, {"power": 2.5}]}')
    assert read(client, address("p", "meters.1.power")) == {"p": Decimal("2.5")}


def test_null_value_is_returned():
    assert read(FakeClient(b'{"a": null}'), address("p", "a")) == {"p": None}


@pytest.mark.parametrize("path", ["nope", "a.b", "l.5", "l.x", "a.0"])
def test_missing_path_point_absent(path):
    client = FakeClient(b'{"a": 1, "l": [1]}')
    assert read(client, address("p", path), address("q", "a")) == {"q": 1}


def test_401_without_credentials_auth_required():
    with pytest.raises(CommunicationError) as raised:
        read(FakeClient(status=401), address("p", "a"))
    assert raised.value.code == "auth_required"


def test_401_with_credentials_auth_failed():
    with pytest.raises(CommunicationError) as raised:
        read(FakeClient(status=401, credentials=True), address("p", "a"))
    assert raised.value.code == "auth_failed"


@pytest.mark.parametrize("status", [404, 500, 204])
def test_other_status_device_exception(status):
    with pytest.raises(CommunicationError) as raised:
        read(FakeClient(status=status), address("p", "a"))
    assert raised.value.code == "device_exception"


@pytest.mark.parametrize(
    "body",
    [b"not json", b"", b"\xff\xfe", b'{"a": NaN}', b'{"a": ' + b"9" * 5000 + b"}"],
)
def test_bad_frames(body):
    with pytest.raises(CommunicationError) as raised:
        read(FakeClient(body), address("p", "a"))
    assert raised.value.code == "frame_error"


@pytest.mark.parametrize("depth", [65, 1000, 100000])
def test_deep_nesting_frame_error(depth):
    body = b"[" * depth + b"]" * depth
    with pytest.raises(CommunicationError) as raised:
        read(FakeClient(body), address("p", "0"))
    assert raised.value.code == "frame_error"


def test_nesting_of_64_is_accepted():
    body = b"[" * 64 + b"]" * 64
    assert read(FakeClient(body), address("p", "1")) == {}


@pytest.mark.parametrize("body", [b'{"a": {}, "b": 1}', b'{"a": [1], "b": 1}'])
def test_path_resolving_to_a_container_is_absent_for_that_point_only(body):
    result = read(FakeClient(body), address("p", "a"), address("q", "b"))
    assert set(result) == {"q"}
