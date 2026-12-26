"""The whole control path with the real Shelly plugin against a simulated Shelly (phase 8b2)."""

import asyncio
from contextlib import asynccontextmanager
from decimal import Decimal
from pathlib import Path

from command_fixtures import all_rows, open_db, settings, stamp, until
from control_fixtures import version
from shelly_fixtures import MAC, FakeDevice, gen1, gen2, install_writes, load, with_components
from test_host_scheduling import FakeScheduler

from confluxius.commands import CommandManager, NoWritePoints
from confluxius.control import HostExecutor, HostWritePoints, StateBridge, StateReader
from confluxius.core.bus import EventBus
from confluxius.core.catalog import default_catalog
from confluxius.core.clock import FakeClock
from confluxius.core.commands import CommandState as S
from confluxius.core.commands import Origin
from confluxius.core.outputs import ControlState
from confluxius.core.registry import Registry, device_uid
from confluxius.core.sources import SourceSelector
from confluxius.core.state import StateManager
from confluxius.integrations.shelly.plugin import ShellyIntegration
from confluxius.plugin_api import EntityType, OutputKind
from confluxius.plugin_api.manifest import PLATFORMS, Manifest
from confluxius.plugins.discovery import Candidate
from confluxius.plugins.host import PluginHost
from confluxius.plugins.instances import HostSettings, InstanceConfig
from confluxius.storage.commands import NewCommand, insert_command, set_state

UID = device_uid("shelly", MAC)


class Env:
    def __init__(self, **parts):
        self.__dict__.update(parts)

    def entity(self, point):
        for record in self.registry.entities(UID):
            if record.description.point == point:
                return record.entity_id
        raise AssertionError(f"no entity {point}")

    async def submit(self, point, value):
        return await self.manager.submit(
            entity_id=self.entity(point), setpoint=Decimal(value), origin=Origin.USER
        )

    def release(self, attached="other", *, active=True):
        """Allow every output the device has now, all with the same `attached`."""
        points = self.host.facts.write_points(UID).values()
        self.control.apply_version(
            version(active, {("s1", MAC, point.output): attached for point in points})
        )

    def present_outputs(self, instance_id, device_key):
        """The outputs the last discovery showed, as the app remembers them."""
        found = [outs for key, outs in self.reports if key == (instance_id, device_key)]
        return found[-1] if found else None

    async def events(self, command_id):
        return await self.db.call(
            lambda conn: [
                tuple(row)
                for row in conn.execute(
                    "SELECT state, reason FROM command_events WHERE command_id = ? ORDER BY id",
                    (command_id,),
                )
            ]
        )


