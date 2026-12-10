"""The Shelly plugin writes switches, rollers, lights and dimmers (phase 8b2)."""

import asyncio
import logging
from decimal import Decimal

import pytest
from shelly_fixtures import MAC, Rig, gen1, gen2, install_writes, load, with_components

from confluxius.core.registry import entity_uid
from confluxius.integrations.shelly.catalog import device_key
from confluxius.integrations.shelly.plugin import ShellyIntegration
from confluxius.plugin_api import CommunicationError, Priority, WriteRefused, WriteResult, writes


def gen2_light():
    return {
        "/shelly": load("gen2_light_shelly"),
        "/rpc/Shelly.GetConfig": load("gen2_light_config"),
        "/rpc/Shelly.GetStatus": load("gen2_light_status"),
    }


COVER = {"id": 0, "state": "stopped", "current_pos": 10}


async def started(routes, *, credentials=False, arrives=True):
    rig = Rig(routes, credentials=credentials)
    install_writes(rig.device, roller_arrives=arrives)
    await rig.start()
    return rig


def run(scenario):
    return asyncio.run(asyncio.wait_for(scenario(), 20))  # a hang is a failure


def test_shelly_overrides_write():
    assert writes(ShellyIntegration)


def test_writes_relay_gen1_and_reads_back():
    async def scenario():
        rig = await started(gen1("gen1_shsw1"))
        on = await rig.plugin.write("relay_0", Decimal(1))
        off = await rig.plugin.write("relay_0", Decimal(0))
        await rig.stop()
        return rig.device.writes, on, off

    writes_, on, off = run(scenario)
    assert writes_ == [("/relay/0", {"turn": "on"}), ("/relay/0", {"turn": "off"})]
    assert (on, off) == (WriteResult(Decimal(1)), WriteResult(Decimal(0)))


def test_a_written_switch_is_published_at_once_from_the_read_back():
    async def scenario():
        rig = await started(gen1("gen1_shsw1"))
        uid = entity_uid("shelly", device_key(MAC), "relay_0")
        before = rig.states.get(uid)
        await rig.plugin.write("relay_0", Decimal(1))
        on = rig.states.get(uid)
        await rig.plugin.write("relay_0", Decimal(0))
        off = rig.states.get(uid)
        await rig.stop()
        return before, on, off

    before, on, off = run(scenario)
    assert before is None or before.value is not True
    assert on is not None and on.value is True
    assert off is not None and off.value is False


def test_a_moving_roller_is_followed_and_its_position_published():
    async def scenario():
        rig = await started(gen1("gen1_25roller"), arrives=False)
        roller = rig.device.routes["/status"]["rollers"][0]
        roller["state"] = "open"
        position = entity_uid("shelly", device_key("AABBCCDDEEFF"), "roller_0_position")
        moving = entity_uid("shelly", device_key("AABBCCDDEEFF"), "roller_0_state")
        await rig.plugin.write("roller_0_position", Decimal(40))
        roller["current_pos"] = 25
        await rig.tick(2)
        halfway = (rig.states.get(position), rig.states.get(moving))
        roller.update(current_pos=40, state="stop")
        await rig.tick(2)
        arrived = (rig.states.get(position), rig.states.get(moving))
        asked = len(rig.device.sequence)
        await rig.tick(10)
        quiet = len(rig.device.sequence) == asked
        await rig.stop()
        return halfway, arrived, quiet

    halfway, arrived, quiet = run(scenario)
    assert halfway[0] is not None and halfway[0].value == Decimal(25)
    assert halfway[1] is not None and halfway[1].value == "open"
    assert arrived[0].value == Decimal(40) and arrived[1].value == "stop"
    assert quiet  # it stops asking once the roller stands


def test_a_roller_that_stops_answering_ends_the_following_quietly():
    async def scenario():
        rig = await started(gen1("gen1_25roller"), arrives=False)
        rig.device.routes["/status"]["rollers"][0]["state"] = "open"
        await rig.plugin.write("roller_0_position", Decimal(40))
        follower = rig.plugin._followers["roller_0"]
        rig.device.down = True  # the device does not answer the following
        await rig.tick(2)
        done = follower.done() and not follower.cancelled()
        failure = follower.exception() if done else None
        await rig.stop()
        return done, failure

    done, failure = run(scenario)
    assert done
    assert failure is None  # no "Task exception was never retrieved" in the log


