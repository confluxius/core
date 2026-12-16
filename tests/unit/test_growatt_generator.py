"""The tool that builds Growatt profiles: the reader of the register table, the build from a
selection, and the comparison with the register lists of the community project. The texts here are
our own, in the format of the manufacturer's table; nothing of the document itself."""

from decimal import Decimal
from pathlib import Path

import pytest
import yaml

from confluxius.core.catalog import default_catalog
from confluxius.plugins.profiles import load_profile
from tools.growatt.build_profile import (
    HOLDING_LIST,
    BuildError,
    HoldingRow,
    build_profile,
    load_holding,
)
from tools.growatt.compare_community import community_registers, compare
from tools.growatt.extract_spf import parse_spf_rows, spf_input_section
from tools.growatt.extract_v139 import (
    Row,
    duplicate_addresses,
    input_section,
    parse_register_rows,
)

TABLE = """\
3000.
3001. Ppv H PV total power 0.1W
3002. Ppv L
3003. Vpv1 PV1 voltage 0.1V
3004. Ipv1 PV1 input current 0.1A
3023. Pac H Output power
(high) 0.1W Grid
3024. Pac L
87
3025. Fac Grid frequency 0.01Hz
……
3085. Reserved
3093. Temp1 Inverter temperature 0.1℃
3053. Epv_total H PV energy total 0.1kWh
3054. Epv_total L
"""


def rows():
    return parse_register_rows(TABLE, "input")


def row(address):
    return next(r for r in rows() if r.address == address)


def test_rows_have_address_name_scale_and_unit():
    voltage = row(3003)
    assert (voltage.address, voltage.name, voltage.scale, voltage.unit) == (
        3003,
        "Vpv1",
        Decimal("0.1"),
        "V",
    )
    assert voltage.description == "PV1 voltage 0.1V"
    assert row(3025).scale == Decimal("0.01") and row(3025).unit == "Hz"
    assert (row(3093).unit, row(3053).unit) == ("°C", "kWh")


def test_a_pair_stays_two_rows():
    high, low = row(3001), row(3002)
    assert (high.name, high.unit) == ("Ppv", "W")
    assert (low.name, low.scale, low.unit) == ("Ppv", None, "")
    assert high.description.startswith("H ") and low.description == "L"


def test_continuation_lines_extend_the_description():
    power = row(3023)
    assert power.description == "H Output power (high) 0.1W Grid"
    assert (power.scale, power.unit, power.notes) == (Decimal("0.1"), "W", "Grid")


def test_page_numbers_and_skipped_ranges_are_no_text():
    assert row(3024).description == "L"
    assert "87" not in row(3024).description and "…" not in row(3024).description


def test_a_row_without_a_unit_has_no_scale():
    assert row(3000).name == "" and row(3000).scale is None
    assert row(3085).name == "Reserved" and row(3085).scale is None


LAYOUTS = """\
3026.
Vac1 Three/single phase
grid voltage
0.1V Three/single
phase grid
3027.
Iac1 grid current
0.1A
3030. Pac H Output power 0.1W Output
power3031. Pac L
"""


def test_a_row_may_have_its_address_alone_and_the_rest_on_the_next_lines():
    found = {r.address: r for r in parse_register_rows(LAYOUTS, "input")}
    assert (found[3026].name, found[3026].scale, found[3026].unit) == ("Vac1", Decimal("0.1"), "V")
    assert (found[3027].name, found[3027].scale, found[3027].unit) == ("Iac1", Decimal("0.1"), "A")


def test_a_unit_at_the_start_of_a_line_is_no_register():
    assert [r.address for r in parse_register_rows(LAYOUTS, "input")] == [3026, 3027, 3030, 3031]


def test_two_rows_glued_into_one_line_are_two_rows():
    found = {r.address: r for r in parse_register_rows(LAYOUTS, "input")}
    assert found[3030].name == "Pac" and found[3031].name == "Pac"
    assert found[3030].description == "H Output power 0.1W Output power"
    assert found[3031].description == "L"