@asynccontextmanager
async def shelly_env(
    path: Path, routes, *, active=True, released=True, arrives=True, seed=None, **overrides
):
    """Host with the real Shelly plugin on a simulated device, the command manager with the real
    source and executor and the state bridge, on one fake clock. `seed(conn, at)` may put
    commands into the log before the manager starts."""
    clock = FakeClock()
    bus = EventBus()
    reports = []  # what the host tells the app after each discovery: ((instance, key), outputs)
    registry = Registry(default_catalog())
    selector = SourceSelector(clock, bus, hold_seconds=60)
    states = StateManager(clock, bus, observer=selector.observe)
    device = FakeDevice(routes, clock)
    install_writes(device, roller_arrives=arrives)
    host = PluginHost(
        clock=clock,
        bus=bus,
        registry=registry,
        states=states,
        sources=selector,
        settings=HostSettings(default_interval=12.0),
        scheduler=FakeScheduler(),
        on_outputs=lambda instance, key, outputs: reports.append(((instance, key), outputs)),
    )
    manifest = Manifest(
        id="shelly",
        version="1.0.0",
        kind="device",
        entry="plugin:X",
        api=">=0.33,<0.34",
        platforms=PLATFORMS,
    )
    candidate = Candidate(
        directory=Path("."),
        manifest=manifest,
        problems=[],
        warnings=[],
        plugin_class=ShellyIntegration,
    )
    config = InstanceConfig(
        id="s1",
        plugin="shelly",
        enabled=True,
        settings={},
        path=("integrations", 0),
        connection=device,
        profile=None,
        variant=None,
    )
    host.prepare([candidate], [config])
    conf = settings(device_min_interval_seconds=0, **overrides)
    control = ControlState(active=active)
    db = await open_db(path)
    if seed is not None:
        await db.call(lambda conn: seed(conn, stamp(-60, clock)))
    manager = CommandManager(
        database=db, clock=clock, settings=conf, targets=NoWritePoints(), executor=None
    )
    await manager.start()
    manager.connect(
        HostWritePoints(registry, host.facts, control),
        HostExecutor(registry, host.facts, control),
        current_value=StateReader(states, registry, clock.utc_now()),
        control_status=control.summary,
    )
    host_task = asyncio.create_task(host.run())
    bridge = asyncio.create_task(StateBridge(bus, registry, manager).run())
    try:
        await clock.advance(0)
        await until(
            lambda: host.facts.writer(UID) is not None and bool(host.facts.write_points(UID))
        )
        env = Env(
            control=control,
            bus=bus,
            reports=reports,
            clock=clock,
            registry=registry,
            states=states,
            host=host,
            manager=manager,
            db=db,
            device=device,
        )
        if released:  # the outputs are known only now
            env.release(active=active)
        yield env
    finally:
        bridge.cancel()
        await manager.stop()
        await host.stop(clock.monotonic() + 5)
        host_task.cancel()
        await asyncio.gather(host_task, bridge, return_exceptions=True)
        await db.close()


def go(tmp_path, scenario):
    return asyncio.run(scenario(tmp_path))


