"""The profile of the Daly Smart BMS: all 32 cells in one profile, the offsets of the document,
read only; the plugin reports only as many cells as the BMS is set up for, or as were typed in."""

import asyncio
import contextlib
import json
import logging
from types import SimpleNamespace

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.integrations.daly_bms.plugin import DalyBms, cells_from
from confluxius.plugin_api import CommunicationError
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.profiles import load_profile

FOLDER = BUILTIN_ROOT / "daly_bms"
MAX_CELLS = 32
# point -> (data ID, offset, decode type) of the document
LAYOUT = {
    "voltage": ("90", 0, "u16"),
    "current": ("90", 4, "u16"),
    "soc": ("90", 6, "u16"),
    "cell_voltage_max": ("91", 0, "u16"),
    "cell_voltage_max_no": ("91", 2, "u8"),
    "cell_voltage_min": ("91", 3, "u16"),
    "cell_voltage_min_no": ("91", 5, "u8"),
    "temperature_max": ("92", 0, "u8"),
    "temperature_min": ("92", 2, "u8"),
    "state": ("93", 0, "u8"),
    "charge_mos": ("93", 1, "u8"),
    "discharge_mos": ("93", 2, "u8"),
    "cycles": ("93", 3, "u8"),
    "capacity_remaining": ("93", 4, "u32"),
    "cell_count": ("94", 0, "u8"),
    "sensor_count": ("94", 1, "u8"),
    "charger_connected": ("94", 2, "u8"),
    "load_connected": ("94", 3, "u8"),
    "alarms_voltage": ("98", 0, "u8"),
    "alarms_temperature": ("98", 1, "u8"),
    "alarms_current_soc": ("98", 2, "u8"),
    "alarms_difference": ("98", 3, "u8"),
    "faults_mos": ("98", 4, "u8"),
    "faults_electronics": ("98", 5, "u8"),
    "faults_protection": ("98", 6, "u8"),
    "fault_code": ("98", 7, "u8"),
}


def load():
    profile, problems = load_profile(
        FOLDER / "profiles" / "bms.yaml", default_catalog(), allow_unverified=True
    )
    assert problems == []
    return profile


class Client:
    """The adapter's client: the answer to data ID 94, or an error."""

    def __init__(self, answer):
        self.answer = answer
        self.asked = []

    async def query(self, command, frames=1, partial=False):
        self.asked.append(command)
        if isinstance(self.answer, Exception):
            raise self.answer
        return [self.answer]


class Context(SimpleNamespace):
    """What the plugin sees of the platform: the hand-overs and the warnings are recorded."""

    def __init__(self, settings, answer, variant="serial"):
        profile = load()
        super().__init__(
            instance_id="akku",
            settings=settings,
            profile=profile,
            variant=profile.variants[variant],
            log=logging.getLogger("test.daly"),
        )
        self.client = Client(answer)
        self.handed = []

    def connection(self):
        client = self.client

        class Connection:
            @contextlib.asynccontextmanager
            async def transaction(self, priority=None, **_):
                yield client

        return Connection()

    def use_profile(self, discovery, profile, variant):
        self.handed.append((discovery, variant))
        return "uid"


def bms_says(cells):
    """The eight bytes of data ID 94 for a BMS set up for `cells` cells (2 sensors)."""
    return bytes((cells, 2, 0, 1)) + bytes(4)


def learn(answer, typed=None, rounds=1):
    """The plugin asks the BMS `rounds` times; the context afterwards."""
    settings = {"interval_seconds": 10} | ({} if typed is None else {"cells": typed})
    context = Context(settings, answer)
    plugin = DalyBms()

    async def scenario():
        await plugin.setup(context)
        if typed is not None:
            plugin._hand_over(typed)  # what run() does first
        for _ in range(rounds):
            await plugin._learn()

    asyncio.run(scenario())
    return context, plugin


def discover(cells):
    """The device as handed over for a BMS set up for `cells` cells."""
    context, _ = learn(bms_says(cells))
    ((found, variant),) = context.handed
    assert variant == "serial"
    return found


def cell_points(names):
    return sorted(
        (name for name in names if name.startswith("cell_") and name[5:].isdigit()),
        key=lambda name: int(name[5:]),
    )


def test_there_is_one_profile_only():
    assert [path.stem for path in (FOLDER / "profiles").glob("*.yaml")] == ["bms"]


def test_the_profile_has_all_32_cells():
    profile = load()
    assert cell_points(profile.points) == [f"cell_{n}" for n in range(1, MAX_CELLS + 1)]


@pytest.mark.parametrize("variant", ["serial", "tcp"])
def test_the_points_are_at_the_offsets_of_the_document(variant):
    profile = load()
    points = profile.variants[variant].points
    assert profile.variants[variant].addressing == "offset"
    for name, (command, offset, kind) in LAYOUT.items():
        assert (points[name]["command"], points[name]["offset"]) == (command, offset), name
        assert profile.points[name].stages["decode"]["type"] == kind, name
    # three cells in a frame, two bytes each, one row over all frames
    for cell in range(1, MAX_CELLS + 1):
        address = points[f"cell_{cell}"]
        assert (address["command"], address["offset"]) == ("95", 2 * (cell - 1))


def test_the_line_is_9600_8n1_without_a_setting_to_change_it():
    defaults = load().variants["serial"].setup.defaults
    assert defaults == {"baudrate": 9600, "bytesize": 8, "parity": "N", "stopbits": 1}