def test_the_input_section_is_found_by_its_headings():
    text = "2.1 Holding register\n1. A x 0.1V\n2.2 Input register\n5. B y 0.1A\n2.3 Meter register\n9. C z\n"
    assert [r.address for r in parse_register_rows(input_section(text), "input")] == [5]


def test_a_text_without_the_heading_is_refused():
    with pytest.raises(SystemExit):
        input_section("nothing here")


# --- the build ------------------------------------------------------------------------------------

SELECTION = {
    "key": "test_family",
    "manufacturer": "Growatt",
    "model": "Test family",
    "variant": {
        "name": "modbus",
        "options": {"max_gap": 100},
        "setup": {"min_pause_seconds": 0.85, "defaults": {"baudrate": 9600}},
    },
    "helpers": [{"name": "dtc", "register": 43, "table": "holding", "type": "u16"}],
    "identify": {"model": {"point": "dtc", "pattern": "520[01]"}},
    "points": [
        {
            "register": 3003,
            "doc_name": "Vpv1",
            "name": "pv1_voltage",
            "entity": {"class": "voltage", "unit": "V"},
            "scale": 0.1,
            "plausible": {"min": 0, "max": 1000},
        },
        {
            "register": 3001,
            "doc_name": "Ppv",
            "name": "pv_power",
            "pair": True,
            "entity": {"class": "power", "unit": "W", "role": "pv_production"},
            "scale": 0.1,
        },
        {
            "register": 3025,
            "name": "ac_frequency",
            "entity": {"class": "frequency", "unit": "Hz"},
            "scale": 0.01,
        },
        {
            "register": 3053,
            "name": "pv_energy_total",
            "pair": True,
            "entity": {"class": "energy", "unit": "kWh", "behavior": "total_increasing"},
            "scale": 0.1,
        },
        {
            "register": 3000,
            "name": "status",
            "entity": {"class": "other", "unit": None, "type": "text"},
            "map": {0: "waiting", 1: "normal"},
        },
    ],
}


def built(selection=None, tmp_path=None):
    return build_profile(selection or SELECTION, rows())


def test_the_build_makes_a_profile_that_loads(tmp_path):
    path = tmp_path / "test_family.yaml"
    path.write_text(built(), encoding="utf-8")
    profile, problems = load_profile(path, default_catalog(), allow_unverified=True)
    assert problems == []
    assert profile.verification.value == "unverified" and profile.write_points() == {}
    assert profile.identify.model_pattern == "520[01]"
    assert dict(profile.variants["modbus"].options) == {"max_gap": 100}
    assert profile.variants["modbus"].setup.min_pause_seconds == 0.85


def test_a_pair_becomes_one_u32_point_with_a_divisor():
    document = yaml.safe_load(built())
    power = document["points"]["pv_power"]
    assert power["stages"]["decode"] == {"type": "u32"}
    assert power["stages"]["scale"] == {"divisor": 10}
    assert document["variants"]["modbus"]["points"]["pv_power"] == {
        "address": 3001,
        "table": "input",
    }
    assert document["points"]["ac_frequency"]["stages"]["scale"] == {"divisor": 100}
    assert "scale" not in document["points"]["status"]["stages"]
    assert document["points"]["status"]["stages"]["map"] == {"values": {0: "waiting", 1: "normal"}}


def test_the_header_says_it_is_generated_and_nothing_of_the_document_is_in_it():
    text = built()
    assert text.startswith("# Generated by tools/growatt/build_profile.py")
    assert "PV1 voltage" not in text and "Output power" not in text


def test_the_header_names_the_document_the_selection_says_it_is_built_from():
    text = built({**SELECTION, "source": "the Growatt off-grid protocol (V0.11)"})
    assert "the Growatt off-grid protocol (V0.11)" in text
    assert "V1.39" not in text
    assert "V1.39" in built()  # the default is the main document


def changed(index, **changes):
    points = [dict(p) for p in SELECTION["points"]]
    points[index] = {**points[index], **changes}
    return {**SELECTION, "points": points}


