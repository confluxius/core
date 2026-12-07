"""The Tasmota plugin switches a relay and reads its state back."""

import asyncio
from decimal import Decimal

import pytest
from tasmota_fixtures import MAC, Rig, load

from confluxius.core.registry import entity_uid
from confluxius.integrations.tasmota.plugin import TasmotaIntegration
from confluxius.plugin_api import CommunicationError, Priority, WriteRefused, WriteResult, writes


async def started(doc=None, *, credentials=False):
    rig = Rig(doc, credentials=credentials)
    await rig.start()
    return rig


def checked(scenario):
    return asyncio.run(asyncio.wait_for(scenario(), 20))  # a hang is a failure


def test_tasmota_overrides_write():
    assert writes(TasmotaIntegration)


def test_switching_on_sends_exactly_power1_on_and_reads_back():
    async def scenario():
        rig = await started()
        uid = entity_uid("tasmota", MAC, "relay_1")
        before = rig.states.get(uid)
        result = await rig.plugin.write("relay_1", Decimal(1))
        state = rig.states.get(uid)
        await rig.stop()
        return rig.device, before, result, state

    device, before, result, state = checked(scenario)
    assert device.sequence == ["Status 0", "Status 0", "Power1 on", "Status 11"]
    assert result == WriteResult(Decimal(1))
    assert before is None or before.value is not True
    assert state is not None and state.value is True
    assert device.onces == [True]  # never sent again after the connection closed
    assert device.priorities[-1] is Priority.CONTROL


def test_switching_off_reads_back_off():
    async def scenario():
        doc = load()
        doc["StatusSTS"]["POWER"] = "ON"
        rig = await started(doc)
        result = await rig.plugin.write("relay_1", Decimal(0))
        await rig.stop()
        return rig.device, result

    device, result = checked(scenario)
    assert device.writes == ["Power1 off"] and result == WriteResult(Decimal(0))


def test_four_relays_each_have_their_own_command():
    async def scenario():
        rig = await started(load("four_relays_status0"))
        result = await rig.plugin.write("relay_3", Decimal(0))
        await rig.stop()
        return rig.device, result

    device, result = checked(scenario)
    assert device.writes == ["Power3 off"]
    assert result == WriteResult(Decimal(0))
    assert device.doc["StatusSTS"]["POWER3"] == "OFF" and device.doc["StatusSTS"]["POWER1"] == "ON"


@pytest.mark.parametrize("value", [Decimal(2), Decimal("0.5"), Decimal(-1), Decimal("NaN")])
def test_values_other_than_0_and_1_are_refused_before_anything_is_sent(value):
    async def scenario():
        rig = await started()
        seen = list(rig.device.sequence)
        with pytest.raises(WriteRefused) as caught:
            await rig.plugin.write("relay_1", value)
        await rig.stop()
        return rig.device, seen, caught.value

    device, seen, refused = checked(scenario)
    assert refused.code == "value_invalid"
    assert device.sequence == seen and device.writes == []


@pytest.mark.parametrize("point", ["relay_9", "ds18b20_temperature", "nonsense"])
def test_a_point_that_is_not_a_written_relay_is_refused(point):
    async def scenario():
        rig = await started()
        with pytest.raises(WriteRefused) as caught:
            await rig.plugin.write(point, Decimal(1))
        await rig.stop()
        return rig.device, caught.value

    device, refused = checked(scenario)
    assert refused.code == "point_unknown" and device.writes == []


def test_a_device_that_was_never_found_is_refused():
    async def scenario():
        rig = Rig()
        rig.device.down = True
        await rig.start()
        with pytest.raises(WriteRefused) as caught:
            await rig.plugin.write("relay_1", Decimal(1))
        await rig.stop()
        return caught.value

    assert checked(scenario).code == "device_unknown"


def test_write_refused_when_the_mac_changed():
    async def scenario():
        rig = await started()
        rig.device.doc["StatusNET"]["Mac"] = "11:22:33:44:55:66"
        with pytest.raises(WriteRefused) as caught:
            await rig.plugin.write("relay_1", Decimal(1))
        await rig.stop()
        return rig.device, caught.value

    device, refused = checked(scenario)
    assert refused.code == "device_changed" and device.writes == []


def test_unreadable_answer_gives_no_readback():
    async def scenario():
        rig = await started()
        rig.device.overrides["Status 11"] = b"<html>"
        broken = await rig.plugin.write("relay_1", Decimal(1))
        rig.device.overrides["Status 11"] = b'{"StatusSTS": {}}'
        empty = await rig.plugin.write("relay_1", Decimal(0))
        rig.device.overrides["Power1 on"] = b"???"
        garbled = await rig.plugin.write("relay_1", Decimal(1))
        await rig.stop()
        return broken, empty, garbled

    broken, empty, garbled = checked(scenario)
    assert broken == empty == garbled == WriteResult(None)


@pytest.mark.parametrize(
    ("status", "credentials", "code"),
    [
        (401, False, "auth_required"),
        (401, True, "auth_failed"),
        (429, False, "rate_limited"),
        (404, False, "device_rejected"),
    ],
)
def test_http_errors_map_to_the_refusal_codes(status, credentials, code):
    async def scenario():
        rig = await started(credentials=credentials)
        rig.device.write_status = status
        with pytest.raises(WriteRefused) as caught:
            await rig.plugin.write("relay_1", Decimal(1))
        await rig.stop()
        return caught.value

    assert checked(scenario).code == code


def test_a_server_error_is_left_uncertain():
    async def scenario():
        rig = await started()
        rig.device.write_status = 500
        with pytest.raises(CommunicationError) as caught:
            await rig.plugin.write("relay_1", Decimal(1))
        await rig.stop()
        return caught.value

    error = checked(scenario)
    assert not isinstance(error, WriteRefused) and error.code == "device_exception"


async def start_write(rig, point, value=1):
    task = asyncio.ensure_future(rig.plugin.write(point, Decimal(value)))
    await rig.clock.advance(0)
    return task


def test_a_write_that_hangs_after_sending_raises_timeout_after_ten_seconds():
    async def scenario():
        rig = await started()
        rig.device.write_hang = 1
        task = await start_write(rig, "relay_1")
        await rig.clock.advance(9)
        early = task.done()
        await rig.clock.advance(1)
        outcome = await asyncio.gather(task, return_exceptions=True)
        await rig.stop()
        return rig.device, early, outcome[0]

    device, early, outcome = checked(scenario)
    assert not early
    assert isinstance(outcome, TimeoutError)
    assert len(device.writes) == 1 and not device.lock.locked()


def test_a_write_that_never_got_out_is_refused_at_the_deadline():
    async def scenario():
        rig = await started()
        await rig.device.lock.acquire()  # the transaction is busy
        task = await start_write(rig, "relay_1")
        await rig.clock.advance(10)
        outcome = await asyncio.gather(task, return_exceptions=True)
        rig.device.lock.release()
        await rig.stop()
        return rig.device, outcome[0]

    device, outcome = checked(scenario)
    assert isinstance(outcome, WriteRefused) and outcome.code == "write_deadline"
    assert device.writes == []


def test_a_work_cut_off_without_the_deadline_is_a_communication_error():
    async def scenario():
        rig = await started()

        async def cut_off(point, value, attempt):
            raise asyncio.CancelledError

        rig.plugin._write = cut_off
        with pytest.raises(CommunicationError) as caught:
            await rig.plugin.write("relay_1", Decimal(1))
        await rig.stop()
        return caught.value

    error = checked(scenario)
    assert not isinstance(error, WriteRefused) and error.code == "connection_closed"