def test_the_profile_only_reads_and_is_unverified():
    profile = load()
    assert profile.write_points() == {}
    assert profile.verification.value == "unverified"


def test_the_power_is_the_voltage_times_the_current():
    point = load().points["power"]
    assert point.stages["formula"]["expr"] == "voltage * current"
    assert point.entity.sign_convention == "positive_charge"


def test_the_cycles_are_no_counter_because_the_byte_wraps_at_255():
    assert load().points["cycles"].entity.value_behavior == "measurement"


@pytest.mark.parametrize("cells", [3, 4, 16, 24, 32])
def test_only_the_cells_of_the_pack_are_entities_and_are_read(cells):
    found = discover(cells)
    wanted = [f"cell_{n}" for n in range(1, cells + 1)]
    assert cell_points(entity.point for entity in found.entities) == wanted
    assert cell_points(found.read_groups[0].points) == wanted
    # the rest of the device does not depend on the cells
    assert {"voltage", "soc", "power", "cell_count"} <= set(found.read_groups[0].points)


def test_the_cell_setting_is_a_whole_number_from_3_to_32_that_may_be_left_out():
    field = DalyBms.settings_schema.fields["cells"]
    assert (field.kind, field.minimum, field.maximum, field.required) == ("integer", 3, 32, False)


def test_the_wizard_tests_right_after_the_connection_and_asks_the_form_afterwards():
    assert DalyBms.wizard.steps == ("connection", "test", "form:main", "name")
    assert DalyBms.learns_devices


@pytest.mark.parametrize(
    ("answer", "cells"),
    [
        (bms_says(3), 3),
        (bms_says(16), 16),
        (bms_says(32), 32),
        (bms_says(2), None),
        (bms_says(33), None),
        (bms_says(0), None),
        (b"", None),
    ],
)
def test_the_number_of_cells_is_byte_0_of_data_id_94_from_3_to_32(answer, cells):
    assert cells_from(answer) == cells


def test_without_a_typed_number_the_cells_of_the_bms_are_read(caplog):
    context, plugin = learn(bms_says(8))
    ((found, _),) = context.handed
    assert cell_points(e.point for e in found.entities)[-1] == "cell_8"
    assert context.client.asked == ["94"]
    assert plugin.describe() == {"cells": 8, "cells_bms": 8, "last_error": None}
    assert "daly_" not in caplog.text


def test_a_typed_number_wins_and_a_difference_is_warned_about_once(caplog):
    context, plugin = learn(bms_says(8), typed=4, rounds=3)
    ((found, _),) = context.handed  # handed over once, at the start
    assert cell_points(e.point for e in found.entities)[-1] == "cell_4"
    assert caplog.text.count("daly_cell_count_differs typed=4 bms=8") == 1
    assert plugin.describe()["cells_bms"] == 8


def test_a_number_out_of_range_reads_all_cells_of_the_profile_and_warns(caplog):
    context, _ = learn(bms_says(0), rounds=2)
    ((found, _),) = context.handed
    assert len(cell_points(e.point for e in found.entities)) == MAX_CELLS
    assert caplog.text.count("daly_cell_count_invalid") == 1


def test_a_silent_bms_hands_over_nothing_and_is_warned_about_once_per_streak(caplog):
    context, plugin = learn(CommunicationError("response_timeout"), rounds=3)
    assert context.handed == []
    assert caplog.text.count("daly_cells_unknown response_timeout") == 1
    assert plugin.describe()["last_error"] == "response_timeout"


def test_an_invalid_number_is_warned_about_again_after_a_valid_one(caplog):
    context, plugin = learn(bms_says(0))
    context.client.answer = bms_says(8)
    asyncio.run(plugin._learn())
    context.client.answer = bms_says(0)
    asyncio.run(plugin._learn())
    assert caplog.text.count("daly_cell_count_invalid") == 2


def test_a_difference_is_warned_about_again_after_the_numbers_agreed(caplog):
    context, plugin = learn(bms_says(8), typed=4)
    context.client.answer = bms_says(4)
    asyncio.run(plugin._learn())
    context.client.answer = bms_says(8)
    asyncio.run(plugin._learn())
    assert caplog.text.count("daly_cell_count_differs typed=4 bms=8") == 2


def test_a_change_of_the_bms_hands_the_device_over_again():
    context, plugin = learn(bms_says(8))
    context.client.answer = bms_says(16)
    asyncio.run(plugin._learn())
    assert [len(cell_points(e.point for e in f.entities)) for f, _ in context.handed] == [8, 16]


@pytest.mark.parametrize("language", ["de", "en"])
def test_the_texts_of_the_form_and_every_cell_exist(language):
    texts = json.loads((FOLDER / "locales" / f"{language}.json").read_text(encoding="utf-8"))
    for key in ("settings.cells.label", "settings.cells.help", "form.main.title"):
        assert texts[key], key
    assert all(texts[f"entity.cell_{n}"] for n in range(1, MAX_CELLS + 1))
    assert not [key for key in texts if key.startswith("profile.bms_")]


def test_the_wizard_offers_serial_and_a_uart_bridge_over_the_network():
    attachment = DalyBms.wizard.attachment
    assert attachment.adapter == "daly" and tuple(attachment.kinds) == ("serial", "tcp")
    (mode,) = attachment.tcp_modes
    assert (mode.adapter, mode.serial_bus) == ("daly", True)