@pytest.mark.parametrize(
    "selection,fragment",
    [
        (changed(0, register=3999), "not in the table"),
        (changed(0, doc_name="Other"), "not 'Other'"),
        (changed(0, entity={"class": "voltage", "unit": "A"}), "the table says"),
        (changed(0, scale=0.01), "the table says"),
        (changed(1, register=3023, doc_name="Pac", scale=1), "the table says"),
        (changed(1, register=3053 + 100), "not in the table"),
        ({**SELECTION, "points": SELECTION["points"] + [SELECTION["points"][0]]}, "used twice"),
        ({k: v for k, v in SELECTION.items() if k != "points"}, "no 'points'"),
    ],
)
def test_the_selection_must_match_the_table(selection, fragment):
    with pytest.raises(BuildError) as refused:
        build_profile(selection, rows())
    assert fragment in str(refused.value)


def test_a_pair_without_its_second_half_is_refused():
    table = [r for r in rows() if r.address != 3054]
    with pytest.raises(BuildError) as refused:
        build_profile(SELECTION, table)
    assert "second half" in str(refused.value)


def test_rows_of_another_table_do_not_count():
    other = [
        Row("holding", r.address, r.name, r.description, r.scale, r.unit, r.notes) for r in rows()
    ]
    with pytest.raises(BuildError):
        build_profile(SELECTION, other)


# --- the comparison -------------------------------------------------------------------------------

COMMUNITY = """
FAMILY = {
    'name': 'Test',
    'input_registers': {
        3001: {'name': 'ppv_high', 'scale': 1, 'unit': '', 'pair': 3002},
        3002: {'name': 'ppv_low', 'scale': 1, 'unit': '', 'pair': 3001,
               'combined_scale': 0.1, 'combined_unit': 'W'},
        3003: {'name': 'pv1_voltage', 'scale': 0.1, 'unit': 'V'},
        3025: {'name': 'fac', 'scale': 0.1, 'unit': 'Hz'},
        3054: {'name': 'epv_low', 'scale': 1, 'unit': '', 'pair': 3053,
               'combined_scale': 0.1, 'combined_unit': 'kWh'},
    },
    'holding_registers': {43: {'name': 'dtc', 'scale': 1, 'unit': ''}},
}
"""


def test_the_community_registers_are_read_as_data():
    registers = community_registers(COMMUNITY)
    assert registers[3003]["unit"] == "V" and registers[3002]["combined_scale"] == 0.1
    assert 43 not in registers  # only the input registers


def test_compare_reports_a_different_scale_and_counts_unknown_points():
    report = compare(built(), COMMUNITY)
    assert report == [
        "differs: ac_frequency at 3025: ours 0.01 Hz, community 0.1 Hz",
        "unknown: 1",  # the status (3000): the community file lists no such register
    ]


def test_compare_with_a_unit_that_differs():
    source = COMMUNITY.replace("'unit': 'V'", "'unit': 'A'")
    assert any(line.startswith("differs: pv1_voltage") for line in compare(built(), source))


def test_compare_is_silent_where_both_agree():
    source = COMMUNITY.replace(
        "3025: {'name': 'fac', 'scale': 0.1", "3025: {'name': 'fac', 'scale': 0.01"
    )
    assert compare(built(), source)[:-1] == []


def test_a_point_may_take_its_value_from_a_formula_over_a_helper_of_the_input_table():
    selection = {
        **SELECTION,
        "helpers": [
            *SELECTION.get("helpers", []),
            {"name": "status_raw", "register": 3000, "type": "u16", "table": "input"},
        ],
        "points": [
            {
                **point,
                "formula": "status_raw - 256 * round((status_raw - 127.5) / 256, 0)",
            }
            if point["name"] == "status"
            else point
            for point in SELECTION["points"]
        ],
    }
    document = yaml.safe_load(built(selection))
    assert document["points"]["status"]["stages"]["formula"] == {
        "expr": "status_raw - 256 * round((status_raw - 127.5) / 256, 0)"
    }
    assert document["variants"]["modbus"]["points"]["status_raw"] == {
        "address": 3000,
        "table": "input",
    }


