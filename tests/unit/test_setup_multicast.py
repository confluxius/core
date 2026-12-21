"""The wizard's listen endpoint for multicast devices, and the test of a multicast draft."""

# ruff: noqa: F401, F811 - the imported fixture is meant to be named like that

import asyncio
import logging
from types import SimpleNamespace

import pytest
from test_setup_service import SETTINGS, Prober, loaded

from confluxius import setup_service
from confluxius.config.validation import CORE_SCHEMA, resource_checks
from confluxius.core.clock import SystemClock
from confluxius.core.tool_errors import ToolError
from confluxius.platform.generic import GenericPlatform
from confluxius.plugin_api import Heard, Multicast
from confluxius.plugin_api.schema import validate
from confluxius.plugin_api.setup import Attachment, Setup
from confluxius.setup_service import SetupService
from confluxius.transports.memory import MemoryDatagramTransport

GROUP = "239.12.255.254"


def identify(datagram: bytes):
    if not datagram.startswith(b"M:"):
        return None
    serial, _, rest = datagram[2:].decode().partition(":")
    return Heard(serial, f"Meter {serial}", rest or "no summary")


class Stub:
    wizard = Setup(
        Attachment(kinds=("multicast",), multicast=Multicast(GROUP, 9522)),
        ("connection", "detect", "test", "name"),
        identify=identify,
    )


class Plain:
    wizard = Setup(Attachment(kinds=("none",)), ("name",))


def candidate(plugin_id, cls):
    return SimpleNamespace(
        manifest=SimpleNamespace(id=plugin_id, kind="device"),
        accepted=True,
        plugin_class=cls,
        profiles=[],
    )


@pytest.fixture(autouse=True)
def short(monkeypatch):
    monkeypatch.setattr(setup_service, "MULTICAST_LISTEN_SECONDS", 0.3)


class Fake:
    """The transport factory: remembers what was asked and what it handed out."""

    def __init__(self, *datagrams, fail=None):
        self.asked = []
        self.transports = []
        self.datagrams = datagrams
        self.fail = fail

    def __call__(self, group, port, interface):
        self.asked.append((group, port, interface))
        transport = MemoryDatagramTransport(SystemClock())
        for datagram in self.datagrams:
            transport.push(datagram)
        if self.fail is not None:
            transport.fail(self.fail)
        self.transports.append(transport)
        return transport


def service_with(loaded, tmp_path, fake, *, resources=(), configured=()):
    _, translator = loaded
    (tmp_path / "config").mkdir(exist_ok=True)

    async def ports():
        return []

    service = SetupService(
        candidates=lambda: [candidate("stub", Stub), candidate("plain", Plain)],
        ports=ports,
        settings=lambda: SETTINGS,
        clock=SystemClock(),
        platform=GenericPlatform(tmp_path / "config", tmp_path / "data"),
        translator=translator,
        prober=Prober(),
        resources=lambda: list(resources),
    )
    service._multicast = fake
    service.configured = lambda: list(configured)
    return service


def listen(service, draft):
    return asyncio.run(service.multicast_listen(draft))


def refused(service, draft):
    with pytest.raises(ToolError) as caught:
        listen(service, draft)
    return caught.value.code


def test_listen_lists_each_sender_once(loaded, tmp_path):
    fake = Fake(b"M:1900000002:b1", b"M:1900000001:a1", b"garbage", b"M:1900000001:a2")
    service = service_with(loaded, tmp_path, fake)
    answer = listen(service, {"plugin": "stub"})
    assert answer["heard"] == 4
    assert answer["items"] == [
        {"address": "1900000001", "label": "Meter 1900000001", "summary": "a2", "taken_by": ""},
        {"address": "1900000002", "label": "Meter 1900000002", "summary": "b1", "taken_by": ""},
    ]
    assert fake.asked == [(GROUP, 9522, "")]
    assert fake.transports[0].opened == 1 and fake.transports[0].closed >= 1