def test_writes_switch_gen2_and_reads_back():
    async def scenario():
        rig = await started(gen2())
        result = await rig.plugin.write("switch_0", Decimal(1))
        await rig.stop()
        return rig.device.writes, result

    writes_, result = run(scenario)
    assert writes_ == [("/rpc/Switch.Set", {"id": "0", "on": "true"})]
    assert result == WriteResult(Decimal(1))


def test_writes_roller_position_gen1_and_reads_the_current_position():
    async def scenario():
        rig = await started(gen1("gen1_25roller"), arrives=False)
        before = rig.device.routes["/status"]["rollers"][0]["current_pos"]
        result = await rig.plugin.write("roller_0_position", Decimal(40))
        await rig.stop()
        return rig.device.writes, result, before

    writes_, result, before = run(scenario)
    assert writes_ == [("/roller/0", {"go": "to_pos", "roller_pos": "40"})]
    assert result == WriteResult(Decimal(str(before)))  # still moving: not the target yet


def test_writes_cover_position_gen2():
    async def scenario():
        rig = await started(with_components(gen2(), cover__0=COVER), arrives=False)
        result = await rig.plugin.write("cover_0_position", Decimal(40))
        await rig.stop()
        return rig.device.writes, result

    writes_, result = run(scenario)
    assert writes_ == [("/rpc/Cover.GoToPosition", {"id": "0", "pos": "40"})]
    assert result == WriteResult(Decimal(10))


def test_writes_light_on_off_and_brightness_gen1():
    async def scenario():
        rig = await started(gen1("gen1_dimmer"))
        off = await rig.plugin.write("light_0", Decimal(0))
        bright = await rig.plugin.write("light_0_brightness", Decimal(70))
        await rig.stop()
        return rig.device.writes, off, bright

    writes_, off, bright = run(scenario)
    assert writes_ == [("/light/0", {"turn": "off"}), ("/light/0", {"brightness": "70"})]
    assert (off, bright) == (WriteResult(Decimal(0)), WriteResult(Decimal(70)))


def test_writes_light_on_off_and_brightness_gen2():
    async def scenario():
        rig = await started(gen2_light())
        off = await rig.plugin.write("light_0", Decimal(0))
        bright = await rig.plugin.write("light_0_brightness", Decimal(70))
        await rig.stop()
        return rig.device.writes, off, bright

    writes_, off, bright = run(scenario)
    assert writes_ == [
        ("/rpc/Light.Set", {"id": "0", "on": "false"}),
        ("/rpc/Light.Set", {"id": "0", "brightness": "70"}),
    ]
    assert (off, bright) == (WriteResult(Decimal(0)), WriteResult(Decimal(70)))


def test_write_uses_control_priority_and_one_transaction():
    async def scenario():
        rig = await started(gen1("gen1_shsw1"))
        attempts = len(rig.device.attempts)
        await rig.plugin.write("relay_0", Decimal(1))
        await rig.stop()
        return rig.device, attempts

    device, attempts = run(scenario)
    assert len(device.attempts) == attempts + 1
    assert device.priorities[-1] is Priority.CONTROL


