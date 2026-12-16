"""The Growatt plugin reads the measurements in every cycle and the power limit once a minute: a
setting that changes rarely must not lengthen the cycle on a shared RS485 bus."""

import asyncio
from types import SimpleNamespace

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.integrations.growatt.plugin import SETTING_INTERVAL_SECONDS, Growatt
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.profiles import load_profile

PROFILES = BUILTIN_ROOT / "growatt" / "profiles"


def groups(profile_key, interval=10):
    profile, problems = load_profile(
        PROFILES / f"{profile_key}.yaml", default_catalog(), allow_unverified=True
    )
    assert problems == []
    plugin = Growatt()
    plugin.context = SimpleNamespace(
        instance_id="dach",
        profile=profile,
        variant=profile.variants["modbus"],
        settings={"interval_seconds": interval},
    )
    return {group.name: group for group in asyncio.run(plugin.discover()).read_groups}


@pytest.mark.parametrize("profile_key", ["legacy_v305", "mic_min_tl_x"])
def test_the_power_limit_is_read_once_a_minute_apart_from_the_measurements(profile_key):
    found = groups(profile_key)
    assert set(found) == {"main", "settings"}
    assert "active_power_rate" not in found["main"].points
    assert found["main"].interval_seconds == 10
    assert found["settings"].points == ("active_power_rate",)
    assert found["settings"].interval_seconds == SETTING_INTERVAL_SECONDS == 60


def test_a_slow_cycle_reads_the_setting_no_more_often_than_the_measurements():
    found = groups("legacy_v305", interval=600)
    assert found["settings"].interval_seconds == 600


def test_a_profile_without_write_points_has_only_the_main_group():
    assert set(groups("tl3_x")) == {"main"}
