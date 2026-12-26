"""The automations inside the platform: the adapters on a simulated Shelly, and the app."""

import asyncio
import re
from datetime import time
from zoneinfo import ZoneInfo

from control_fixtures import version
from shelly_fixtures import gen1
from test_app import RecordingPlatform, run_app
from test_app_control import OPEN, configure, plugins_with_writer
from test_app_control_shelly import UID, shelly_env

from confluxius.automation_adapters import CommandSubmitter, OutputResolver, StateReadings
from confluxius.core.automation import AutomationEngine
from confluxius.core.automation_rules import OutputAction, Rule, TimeTrigger
from confluxius.core.commands import Origin

ZONE = ZoneInfo("Europe/Berlin")


def go(tmp_path, scenario):
    return asyncio.run(scenario(tmp_path))


def rule_at(clock, *, do="off", rule_id="r"):
    """A rule that fires one minute from now (local time of the fake clock)."""
    at = (clock.utc_now().astimezone(ZONE).replace(second=0, microsecond=0)).time()
    minute = (at.hour * 60 + at.minute + 1) % 1440
    return Rule(
        id=rule_id,
        name=rule_id,
        enabled=True,
        min_interval_seconds=60,
        triggers=(TimeTrigger(time(minute // 60, minute % 60), frozenset()),),
        condition=None,
        actions=(OutputAction(UID, "relay_0", do, None),),
    )


def engine_of(env):
    return AutomationEngine(
        clock=env.clock,
        bus=env.bus,
        readings=StateReadings(env.states, env.registry),
        resolver=OutputResolver(env.registry, env.host.facts),
        submitter=CommandSubmitter(env.manager),
        calendar=lambda: None,
        zone=lambda: ZONE,
        control_active=lambda: env.control.active,
        night=lambda: None,
    )


async def run_engine(env, *rules):
    engine = engine_of(env)
    engine.load(rules)
    task = asyncio.create_task(engine.run())
    await env.clock.advance(0)
    return engine, task


async def commands_of(env):
    from command_fixtures import all_rows

    return [(r.entity_id, r.origin, r.state, r.reason, r.key) for r in await all_rows(env.db)]


def test_a_rule_switches_the_simulated_relay_as_origin_automation(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_shsw1")) as env:
            engine, task = await run_engine(env, rule_at(env.clock, do="on"))
            try:
                await env.clock.advance(61)
                await env.clock.advance(1)
                return await commands_of(env), engine.status()[0]
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    rows, status = go(tmp_path, scenario)
    assert [r[1] for r in rows] == [Origin.AUTOMATION]
    assert re.fullmatch(r"auto:r:[0-9a-f]{8}-1:1", rows[0][4])
    assert status.result == "ok"


def test_automation_is_off_when_control_is_off(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_shsw1"), active=False) as env:
            engine, task = await run_engine(env, rule_at(env.clock))
            try:
                await env.clock.advance(62)
                return await commands_of(env), engine.status()[0]
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    rows, status = go(tmp_path, scenario)
    assert rows == []
    assert (status.result, status.reason) == ("skipped", "control_off")


def test_output_with_confirmation_is_not_switched_by_a_rule(tmp_path):
    async def scenario(path):
        async with shelly_env(path, gen1("gen1_shsw1")) as env:
            for key in list(env.control.settings()):
                setting = env.control.setting(key)
                env.control.apply_version(_with_confirm(env, key, setting))
            _engine, task = await run_engine(env, rule_at(env.clock))
            try:
                await env.clock.advance(62)
                return await commands_of(env)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    rows = go(tmp_path, scenario)
    assert [(r[1], r[2], r[3]) for r in rows] == [
        (Origin.AUTOMATION, "rejected", "confirmation_required")
    ]


def _with_confirm(env, key, setting):
    _instance, device_key, output = key
    content = version(True, {key: setting.attached or "other"})
    content["integrations"][0]["devices"][device_key]["outputs"][output]["confirm"] = True
    return content


def test_rules_from_the_file_do_not_stop_the_start_and_a_new_version_replaces_them(tmp_path):
    rules = (
        "automations:\n"
        "  - id: weg\n    name: Weg\n    trigger: [{time: {at: '22:00'}}]\n"
        "    action: [{output: {device: 'gone:x', output: relay_0, do: 'off'}}]\n"
    )

    async def scenario(app, _entity):
        before = [(s.id, s.incomplete) for s in app.automation.status()]
        app.automation_rules_from_yaml = False  # as if the section came from a version
        app._apply_automations(
            {
                "automations": [
                    {
                        "id": "neu",
                        "name": "Neu",
                        "trigger": [{"time": {"at": "07:00"}}],
                        "action": [{"output": {"device": "gone:x", "output": "o", "do": "on"}}],
                    }
                ]
            }
        )
        return before, [s.id for s in app.automation.status()]

    out = _run_with_rules(tmp_path, rules, scenario)
    before, after = out["result"]
    assert before == [("weg", ("output_unknown",))]
    assert after == ["neu"]


def test_the_engine_follows_the_time_watch_of_the_app(tmp_path):
    async def scenario(app, _entity):
        return app.automation._time is app.time_watch, app.automation._time_changed in (
            app.time_watch._callbacks
        )

    assert _run_with_rules(tmp_path, "", scenario)["result"] == (True, True)


def test_the_section_in_the_file_wins_over_a_version(tmp_path):
    rules = (
        "automations:\n"
        "  - id: datei\n    name: Datei\n    trigger: [{time: {at: '22:00'}}]\n"
        "    action: [{output: {device: 'gone:x', output: relay_0, do: 'off'}}]\n"
    )

    async def scenario(app, _entity):
        flag = app.automation_rules_from_yaml
        app._apply_automations({"automations": []})
        return flag, [s.id for s in app.automation.status()]

    out = _run_with_rules(tmp_path, rules, scenario)
    assert out["result"] == (True, ["datei"])


def _run_with_rules(tmp_path, rules, scenario):
    from test_app_control import charge_limit, forget_writer_modules

    forget_writer_modules()
    platform = RecordingPlatform(tmp_path)
    configure(platform, plugins_with_writer(tmp_path), OPEN)
    path = platform.config_dir / "confluxius.yaml"
    path.write_text(path.read_text(encoding="utf-8") + rules, encoding="utf-8")
    out = {}

    async def during(app):
        entity = await charge_limit(app)
        out["result"] = await scenario(app, entity)

    try:
        _app, code, _events, _logs = run_app(platform, during)
    finally:
        forget_writer_modules()
    assert code == 0
    return out


def test_a_rule_saved_through_the_service_replaces_the_running_rules(tmp_path):
    async def scenario(app, _entity):
        service = app._automation_service()
        first = await service.listing()
        saved = await service.put(
            {
                "id": "neu",
                "name": "Neu",
                "trigger": [{"time": {"at": "07:00"}}],
                "action": [{"output": {"device": "gone:x", "output": "o", "do": "on"}}],
            },
            first["revision"],
        )
        return saved.ok, [s.id for s in app.automation.status()], (await service.listing())["items"]

    ok, running, items = _run_with_rules(tmp_path, "", scenario)["result"]
    assert ok is True
    assert running == ["neu"]
    assert [item["rule"]["id"] for item in items] == ["neu"]