@pytest.mark.parametrize(
    ("routes", "point", "value"),
    [
        (lambda: gen1("gen1_shsw1"), "relay_0", Decimal("NaN")),
        (lambda: gen1("gen1_shsw1"), "relay_0", Decimal("Infinity")),
        (lambda: gen1("gen1_shsw1"), "relay_0", Decimal("0.5")),
        (lambda: gen1("gen1_shsw1"), "relay_0", Decimal(2)),
        (lambda: gen1("gen1_shsw1"), "relay_0", Decimal(-1)),
        (lambda: gen1("gen1_dimmer"), "light_0_brightness", Decimal(0)),
        (lambda: gen1("gen1_dimmer"), "light_0_brightness", Decimal(101)),
        (lambda: gen1("gen1_dimmer"), "light_0_brightness", Decimal("50.5")),
        (lambda: gen1("gen1_25roller"), "roller_0_position", Decimal(101)),
        (lambda: gen1("gen1_25roller"), "roller_0_position", Decimal(-1)),
    ],
)
def test_invalid_values_are_refused_before_any_request(routes, point, value):
    async def scenario():
        rig = await started(routes())
        attempts = len(rig.device.attempts)
        with pytest.raises(WriteRefused) as caught:
            await rig.plugin.write(point, value)
        await rig.stop()
        return rig.device, attempts, caught.value.code

    device, attempts, code = run(scenario)
    assert code == "value_invalid"
    assert device.writes == [] and len(device.attempts) == attempts


def test_unknown_point_and_unrecognised_device_are_refused():
    async def scenario():
        rig = await started(gen1("gen1_shsw1"))
        with pytest.raises(WriteRefused) as unknown:
            await rig.plugin.write("nothing", Decimal(1))
        with pytest.raises(WriteRefused) as read_only:
            await rig.plugin.write("input_0", Decimal(1))  # a reading, no write point
        await rig.stop()
        down = Rig(gen1("gen1_shsw1"))
        down.device.down = True
        await down.start()
        with pytest.raises(WriteRefused) as unrecognised:
            await down.plugin.write("relay_0", Decimal(1))
        await down.stop()
        return unknown.value.code, read_only.value.code, unrecognised.value.code

    assert run(scenario) == ("point_unknown", "point_unknown", "device_unknown")


@pytest.mark.parametrize(
    ("status", "credentials", "code"),
    [
        (401, False, "auth_required"),
        (401, True, "auth_failed"),
        (429, False, "rate_limited"),
        (404, False, "device_rejected"),
        (400, False, "device_rejected"),
    ],
)
def test_a_sure_http_refusal_becomes_a_write_refusal(status, credentials, code):
    async def scenario():
        rig = await started(gen1("gen1_shsw1"), credentials=credentials)
        rig.device.write_status = status
        with pytest.raises(WriteRefused) as caught:
            await rig.plugin.write("relay_0", Decimal(1))
        await rig.stop()
        return caught.value.code

    assert run(scenario) == code


@pytest.mark.parametrize(
    "failure", ["server_error", "timeout", "redirect", "no_content", "status_read_fails"]
)
def test_an_uncertain_failure_is_no_write_refusal(failure):
    async def scenario():
        rig = await started(gen1("gen1_shsw1"))
        if failure == "timeout":
            rig.device.write_down = True
        elif failure == "status_read_fails":  # written, but the status afterwards cannot be read
            rig.device.status_code = 500
        else:
            rig.device.write_status = {"server_error": 500, "redirect": 302, "no_content": 204}[
                failure
            ]
        with pytest.raises(Exception) as caught:
            await rig.plugin.write("relay_0", Decimal(1))
        await rig.stop()
        return caught.value

    error = run(scenario)
    assert isinstance(error, CommunicationError) and not isinstance(error, WriteRefused)


def test_no_secret_reaches_log_or_code(caplog):
    async def scenario():
        rig = await started(gen1("gen1_shsw1"))
        rig.device.write_status = 404
        with pytest.raises(WriteRefused) as caught:
            await rig.plugin.write("relay_0", Decimal(1))
        await rig.stop()
        return caught.value.code

    with caplog.at_level(logging.DEBUG):
        code = run(scenario)
    assert MAC not in caplog.text + code and "/relay" not in caplog.text + code


def test_a_status_without_the_value_gives_no_readback():
    async def scenario():
        rig = await started(gen1("gen1_shsw1"))
        del rig.device.routes["/status"]["relays"][0]["ison"]
        rig.device.handlers["/relay/0"] = lambda q: {}
        result = await rig.plugin.write("relay_0", Decimal(1))
        await rig.stop()
        return result

    assert run(scenario) == WriteResult(None)


