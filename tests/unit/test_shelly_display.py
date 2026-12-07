from __future__ import annotations

import asyncio
import copy
import json
from dataclasses import replace
from pathlib import Path
from typing import Any

from shelly_fixtures import Rig, gen1, gen2, with_components

from confluxius.integrations.shelly.catalog import Built, build, parse_info
from confluxius.integrations.shelly.plugin import ShellyIntegration
from confluxius.plugin_api import EntityType

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "shelly"
SUM = "sum:power"


def _load(name: str) -> dict[str, Any]:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


def _built(prefix: str, third: str, edit: Any = None) -> Built:
    info = parse_info(_load(f"{prefix}_shelly"), _load(f"{prefix}_{third}"))
    status = copy.deepcopy(_load(f"{prefix}_status"))
    if edit is not None:
        edit(status)
    return build(info, status, 10.0)


def _defaults(built: Built) -> tuple[str, ...]:
    entities = built.discovery.entities
    result = ShellyIntegration().display_defaults(entities)
    assert len(result) <= 5
    assert set(result) - {SUM} <= {entity.point for entity in entities}
    return result


def _plug(channels: int, *, measuring: bool = True) -> Built:
    def edit(status: dict[str, Any]) -> None:
        relay = status["relays"][0]
        meter = status["meters"][0]
        status["relays"] = [dict(relay) for _ in range(channels)]
        if measuring:
            status["meters"] = [dict(meter) for _ in range(channels)]
        else:
            status["meters"] = []

    info = replace(
        parse_info(_load("gen1_plugs_shelly"), _load("gen1_plugs_settings")),
        num_meters=channels if measuring else 0,
    )
    status = copy.deepcopy(_load("gen1_plugs_status"))
    edit(status)
    return build(info, status, 10.0)


def test_empty_entities() -> None:
    assert ShellyIntegration().display_defaults([]) == ()


def test_relay_without_measurement() -> None:
    built = _built("gen1_shsw1", "settings")
    assert _defaults(built) == ("relay_0",)


def test_plug_with_measurement() -> None:
    built = _built("gen1_plugs", "settings")
    assert _defaults(built) == ("relay_0", "power_0")


def test_plug_with_four_channels() -> None:
    result = _defaults(_plug(4))
    assert result == ("relay_0", "relay_1", "relay_2", "relay_3", SUM)
    assert not any(token.startswith("power_") for token in result)


def test_two_plug_channels_get_sum() -> None:
    result = _defaults(_plug(2))
    assert result == ("relay_0", "power_0", "relay_1", "power_1", SUM)


def test_roller_calibrated() -> None:
    built = _built("gen1_25roller", "settings")
    assert _defaults(built) == ("roller_0_position", "roller_0_state")


def _discovered(routes: dict[str, Any]) -> tuple[str, ...]:
    async def scenario() -> tuple[str, ...]:
        rig = Rig(routes)
        await rig.start()
        entities = rig.used[0][0].entities
        result = rig.plugin.display_defaults(entities)
        await rig.stop()
        return result

    return asyncio.run(scenario())


def test_roller_uncalibrated_has_only_state() -> None:
    routes = with_components(gen1("gen1_25roller"))
    routes["/status"]["rollers"][0]["positioning"] = False
    assert _discovered(routes) == ("roller_0_state",)


def test_roller_calibrated_after_discovery() -> None:
    assert _discovered(gen1("gen1_25roller")) == ("roller_0_position", "roller_0_state")


def test_gen2_cover_uncalibrated_has_only_state() -> None:
    cover = {"id": 0, "state": "stopped", "current_pos": 10, "pos_control": False}
    result = _discovered(with_components(gen2(), cover__0=cover))
    assert "cover_0_state" in result
    assert "cover_0_position" not in result


def test_gen2_cover_calibrated_after_discovery() -> None:
    cover = {"id": 0, "state": "stopped", "current_pos": 10, "pos_control": True}
    result = _discovered(with_components(gen2(), cover__0=cover))
    assert result[:2] == ("cover_0_position", "cover_0_state")


def test_gen2_switch_with_measurement() -> None:
    built = _built("gen2_plus1pm", "config")
    assert _defaults(built) == ("switch_0", "switch_0_power")


def test_gen2_cover() -> None:
    def edit(status: dict[str, Any]) -> None:
        for key in [k for k in status if k.startswith("switch:")]:
            del status[key]
        status["cover:0"] = {
            "id": 0,
            "state": "stopped",
            "current_pos": 40,
            "pos_control": True,
            "apower": 0.0,
            "voltage": 230.0,
        }

    built = _built("gen2_plus1pm", "config", edit)
    assert _defaults(built) == ("cover_0_position", "cover_0_state")


def test_light_with_brightness() -> None:
    built = _built("gen1_dimmer", "settings")
    result = _defaults(built)
    assert result[:2] == ("light_0", "light_0_brightness")
    assert all(not token.startswith(("roller", "relay")) for token in result)


def test_gen2_light_with_brightness() -> None:
    built = _built("gen2_light", "config")
    result = _defaults(built)
    assert result[:2] == ("light_0", "light_0_brightness")


def test_three_plug_channels_cut_single_powers_first() -> None:
    assert _defaults(_plug(3)) == ("relay_0", "power_0", "relay_1", "relay_2", SUM)


def test_the_default_display_has_no_button() -> None:
    for prefix, third in (
        ("gen1_shsw1", "settings"),
        ("gen1_25roller", "settings"),
        ("gen1_plugs", "settings"),
        ("gen2_plus1pm", "config"),
    ):
        built = _built(prefix, third)
        buttons = {
            entity.point
            for entity in built.discovery.entities
            if entity.entity_type is EntityType.BUTTON
        }
        assert not buttons & set(_defaults(built))
