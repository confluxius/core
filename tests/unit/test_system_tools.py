"""Port list and passive listening for the API (phase 8c-2): the service behind the routes."""

import asyncio
from datetime import UTC, datetime

import pytest

from confluxius.core.clock import FakeClock
from confluxius.listen import ListenError
from confluxius.platform.ports import SerialPort
from confluxius.system_tools import SystemToolsService, ToolError

NOW = datetime(2026, 11, 23, 12, 0, tzinfo=UTC)


def port(device, path=None, busy=None):
    return SerialPort(device, path or device, None, None, None, "adapter", busy)


PORTS = [port("/dev/serial/by-id/a", "/dev/ttyUSB0"), port("/dev/ttyUSB1", busy="resource:meter")]


class Listener:
    def __init__(self, result=None, error=None, block=False):
        self.calls = []
        self.result = result or {"device": "x", "found": None, "tried": []}
        self.error = error
        self.gate = asyncio.Event()
        self.block = block
        self.entered = asyncio.Event()

    async def __call__(self, device, *, seconds, clock, configured):
        self.calls.append((device, seconds))
        self.entered.set()
        if self.block:
            await self.gate.wait()
        if self.error:
            raise self.error
        return self.result


def service(listener, ports=PORTS):
    return SystemToolsService(
        lambda: {"/dev/ttyUSB1": "meter"},
        FakeClock(NOW),
        ports=lambda configured: list(ports),
        listener=listener,
    )


def run(scenario):
    return asyncio.run(scenario())


def test_ports_are_listed_with_their_use():
    async def scenario():
        return await service(Listener()).ports()

    listed = run(scenario)
    assert [p["device"] for p in listed] == ["/dev/serial/by-id/a", "/dev/ttyUSB1"]
    assert listed[1]["busy"] == "resource:meter" and listed[0]["busy"] is None


def test_listen_only_on_a_listed_port_and_never_opens_others():
    async def scenario():
        listener = Listener()
        tools = service(listener)
        errors = []
        for device in ("/etc/passwd", "../x", "", "COM99", "x" * 5000, "/dev/ttyUSB1/../sda"):
            with pytest.raises(ToolError) as caught:
                await tools.listen(device, None)
            errors.append(caught.value.code)
        return errors, listener.calls

    errors, calls = run(scenario)
    assert set(errors) == {"unknown_port"} and calls == []


def test_listen_accepts_the_stable_name_and_the_path():
    async def scenario():
        listener = Listener()
        tools = service(listener)
        await tools.listen("/dev/serial/by-id/a", None)
        await tools.listen("/dev/ttyUSB0", None)
        return listener.calls

    assert run(scenario) == [("/dev/serial/by-id/a", 4.0), ("/dev/ttyUSB0", 4.0)]


def test_a_configured_port_is_refused():
    async def scenario():
        listener = Listener()
        with pytest.raises(ToolError) as caught:
            await service(listener).listen("/dev/ttyUSB1", None)
        return caught.value.code, listener.calls

    assert run(scenario) == ("port_configured", [])


def test_listener_errors_are_translated():
    async def scenario():
        out = []
        for error, code in (
            (ListenError("port_configured"), "port_configured"),
            (ListenError("resource_unavailable"), "resource_unavailable"),
        ):
            with pytest.raises(ToolError) as caught:
                await service(Listener(error=error)).listen("/dev/serial/by-id/a", None)
            out.append(caught.value.code == code)
        return out

    assert run(scenario) == [True, True]


@pytest.mark.parametrize("seconds", [0, -1, float("nan"), float("inf"), True, "4", 25.0, 1000])
def test_seconds_are_bounded_by_the_total_of_120(seconds):
    async def scenario():
        listener = Listener()
        with pytest.raises(ToolError) as caught:
            await service(listener).listen("/dev/serial/by-id/a", seconds)
        return caught.value.code, listener.calls

    assert run(scenario) == ("invalid_parameter", [])


def test_the_largest_allowed_seconds_pass():
    async def scenario():
        listener = Listener()
        await service(listener).listen("/dev/serial/by-id/a", 17)
        return listener.calls

    assert len(run(scenario)) == 1


def test_a_second_listen_is_busy_and_the_lock_is_freed_afterwards():
    async def scenario():
        listener = Listener(block=True)
        tools = service(listener)
        first = asyncio.create_task(tools.listen("/dev/serial/by-id/a", None))
        await listener.entered.wait()
        with pytest.raises(ToolError) as caught:
            await tools.listen("/dev/serial/by-id/a", None)
        busy = caught.value.code
        listener.gate.set()
        await first
        again = await tools.listen("/dev/serial/by-id/a", None)
        return busy, again["found"], len(listener.calls)

    assert run(scenario) == ("listen_busy", None, 2)


def test_cancel_and_failure_free_the_lock():
    async def scenario():
        listener = Listener(block=True)
        tools = service(listener)
        task = asyncio.create_task(tools.listen("/dev/serial/by-id/a", None))
        await listener.entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        failing = service(Listener(error=OSError("boom")))
        with pytest.raises(OSError):
            await failing.listen("/dev/serial/by-id/a", None)
        with pytest.raises(OSError):
            await failing.listen("/dev/serial/by-id/a", None)  # not busy: the flag was cleared
        listener.block = False
        return await tools.listen("/dev/serial/by-id/a", None)

    assert run(scenario)["found"] is None


def test_seconds_leave_room_for_opening_and_closing_every_setting():
    async def scenario():
        listener = Listener()
        tools = service(listener)
        await tools.listen("/dev/serial/by-id/a", 17)  # 6 * (17 + 3) = 120
        with pytest.raises(ToolError) as caught:
            await tools.listen("/dev/serial/by-id/a", 18)
        return caught.value.code, len(listener.calls)

    assert run(scenario) == ("invalid_parameter", 1)


@pytest.mark.parametrize("seconds", [10**400, -(10**400), 1e308])
def test_enormous_seconds_are_invalid_parameter(seconds):
    async def scenario():
        with pytest.raises(ToolError) as caught:
            await service(Listener()).listen("/dev/serial/by-id/a", seconds)
        return caught.value.code

    assert run(scenario) == "invalid_parameter"


def test_a_port_held_by_a_resource_names_its_adapter():
    async def scenario():
        tools = SystemToolsService(
            lambda: {"/dev/ttyUSB1": "meter"},
            FakeClock(NOW),
            ports=lambda configured: list(PORTS),
            listener=Listener(),
            adapter_of=lambda resource_id: {"meter": "schueco"}.get(resource_id),
        )
        return await tools.ports()

    listed = run(scenario)
    assert listed[0]["busy_adapter"] is None and listed[1]["busy_adapter"] == "schueco"