def test_a_write_is_refused_when_another_device_answers_at_the_address():
    async def scenario():
        rig = await started(gen1("gen1_shsw1"))
        rig.device.routes["/shelly"]["mac"] = "112233445566"  # a replaced device, same address
        with pytest.raises(WriteRefused) as caught:
            await rig.plugin.write("relay_0", Decimal(1))
        await rig.stop()
        return rig.device.writes, caught.value.code

    writes_, code = run(scenario)
    assert code == "device_changed" and writes_ == []


def test_generation_3_and_4_devices_write_through_rpc():
    async def scenario():
        routes = gen2()
        routes["/shelly"]["gen"] = 3
        rig = await started(routes)
        result = await rig.plugin.write("switch_0", Decimal(1))
        await rig.stop()
        return rig.device.writes, result

    writes_, result = run(scenario)
    assert writes_ == [("/rpc/Switch.Set", {"id": "0", "on": "true"})]
    assert result == WriteResult(Decimal(1))


# --- buttons: pulse, up, down, stop ------------------------------------------------------------


async def started_clean(routes, **kwargs):
    rig = await started(routes, **kwargs)
    rig.device.sequence.clear()
    return rig


def test_a_pulse_gen1_sends_turn_on_with_timer_and_reads_nothing_back():
    async def scenario():
        rig = await started_clean(gen1("gen1_shsw1"))
        result = await rig.plugin.write("relay_0_pulse", Decimal(1))
        await rig.stop()
        return rig.device, result

    device, result = run(scenario)
    assert device.writes == [("/relay/0", {"turn": "on", "timer": "1"})]
    assert device.sequence == ["/shelly", "/status", "/relay/0"]
    assert result == WriteResult(None)
    assert device.priorities[-1] is Priority.CONTROL


def test_a_pulse_gen2_sends_toggle_after():
    async def scenario():
        rig = await started_clean(gen2())
        rig.device.routes["/rpc/Shelly.GetStatus"]["switch:0"]["output"] = False
        result = await rig.plugin.write("switch_0_pulse", Decimal(1))
        await rig.stop()
        return rig.device, result

    device, result = run(scenario)
    assert device.writes == [("/rpc/Switch.Set", {"id": "0", "on": "true", "toggle_after": "1"})]
    assert device.sequence == ["/shelly", "/rpc/Shelly.GetStatus", "/rpc/Switch.Set"]
    assert result == WriteResult(None)


@pytest.mark.parametrize("generation", [1, 2])
def test_a_pulse_is_refused_while_the_relay_is_on(generation):
    async def scenario():
        if generation == 1:
            rig = await started_clean(gen1("gen1_shsw1"))
            rig.device.routes["/status"]["relays"][0]["ison"] = True
            point = "relay_0_pulse"
        else:
            rig = await started_clean(gen2())
            rig.device.routes["/rpc/Shelly.GetStatus"]["switch:0"]["output"] = True
            point = "switch_0_pulse"
        with pytest.raises(WriteRefused) as caught:
            await rig.plugin.write(point, Decimal(1))
        await rig.stop()
        return rig.device.writes, caught.value.code

    writes_, code = run(scenario)
    assert code == "relay_on" and writes_ == []


@pytest.mark.parametrize("generation", [1, 2])
@pytest.mark.parametrize("state", ["missing", "null", "text"])
def test_a_pulse_is_refused_when_the_state_cannot_be_read(generation, state):
    async def scenario():
        if generation == 1:
            rig = await started_clean(gen1("gen1_shsw1"))
            node, key, point = rig.device.routes["/status"]["relays"][0], "ison", "relay_0_pulse"
        else:
            rig = await started_clean(gen2())
            node = rig.device.routes["/rpc/Shelly.GetStatus"]["switch:0"]
            key, point = "output", "switch_0_pulse"
        if state == "missing":
            del node[key]
        else:
            node[key] = None if state == "null" else "false"
        with pytest.raises(WriteRefused) as caught:
            await rig.plugin.write(point, Decimal(1))
        await rig.stop()
        return rig.device.writes, caught.value.code

    writes_, code = run(scenario)
    assert code == "state_unknown" and writes_ == []