def test_the_built_profile_exposes_its_write_points_to_the_host(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_shsw1")) as env:
            return list(env.host.facts.write_points(UID))

    assert go(tmp_path, scenario) == ["relay_0", "relay_0_pulse"]


def test_default_configuration_never_sends_a_write_to_the_shelly(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_shsw1"), active=False, released=False) as env:
            sub = await env.submit("relay_0", 1)
            return sub, env.device.writes

    sub, writes_ = go(tmp_path, scenario)
    assert (sub.state, sub.reason) == (S.REJECTED, "control_off")
    assert writes_ == []


def test_active_without_a_released_device_never_writes(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_shsw1"), released=False) as env:
            sub = await env.submit("relay_0", 1)
            return sub, env.device.writes

    sub, writes_ = go(tmp_path, scenario)
    assert (sub.state, sub.reason) == (S.REJECTED, "output_not_released")
    assert writes_ == []


def test_a_door_switch_refuses_on_but_takes_off(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_shsw1")) as env:
            assert env.host.facts.write_points(UID)["relay_0"].kind is OutputKind.SWITCH
            env.release("door")
            on = await env.submit("relay_0", 1)
            after_on = list(env.device.writes)
            off = await env.submit("relay_0", 0)
            record = await env.manager.wait(off.id, 5)
            return on, after_on, record, env.device.writes

    on, after_on, record, writes_ = go(tmp_path, scenario)
    assert (on.state, on.reason) == (S.REJECTED, "on_not_allowed")
    assert after_on == []
    assert record.state is S.CONFIRMED
    assert writes_ == [("/relay/0", {"turn": "off"})]


LIGHT_ROUTES = {
    "/shelly": load("gen2_light_shelly"),
    "/rpc/Shelly.GetConfig": load("gen2_light_config"),
    "/rpc/Shelly.GetStatus": load("gen2_light_status"),
}


def test_a_light_with_a_door_attached_refuses_on_but_takes_off(tmp_path):
    """The on/off of a light is guarded like a switch."""

    async def scenario(path):
        async with shelly_env(path, LIGHT_ROUTES) as env:
            assert env.host.facts.write_points(UID)["light_0"].kind is OutputKind.LIGHT
            env.release("door")
            on = await env.submit("light_0", 1)
            after_on = list(env.device.writes)
            off = await env.submit("light_0", 0)
            off_record = await env.manager.wait(off.id, 5)
            return on, after_on, off_record

    on, after_on, off_record = go(tmp_path, scenario)
    assert (on.state, on.reason) == (S.REJECTED, "on_not_allowed")
    assert after_on == []
    assert off_record.state is S.CONFIRMED


def test_the_brightness_of_a_light_with_a_door_attached_is_not_blocked(tmp_path):
    async def scenario(path):
        async with shelly_env(path, LIGHT_ROUTES) as env:
            env.release("door")
            sub = await env.submit("light_0_brightness", 70)
            return await env.manager.wait(sub.id, 5)

    assert go(tmp_path, scenario).state is S.CONFIRMED


def test_attached_changed_to_door_stops_a_queued_on(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_shsw1")) as env:
            sub = await env.submit("relay_0", 1)  # accepted; the worker has not run yet
            assert sub.state is S.QUEUED
            env.release("door")
            record = await env.manager.wait(sub.id, 5)
            return record, await env.events(sub.id), env.device.writes

    record, events, writes_ = go(tmp_path, scenario)
    assert (record.state, record.reason) == (S.FAILED, "on_not_allowed")
    assert "sent" not in [state for state, _ in events]
    assert writes_ == []


def test_attached_changed_to_door_while_sent_is_being_stored_is_not_written(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_shsw1")) as env:
            persist = env.manager._persist

            async def then_door(command_id, state, **kwargs):
                stored = await persist(command_id, state, **kwargs)
                if state is S.SENT:
                    env.release("door")
                return stored

            env.manager._persist = then_door
            sub = await env.submit("relay_0", 1)
            return await env.manager.wait(sub.id, 5), env.device.writes

    record, writes_ = go(tmp_path, scenario)
    assert (record.state, record.reason) == (S.FAILED, "on_not_allowed")
    assert writes_ == []


def test_a_released_switch_is_written_and_confirmed_end_to_end(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_shsw1")) as env:
            sub = await env.submit("relay_0", 1)
            record = await env.manager.wait(sub.id, 5)
            return record, env.device.writes

    record, writes_ = go(tmp_path, scenario)
    assert (record.state, record.readback) == (S.CONFIRMED, Decimal(1))
    assert writes_ == [("/relay/0", {"turn": "on"})]


def test_a_released_gen2_light_is_written_and_confirmed(tmp_path):
    routes = {
        "/shelly": load("gen2_light_shelly"),
        "/rpc/Shelly.GetConfig": load("gen2_light_config"),
        "/rpc/Shelly.GetStatus": load("gen2_light_status"),
    }

    async def scenario(path):
        async with shelly_env(path, routes) as env:
            sub = await env.submit("light_0_brightness", 70)
            return await env.manager.wait(sub.id, 5), env.device.writes

    record, writes_ = go(tmp_path, scenario)
    assert (record.state, record.readback) == (S.CONFIRMED, Decimal(70))
    assert writes_ == [("/rpc/Light.Set", {"id": "0", "brightness": "70"})]


def test_a_released_roller_goes_pending_then_confirmed_by_the_cyclic_read(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_25roller"), arrives=False) as env:
            sub = await env.submit("roller_0_position", 40)
            await until(lambda: env.manager.status()["states"].get("pending_confirmation") == 1)
            pending = (await env.manager.get(sub.id)).state
            env.device.arrive()  # the roller reaches its position ...
            uid = env.registry.entity_by_id(env.entity("roller_0_position")).uid
            env.states.update(uid, Decimal(40))  # ... and the next cyclic read reports it
            await until(lambda: env.manager.status()["states"].get("confirmed") == 1)
            return pending, (await env.manager.get(sub.id)).state

    assert go(tmp_path, scenario) == (S.PENDING_CONFIRMATION, S.CONFIRMED)


def seed_unknown(conn, at):
    command_id = insert_command(
        conn,
        NewCommand(
            key="k",
            entity_id="switch.aabbccddeeff_relay_0",
            integration="shelly",
            device_key=MAC,
            point="relay_0",
            setpoint="1",
            origin="user",
            created_at=at,
            state=S.QUEUED,
            at=at,
        ),
    )
    set_state(conn, command_id, S.SENT, at=at, sent_at=at)


def test_unknown_command_from_an_earlier_run_is_reconciled_after_start(tmp_path):
    async def scenario(path):
        routes = gen1("gen1_shsw1")
        routes["/status"]["relays"][0]["ison"] = True
        async with shelly_env(path, routes, seed=seed_unknown) as env:
            before = env.manager.status()["unknown"]
            uid = env.registry.entity_by_id(env.entity("relay_0")).uid
            env.states.update(uid, Decimal(1))  # the first cyclic read of the new run
            done = await env.manager.reconcile()
            rows = await all_rows(env.db)
            return before, done, rows[0], env.manager.status()["unknown"], env.device.writes

    before, done, row, after, writes_ = go(tmp_path, scenario)
    assert (before, done, after) == (1, 1, 0)
    assert (row.state, row.reconciled) == ("unknown", 1)
    assert writes_ == []  # reconciling never writes


def test_a_stop_behind_a_hanging_write_goes_out_after_ten_seconds(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_25roller")) as env:
            env.device.write_hang = 1  # the position command hangs at the device
            position = await env.submit("roller_0_position", 40)
            await until(lambda: len(env.device.write_times) == 1)
            stop = await env.submit("roller_0_stop", 1)
            await env.clock.advance(10)
            await until(lambda: env.manager.status()["states"].get("confirmed") == 1)
            first = await env.manager.get(position.id)
            second = await env.manager.get(stop.id)
            return first, second, env.device.write_times

    first, second, times = go(tmp_path, scenario)
    assert (first.state, first.reason) == (S.UNCONFIRMED, "timeout")
    assert second.state == S.CONFIRMED
    assert len(times) == 2 and times[1] - times[0] < 10.5


def test_the_host_sees_grouped_outputs(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_shsw1")) as env:
            switch = {p.output for p in env.host.facts.write_points(UID).values()}
        async with shelly_env(path, gen1("gen1_25roller")) as env:
            roller = {p.output for p in env.host.facts.write_points(UID).values()}
        return switch, roller

    assert go(tmp_path, scenario) == ({"relay_0"}, {"roller_0"})


def test_a_released_pulse_is_confirmed_without_a_readback(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_shsw1")) as env:
            sub = await env.submit("relay_0_pulse", 1)
            record = await env.manager.wait(sub.id, 5)
            return record, env.device.writes, env.device.sequence, env.device.onces

    record, writes_, sequence, onces = go(tmp_path, scenario)
    assert record.state is S.CONFIRMED
    assert len(writes_) == 1 and writes_[0][0] == "/relay/0" and onces == [True]
    assert sequence[-1] == "/relay/0"  # nothing was read after the write
    assert "/status" in sequence[:-1]  # the state before the pulse was read in the transaction


def test_a_pulse_while_the_relay_is_on_fails_with_relay_on(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_shsw1")) as env:
            first = await env.submit("relay_0_pulse", 1)
            await env.manager.wait(first.id, 5)  # the fake relay now holds the pulse
            await env.clock.advance(5)
            second = await env.submit("relay_0_pulse", 1)
            return await env.manager.wait(second.id, 5), env.device.writes

    record, writes_ = go(tmp_path, scenario)
    assert (record.state, record.reason) == (S.FAILED, "relay_on")
    assert len(writes_) == 1


def test_a_door_relay_takes_pulse_and_off_but_not_on(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_shsw1")) as env:
            env.release("door")
            on = await env.submit("relay_0", 1)
            off = await env.submit("relay_0", 0)
            off_record = await env.manager.wait(off.id, 5)
            await env.clock.advance(5)
            pulse = await env.submit("relay_0_pulse", 1)
            return on, off_record, await env.manager.wait(pulse.id, 5)

    on, off_record, pulse_record = go(tmp_path, scenario)
    assert (on.state, on.reason) == (S.REJECTED, "on_not_allowed")
    assert off_record.state is S.CONFIRMED
    assert pulse_record.state is S.CONFIRMED


def test_off_then_pulse_waits_five_seconds(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_shsw1")) as env:
            off = await env.submit("relay_0", 0)
            await env.manager.wait(off.id, 5)
            return await env.submit("relay_0_pulse", 1)

    sub = go(tmp_path, scenario)
    assert (sub.state, sub.reason, sub.retry_after) == (S.REJECTED, "too_soon", 5)


def test_up_then_down_waits_ten_seconds_and_stop_never_waits(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_25roller")) as env:
            up = await env.submit("roller_0_open", 1)
            up_record = await env.manager.wait(up.id, 5)
            down = await env.submit("roller_0_close", 1)
            stop = await env.submit("roller_0_stop", 1)
            return up_record, down, await env.manager.wait(stop.id, 5)

    up_record, down, stop_record = go(tmp_path, scenario)
    assert up_record.state is S.CONFIRMED
    assert (down.state, down.reason, down.retry_after) == (S.REJECTED, "too_soon", 10)
    assert stop_record.state is S.CONFIRMED


def test_an_uncalibrated_gen2_cover_is_operated_with_its_buttons(tmp_path):
    routes = with_components(gen2(), cover__0={"id": 0, "state": "stopped", "pos_control": False})

    async def scenario(path):
        async with shelly_env(path, routes) as env:
            points = set(env.host.facts.write_points(UID))
            records = []
            for point in ("cover_0_open", "cover_0_close", "cover_0_stop"):
                sub = await env.submit(point, 1)
                records.append(await env.manager.wait(sub.id, 5))
                await env.clock.advance(10)
            return points, records, env.device.writes

    points, records, writes_ = go(tmp_path, scenario)
    assert "cover_0_position" not in points
    assert {"cover_0_open", "cover_0_close", "cover_0_stop"} <= points
    assert [r.state for r in records] == [S.CONFIRMED] * 3
    assert [w[0] for w in writes_ if "Cover" in w[0]] == [
        "/rpc/Cover.Open",
        "/rpc/Cover.Close",
        "/rpc/Cover.Stop",
    ]


def test_a_calibration_change_keeps_the_release_of_the_roller(tmp_path):
    roller_id = ("s1", MAC, "roller_0")
    buttons = {"roller_0_open", "roller_0_close", "roller_0_stop"}

    async def scenario(path):
        async with shelly_env(path, gen1("gen1_25roller")) as env:
            roller = env.device.routes["/status"]["rollers"][0]

            async def discovered(positioning):
                roller["positioning"] = positioning
                seen = len(env.reports)
                await env.clock.advance(86_400)  # the daily discovery
                await until(lambda: len(env.reports) > seen)
                # the withdrawal path of the app, with what the host just reported
                withdrawn = env.control.withdraw_absent(env.present_outputs)
                points = env.host.facts.write_points(UID)
                return (
                    withdrawn,
                    env.present_outputs("s1", MAC),
                    {p.output for p in points.values()},
                    set(points),
                    env.control.allows(roller_id, OutputKind.ROLLER),
                )

            plain = await discovered(False)
            calibrated = await discovered(True)
            sub = await env.submit("roller_0_position", 40)
            return plain, calibrated, await env.manager.wait(sub.id, 5)

    plain, calibrated, record = go(tmp_path, scenario)
    for withdrawn, present, outputs, points, allowed in (plain, calibrated):
        assert withdrawn == set() and present == {"roller_0"}
        assert outputs == {"roller_0"} and buttons <= points and allowed
    assert "roller_0_position" not in plain[3] and "roller_0_position" in calibrated[3]
    assert record.state is S.CONFIRMED


def test_buttons_of_the_shelly_are_no_values(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_25roller")) as env:
            buttons = [
                r
                for r in env.registry.entities(UID)
                if r.description.entity_type is EntityType.BUTTON
            ]
            states = [env.states.get(r.uid) for r in buttons]
            return len(buttons), states, env.host.facts.display_of(UID).available, buttons

    count, states, available, buttons = go(tmp_path, scenario)
    assert count == 3 and states == [None] * 3
    assert available  # the device has values to show, only no buttons among them
    assert not {r.description.point for r in buttons} & set(available)