FOOTNOTED = """3003. Vpv1 PV1 voltage 0.1V
3004. Ipv1 PV1 input current 0.1A
3004. 2 The first registers are a serial number
and go on in the next line
3053. Eacday H Today energy (high) 0.1kWH
3054. Eacday L
3055. Etotal H Total energy 0.1kwh
3056. Etotal L
3057. Time H Work time total 0.5S
"""


def test_a_foot_note_row_with_a_number_as_its_name_is_not_a_register():
    found = parse_register_rows(FOOTNOTED, "input")
    assert [r.name for r in found if r.address == 3004] == ["Ipv1"]
    assert duplicate_addresses(found) == []


def test_units_in_the_spellings_of_the_table():
    found = {r.address: r for r in parse_register_rows(FOOTNOTED, "input")}
    assert (found[3053].unit, found[3053].scale) == ("kWh", Decimal("0.1"))
    assert (found[3055].unit, found[3055].scale) == ("kWh", Decimal("0.1"))
    assert (found[3057].unit, found[3057].scale) == ("s", Decimal("0.5"))


def test_duplicate_addresses_are_reported():
    text = """\
3003. Vpv1 PV1 voltage 0.1V
3003. Vpv2 PV2 voltage 0.1V
"""
    twice = parse_register_rows(text, "input")
    assert duplicate_addresses(twice) == [3003]


def test_a_selected_register_with_two_rows_breaks_the_build():
    text = TABLE + "3003. Vpv9 Other voltage 0.1V" + chr(10)
    twice = parse_register_rows(text, "input")
    with pytest.raises(BuildError, match="3003"):
        build_profile(SELECTION, twice)


def test_a_unit_in_lower_case_is_read_and_a_word_is_not_a_unit():
    text = (
        "1021. PactouserTotal H AC power to user 0.1w"
        + chr(10)
        + "1022. Other note 2 with a break"
        + chr(10)
    )
    found = {r.address: r for r in parse_register_rows(text, "input")}
    assert (found[1021].unit, found[1021].scale) == ("W", Decimal("0.1"))
    assert found[1022].unit == ""


SPF_SAMPLE = "3.2 Something before the table\n04  Not a register of the input table\n4.1 Holding Reg\n00  On/Off  The Standby On/Off  W\n4.2 Input Reg\nReg|NO.\n00  System Status  System run state   0: Standby;\n2: Discharge;\n3: Fault;\n01  Vpv1  PV1 voltage   0.1V\n17  Bat\u00a0Volt\u00a0 Pack\u00a0voltage (sample)   0.01V\n18  BatterySOC  Charge level  0~100  1%\n13 / 22\n49  Epv1_today L  PV Energy today   0.1kW\nh\n77  Bat_Watt H  Pack power (high)  (signed, sample)\nA positive value means\ndischarging;\n0.1W\n78  Bat_Watt L  Pack power (low)  0.1W\n45  Check Step  Sample step flag  1: first check\n5 Set address\n10  Not a register after the table  0.1V"


SPF_TEXT = SPF_SAMPLE


def test_the_spf_section_is_between_its_heading_and_the_next_chapter():
    section = spf_input_section(SPF_TEXT)
    assert "System Status" in section
    assert "Not a register" not in section
    assert "On/Off" not in section


def test_the_spf_rows_have_address_first_word_scale_and_unit():
    rows = {r.address: r for r in parse_spf_rows(SPF_TEXT)}
    assert rows[1].name == "Vpv1" and (rows[1].unit, rows[1].scale) == ("V", Decimal("0.1"))
    assert rows[17].name == "Bat" and (rows[17].unit, rows[17].scale) == ("V", Decimal("0.01"))
    assert (rows[18].unit, rows[18].scale) == ("%", Decimal(1))
    assert rows[0].name == "System" and rows[0].unit == ""
    assert rows[45].unit == ""