@pytest.mark.parametrize("generation", [1, 2])
def test_a_pulse_whose_state_read_fails_sends_nothing(generation):
    async def scenario():
        if generation == 1:
            rig = await started_clean(gen1("gen1_shsw1"))
            point = "relay_0_pulse"
        else:
            rig = await started_clean(gen2())
            point = "switch_0_pulse"
        original = rig.plugin._get

        async def failing(client, path):
            if path != "/shelly":  # the address check passes, the state read does not
                raise CommunicationError("response_timeout")
            return await original(client, path)

        rig.plugin._get = failing
        with pytest.raises(CommunicationError) as caught:
            await rig.plugin.write(point, Decimal(1))
        await rig.stop()
        return rig.device.writes, caught.value

    writes_, error = run(scenario)
    assert writes_ == [] and not isinstance(error, WriteRefused)


def test_a_pulse_of_a_generation_3_device_toggles_after_one_second():
    async def scenario():
        routes = gen2()
        routes["/shelly"]["gen"] = 3
        rig = await started_clean(routes)
        rig.device.routes["/rpc/Shelly.GetStatus"]["switch:0"]["output"] = False
        result = await rig.plugin.write("switch_0_pulse", Decimal(1))
        await rig.stop()
        return rig.device.writes, result

    writes_, result = run(scenario)
    assert writes_ == [("/rpc/Switch.Set", {"id": "0", "on": "true", "toggle_after": "1"})]
    assert result == WriteResult(None)


@pytest.mark.parametrize(
    ("action", "go"),
    [("open", "open"), ("close", "close"), ("stop", "stop")],
)
@pytest.mark.parametrize("positioning", [True, False])
def test_roller_buttons_gen1(action, go, positioning):
    async def scenario():
        routes = gen1("gen1_25roller")
        routes["/status"]["rollers"][0]["positioning"] = positioning
        rig = await started_clean(routes)
        result = await rig.plugin.write(f"roller_0_{action}", Decimal(1))
        await rig.stop()
        return rig.device, result

    device, result = run(scenario)
    assert device.writes == [("/roller/0", {"go": go})]
    assert device.sequence == ["/shelly", "/roller/0"]
    assert result == WriteResult(None)


@pytest.mark.parametrize(
    ("action", "path"),
    [("open", "Open"), ("close", "Close"), ("stop", "Stop")],
)
@pytest.mark.parametrize("calibrated", [True, False])
def test_cover_buttons_gen2(action, path, calibrated):
    async def scenario():
        cover = dict(COVER)
        if not calibrated:
            del cover["current_pos"]
        rig = await started_clean(with_components(gen2(), cover__0=cover))
        result = await rig.plugin.write(f"cover_0_{action}", Decimal(1))
        await rig.stop()
        return rig.device, result

    device, result = run(scenario)
    assert device.writes == [(f"/rpc/Cover.{path}", {"id": "0"})]
    assert result == WriteResult(None)


@pytest.mark.parametrize(
    ("routes", "point", "value"),
    [
        (lambda: gen1("gen1_shsw1"), "relay_0", 1),
        (lambda: gen1("gen1_shsw1"), "relay_0_pulse", 1),
        (lambda: gen2(), "switch_0", 1),
        (lambda: gen2(), "switch_0_pulse", 1),
        (lambda: gen1("gen1_dimmer"), "light_0", 1),
        (lambda: gen1("gen1_dimmer"), "light_0_brightness", 50),
        (lambda: gen2_light(), "light_0_brightness", 50),
        (lambda: gen1("gen1_25roller"), "roller_0_position", 40),
        (lambda: gen1("gen1_25roller"), "roller_0_stop", 1),
        (lambda: with_components(gen2(), cover__0=COVER), "cover_0_position", 40),
        (lambda: with_components(gen2(), cover__0=COVER), "cover_0_open", 1),
    ],
)
def test_every_write_request_is_sent_once_only(routes, point, value):
    async def scenario():
        rig = await started_clean(routes())
        status = rig.device.routes.get("/rpc/Shelly.GetStatus", {})
        if "switch:0" in status:
            status["switch:0"]["output"] = False  # a pulse needs the relay off
        await rig.plugin.write(point, Decimal(value))
        await rig.stop()
        return rig.device

    device = run(scenario)
    assert device.onces == [True]
    assert not any(device.read_onces)  # reads may be sent again