def test_listen_marks_taken_addresses(loaded, tmp_path):
    configured = [
        {
            "id": "zaehler",
            "title": "Hauszähler",
            "plugin": "stub",
            "connection": {"resource": "multicast_9522", "address": "1900000001"},
        }
    ]
    fake = Fake(b"M:1900000001:x", b"M:1900000002:y")
    service = service_with(loaded, tmp_path, fake, configured=configured)
    items = listen(service, {"plugin": "stub"})["items"]
    assert [(i["address"], i["taken_by"]) for i in items] == [
        ("1900000001", "Hauszähler"),
        ("1900000002", ""),
    ]


def test_listen_returns_empty_with_hint(loaded, tmp_path):
    service = service_with(loaded, tmp_path, Fake())
    assert listen(service, {"plugin": "stub"}) == {"items": [], "heard": 0, "truncated": False}


def test_listen_logs_no_content(loaded, tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    service = service_with(loaded, tmp_path, Fake(b"M:1900000001:secret"))
    listen(service, {"plugin": "stub"})
    assert "1900000001" not in caplog.text and "secret" not in caplog.text


def test_a_failing_identify_drops_the_datagram(loaded, tmp_path):
    class Broken(Stub):
        wizard = Setup(Stub.wizard.attachment, Stub.wizard.steps, identify=lambda data: 1 / 0)

    service = service_with(loaded, tmp_path, Fake(b"M:1900000001:x"))
    service._candidates = lambda: [candidate("stub", Broken)]
    assert listen(service, {"plugin": "stub"}) == {"items": [], "heard": 1, "truncated": False}


def test_a_socket_that_cannot_open_is_a_failed_test_with_the_errno_logged(loaded, tmp_path, caplog):
    class Refusing(MemoryDatagramTransport):
        async def open(self):
            raise OSError(99, "")

    service = service_with(loaded, tmp_path, lambda *a: Refusing(SystemClock()))
    assert refused(service, {"plugin": "stub"}) == "test_failed"
    assert "errno 99" in caplog.text


@pytest.mark.parametrize(
    "draft",
    [{}, {"plugin": 7}, {"plugin": "stub", "x": 1}, {"plugin": "plain"}],
)
def test_a_malformed_listen_request_is_refused(loaded, tmp_path, draft):
    service = service_with(loaded, tmp_path, Fake())
    assert refused(service, draft) == "invalid_parameter"


def test_an_unknown_plugin_is_refused(loaded, tmp_path):
    assert refused(service_with(loaded, tmp_path, Fake()), {"plugin": "nope"}) == "unknown_plugin"


def test_one_listening_at_a_time(loaded, tmp_path):
    service = service_with(loaded, tmp_path, Fake())

    async def body():
        first = asyncio.ensure_future(service.multicast_listen({"plugin": "stub"}))
        await asyncio.sleep(0.05)
        assert service.testing
        with pytest.raises(ToolError) as caught:
            await service.multicast_listen({"plugin": "stub"})
        await first
        return caught.value.code

    assert asyncio.run(body()) == "setup_busy"


@pytest.mark.parametrize("existing", [False, True])
def test_the_test_of_a_multicast_draft_runs_on_a_multicast_resource(loaded, tmp_path, existing):
    prober = Prober()
    service = service_with(
        loaded,
        tmp_path,
        Fake(),
        resources=[{"id": "multicast_9522", "kind": "multicast", "group": GROUP, "port": 9522}],
    )
    service._prober = prober
    resource = {"id": "multicast_9522"} if existing else {"kind": "multicast"}
    asyncio.run(service.test({"plugin": "stub", "resource": resource, "settings": {}}, "de"))
    config = prober.seen[0]["config"]
    assert config["resources"] == [
        {
            "kind": "multicast",
            "group": GROUP,
            "port": 9522,
            "interface": "",
            "id": setup_service.PROBE_RESOURCE,
        }
    ]
    checked, issues = validate(CORE_SCHEMA, {"resources": config["resources"]})
    assert issues == [] and resource_checks(checked) == []


def test_the_test_refuses_a_multicast_resource_for_a_plugin_without_one(loaded, tmp_path):
    service = service_with(loaded, tmp_path, Fake())
    with pytest.raises(ToolError) as caught:
        asyncio.run(
            service.test({"plugin": "plain", "resource": {"kind": "multicast"}, "settings": {}})
        )
    assert caught.value.code == "invalid_parameter"


def _add(resource):
    from confluxius.web.setup_routes import parse_add

    integration = {"id": "m", "plugin": "stub", "connection": {"resource": "multicast_9522"}}
    return parse_add({"integration": integration, "resource": resource})


def test_the_route_accepts_a_multicast_resource():
    resource = {"id": "multicast_9522", "kind": "multicast", "group": GROUP, "port": 9522}
    assert _add(resource)[2] == resource


@pytest.mark.parametrize(
    "change",
    [
        {"host": "h"},
        {"device": "x"},
        {"port": "9522"},
        {"port": True},
        {"group": ""},
        {"interface": 4},
    ],
)
def test_the_route_refuses_a_malformed_multicast_resource(change):
    from confluxius.web.setup_routes import _Bad

    resource = {"id": "multicast_9522", "kind": "multicast", "group": GROUP, "port": 9522}
    with pytest.raises(_Bad):
        _add({**resource, **change})


def test_listen_caps_the_senders_and_says_so(loaded, tmp_path):
    fake = Fake(*(f"M:19000{n:05d}:x".encode() for n in range(60)))
    answer = listen(service_with(loaded, tmp_path, fake), {"plugin": "stub"})
    assert (len(answer["items"]), answer["heard"], answer["truncated"]) == (50, 60, True)
    assert answer["items"][0]["address"] == "1900000000"


def test_listen_is_not_truncated_below_the_cap(loaded, tmp_path):
    answer = listen(service_with(loaded, tmp_path, Fake(b"M:1900000001:x")), {"plugin": "stub"})
    assert answer["truncated"] is False


def test_the_multicast_group_and_port_are_in_the_plugins_declaration(loaded, tmp_path):
    from test_setup_service import _with_wizard, service_of

    candidates, translator = _with_wizard(loaded, "meter", Stub.wizard)
    item = next(
        i
        for i in service_of((candidates, translator), tmp_path, None).plugins("de")
        if i["id"] == "meter"
    )
    assert item["setup"]["attachment"]["multicast"] == {"group": GROUP, "port": 9522}


def _resource(resource_id, interface="192.168.1.20", port=9522):
    return {
        "id": resource_id,
        "kind": "multicast",
        "group": GROUP,
        "port": port,
        "interface": interface,
    }


def test_listen_uses_the_interface_of_the_resource_on_the_group(loaded, tmp_path):
    fake = Fake()
    resources = [_resource("other", "10.0.0.1", port=9999), _resource("sma_bus")]
    listen(service_with(loaded, tmp_path, fake, resources=resources), {"plugin": "stub"})
    assert fake.asked == [(GROUP, 9522, "192.168.1.20")]


@pytest.mark.parametrize("resource", [{"id": "second"}, {"kind": "multicast"}])
def test_the_test_uses_the_interface_of_the_existing_resource(loaded, tmp_path, resource):
    resources = [_resource("first", "10.0.0.1"), _resource("second")]
    service = service_with(loaded, tmp_path, Fake(), resources=resources)
    service._prober = prober = Prober()
    asyncio.run(service.test({"plugin": "stub", "resource": resource, "settings": {}}, "de"))
    expected = "192.168.1.20" if "id" in resource else "10.0.0.1"
    assert prober.seen[0]["config"]["resources"][0]["interface"] == expected


def test_listen_marks_addresses_taken_at_a_resource_with_an_interface(loaded, tmp_path):
    connection = {"resource": "sma_bus", "address": "1900000001"}
    configured = [{"id": "z", "title": "Keller", "plugin": "stub", "connection": connection}]
    service = service_with(
        loaded,
        tmp_path,
        Fake(b"M:1900000001:x"),
        resources=[_resource("sma_bus")],
        configured=configured,
    )
    assert listen(service, {"plugin": "stub"})["items"][0]["taken_by"] == "Keller"


def test_a_flood_of_senders_is_not_kept(loaded, tmp_path):
    datagrams = [f"M:19000{n:05d}:x".encode() for n in range(500)]
    fake = Fake(*datagrams, b"M:1900000000:newest")
    service = service_with(loaded, tmp_path, fake)
    heard, senders = asyncio.run(service._hear(GROUP, 9522, "", identify))
    assert heard == 501 and len(senders) == setup_service.MAX_SENDERS + 1
    assert senders["1900000000"].summary == "newest"