def test_a_unit_split_over_two_lines_is_read_and_a_page_footer_is_no_row():
    rows = {r.address: r for r in parse_spf_rows(SPF_TEXT)}
    assert (rows[49].unit, rows[49].scale) == ("kWh", Decimal("0.1"))
    assert 13 not in rows


def test_a_unit_after_the_notes_of_a_row_belongs_to_it_and_the_next_row_is_separate():
    rows = {r.address: r for r in parse_spf_rows(SPF_TEXT)}
    assert (rows[77].unit, rows[77].scale) == ("W", Decimal("0.1"))
    assert rows[78].address == 78 and rows[78].unit == "W"
    assert duplicate_addresses(list(rows.values())) == []


def test_the_first_half_of_a_pair_takes_the_unit_of_the_second_half():
    text = (
        "4.2 Input Reg"
        + chr(10)
        + "48  Epv1_today H  PV Energy today"
        + chr(10)
        + "49  Epv1_today L  PV Energy today   0.1kW"
        + chr(10)
        + "h"
        + chr(10)
        + "50  Other H  Something"
        + chr(10)
        + "51  Different L  Something   0.1W"
        + chr(10)
        + "5 Set address"
        + chr(10)
    )
    rows = {r.address: r for r in parse_spf_rows(text)}
    assert (rows[48].unit, rows[48].scale) == ("kWh", Decimal("0.1"))
    assert rows[50].unit == ""  # another name: nothing to inherit


def test_the_spf_table_ends_at_a_footnote_and_its_list_is_no_rows():
    text = (
        "4.2 Input Reg"
        + chr(10)
        + "25  InvTemp  Temperature   0.1C"
        + chr(10)
        + "27  LoadPercent  Load  0.1%"
        + chr(10)
        + "&*1: Fault codes of the device"
        + chr(10)
        + "10  Over Load"
        + chr(10)
        + "25  Another list entry"
        + chr(10)
    )
    rows = parse_spf_rows(text)
    assert [r.address for r in rows] == [25, 27]
    assert [r.name for r in rows] == ["InvTemp", "LoadPercent"]


def test_page_footers_and_the_address_block_are_not_part_of_a_row():
    footer = [
        "14 / 22",
        "GROWATT NEW ENERGY CO.,LTD",
        "Tel: 1 2 3",
        "info@example.invalid",
        "www.example.invalid",
    ]
    lines = ["4.2 Input Reg", "24  Ouput DC  Output DC voltage", *footer]
    text = chr(10).join([*lines, "0.1V", "25  Next  Next value   0.1V"])
    rows = {r.address: r for r in parse_spf_rows(text)}
    assert (rows[24].unit, rows[24].scale) == ("V", Decimal("0.1"))
    for part in ("info@", "14 / 22", "GROWATT", "Tel:"):
        assert part not in rows[24].description


def test_a_unit_split_in_the_middle_of_its_letters_is_joined():
    text = (
        "4.2 Input Reg"
        + chr(10)
        + "194  Solar1_Epv1_today  Energy   0.1k"
        + chr(10)
        + "Wh"
        + chr(10)
    )
    rows = parse_spf_rows(text)
    assert (rows[0].unit, rows[0].scale) == ("kWh", Decimal("0.1"))


def test_the_selection_names_a_field_test():
    assert yaml.safe_load(built())["verification"] == "unverified"
    tested = yaml.safe_load(built({**SELECTION, "verification": "field_tested"}))
    assert tested["verification"] == "field_tested"


def test_a_selection_cannot_claim_more_than_a_field_test():
    with pytest.raises(BuildError):
        built({**SELECTION, "verification": "device_reported"})


# --- holding registers that may be written --------------------------------------------------------

WRITE = {"minimum": 0, "maximum": 100, "step": 1, "persistent": True, "min_interval_seconds": 300}
RATE_POINT = {
    "register": 3,
    "table": "holding",
    "doc_name": "Active P Rate",
    "name": "active_power_rate",
    "entity": {"class": "other", "type": "number", "unit": "%"},
    "write": WRITE,
}


def holding_rows(access="W"):
    return {
        3: HoldingRow(3, "Active P Rate", access, 0, 100, "%", "255: power is not limited"),
    }