def test_a_sure_refusal_of_a_button_is_a_write_refusal():
    async def scenario():
        rig = await started_clean(gen1("gen1_25roller"))
        rig.device.write_status = 400
        with pytest.raises(WriteRefused) as caught:
            await rig.plugin.write("roller_0_open", Decimal(1))
        await rig.stop()
        return caught.value.code

    assert run(scenario) == "device_rejected"


async def start_write(rig, point, value=1):
    """Start a write as a task and let it run until it waits."""
    task = asyncio.ensure_future(rig.plugin.write(point, Decimal(value)))
    await rig.clock.advance(0)
    return task


def test_a_write_that_hangs_after_sending_raises_timeout_after_ten_seconds():
    async def scenario():
        rig = await started_clean(gen1("gen1_shsw1"))
        rig.device.write_hang = 1
        task = await start_write(rig, "relay_0")
        await rig.clock.advance(9)
        early = task.done()
        await rig.clock.advance(1)
        outcome = await asyncio.gather(task, return_exceptions=True)
        await rig.stop()
        return rig.device, early, outcome[0]

    device, early, outcome = run(scenario)
    assert not early
    assert isinstance(outcome, TimeoutError)
    assert len(device.writes) == 1
    assert not device.lock.locked()


@pytest.mark.parametrize("where", ["transaction busy", "mac check hangs", "state read hangs"])
def test_a_write_that_never_got_out_is_refused_at_the_deadline(where):
    async def scenario():
        rig = await started_clean(gen1("gen1_shsw1"))
        point = "relay_0"
        if where == "transaction busy":
            await rig.device.lock.acquire()
        elif where == "mac check hangs":
            rig.device.read_hang = "/shelly"
        else:
            rig.device.read_hang = "/status"
            point = "relay_0_pulse"
        task = await start_write(rig, point)
        await rig.clock.advance(9)
        early = task.done()
        await rig.clock.advance(1)
        outcome = await asyncio.gather(task, return_exceptions=True)
        if where == "transaction busy":
            rig.device.lock.release()
        await rig.stop()
        return rig.device, early, outcome[0]

    device, early, outcome = run(scenario)
    assert not early
    assert isinstance(outcome, WriteRefused) and outcome.code == "write_deadline"
    assert device.writes == []


def test_nothing_runs_on_after_the_deadline():
    async def scenario():
        rig = await started_clean(gen1("gen1_shsw1"))
        rig.device.write_hang = 1
        task = await start_write(rig, "relay_0")
        await rig.clock.advance(10)
        await asyncio.gather(task, return_exceptions=True)
        seen = list(rig.device.sequence)
        await rig.clock.advance(60)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        after = list(rig.device.sequence), list(rig.device.writes)
        await rig.stop()
        return rig.device, seen, after

    device, seen, (sequence, writes_) = run(scenario)
    assert sequence == seen  # nothing was requested after the deadline
    assert len(writes_) == 1
    assert not device.lock.locked()


def test_a_work_cut_off_without_the_deadline_is_a_communication_error():
    async def scenario():
        rig = await started_clean(gen1("gen1_shsw1"))

        async def cut_off(point, value, attempt):
            raise asyncio.CancelledError

        rig.plugin._write = cut_off
        with pytest.raises(CommunicationError) as caught:
            await rig.plugin.write("relay_0", Decimal(1))
        await rig.stop()
        return caught.value

    error = run(scenario)
    assert not isinstance(error, WriteRefused) and error.code == "connection_closed"


def test_a_cancelled_caller_cancels_the_work_and_frees_the_transaction():
    async def scenario():
        rig = await started_clean(gen1("gen1_shsw1"))
        rig.device.read_hang = "/shelly"
        task = await start_write(rig, "relay_0")
        locked = rig.device.lock.locked()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        await rig.stop()
        return rig.device, locked, task.cancelled()

    device, locked, cancelled = run(scenario)
    assert locked and cancelled
    assert not device.lock.locked()