def with_rate(**changes):
    return {**SELECTION, "points": [*SELECTION["points"], {**RATE_POINT, **changes}]}


def test_a_holding_point_with_write_is_built(tmp_path):
    text = build_profile(with_rate(), rows(), holding_rows())
    document = yaml.safe_load(text)
    rate = document["points"]["active_power_rate"]
    assert rate["write"] == WRITE
    assert rate["stages"] == {"decode": {"type": "u16"}}
    assert rate["entity"]["entity_type"] == "number" and rate["entity"]["unit"] == "%"
    assert document["variants"]["modbus"]["points"]["active_power_rate"] == {
        "address": 3,
        "table": "holding",
    }
    path = tmp_path / "test_family.yaml"
    path.write_text(text.replace("verification: unverified", "verification: field_tested"))
    profile, problems = load_profile(path, default_catalog(), allow_unverified=True)
    assert problems == []
    assert set(profile.write_points()) == {"active_power_rate"}


def test_a_holding_point_not_in_the_list_is_refused():
    with pytest.raises(BuildError, match="holding register 4"):
        build_profile(with_rate(register=4), rows(), holding_rows())


def test_a_holding_point_with_another_name_is_refused():
    with pytest.raises(BuildError, match="Reactive P Rate"):
        build_profile(with_rate(doc_name="Reactive P Rate"), rows(), holding_rows())


def test_a_write_outside_the_documented_range_is_refused():
    with pytest.raises(BuildError, match="0 to 100"):
        build_profile(with_rate(write={**WRITE, "maximum": 120}), rows(), holding_rows())


def test_writing_a_read_only_holding_register_is_refused():
    with pytest.raises(BuildError, match="read only"):
        build_profile(with_rate(), rows(), holding_rows(access="R"))


def test_an_input_point_with_write_is_refused():
    point = {**SELECTION["points"][0], "write": WRITE}
    with pytest.raises(BuildError, match="holding"):
        build_profile({**SELECTION, "points": [point]}, rows(), holding_rows())


def test_a_holding_point_without_a_list_is_refused():
    with pytest.raises(BuildError, match="holding register 3"):
        build_profile(with_rate(), rows())


def test_the_holding_list_of_the_repository_has_the_power_limit():
    listed = load_holding(HOLDING_LIST)
    assert listed[3] == HoldingRow(3, "Active P Rate", "W", 0, 100, "%", listed[3].note)


# --- the shipped profiles are what their selections say ------------------------------------------

SELECTIONS = sorted(
    (Path(__file__).resolve().parents[2] / "tools" / "growatt" / "selection").glob("*.yaml")
)
PROFILE_DIR = (
    Path(__file__).resolve().parents[2]
    / "src"
    / "confluxius"
    / "integrations"
    / "growatt"
    / "profiles"
)


@pytest.mark.parametrize("selection_path", SELECTIONS, ids=lambda p: p.stem)
def test_a_shipped_profile_keeps_what_its_selection_says(selection_path):
    """Without the manufacturer's table the build cannot run here; what the selection alone
    decides (setup, addresses, types, write limits, verification) must stand in the profile, so a
    hand edit of the profile that a rebuild would undo is caught."""
    selection = yaml.safe_load(selection_path.read_text(encoding="utf-8"))
    profile = yaml.safe_load((PROFILE_DIR / f"{selection['key']}.yaml").read_text(encoding="utf-8"))
    variant = dict(selection["variant"])
    built = profile["variants"][variant.pop("name")]
    assert profile["verification"] == selection.get("verification", "unverified")
    assert built["setup"] == variant["setup"]
    for item in selection["points"]:
        point = profile["points"][item["name"]]
        assert built["points"][item["name"]] == {
            "address": item["register"],
            "table": item.get("table", "input"),
        }, item["name"]
        kind = item.get("type") or ("u32" if item.get("pair") else "u16")
        assert point["stages"]["decode"] == {"type": kind}, item["name"]
        assert point.get("write") == item.get("write"), item["name"]
