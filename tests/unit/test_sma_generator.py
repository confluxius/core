"""The tool that builds SMA profiles: the three layouts of the register lists, the markers for
"no value", the scaling, the refusals and the size of a read. The tables are our own."""

from html import escape

import pytest
import yaml

from confluxius.core.catalog import default_catalog
from confluxius.plugins.profiles import load_profile
from tools.sma.build_profile import BuildError, build_profile, main, read_splits
from tools.sma.read_list import Entry, ListError, parse_list

CHANNEL_LAYOUT = (
    "Channel",
    "SMA Modbus Register Adress",
    "Number of contiguous SMA Modbus Registers",
    "SMA Modbus Data Type",
    "SMA Modbus Data Format",
    "SMA Modbus Access",
)
ADDRESS_LAYOUT = (
    "Object name SMA",
    "Register adress SMA",
    "Number of contiguous SMA registers",
    "Data type SMA",
    "Data format SMA",
    "Access SMA",
    "Register adresse SunSpec",
    "Data type SunSpec",
    "Access SunSpec",
)
UNIT_ID_LAYOUT = (
    "SMA Modbus register address",
    "Name",
    "SMA Modbus access",
    "Unit ID",
    "SMA Modbus data type",
    "SMA Modbus data format",
    "Channel",
)


def table(header, rows):
    """A list of the given layout; a row is {register, object, type, format, access, unit_id}."""

    def cell(title, row):
        low = title.lower()
        if "sunspec" in low:
            return "-"
        if "contiguous" in low:
            return "2"
        if low == "unit id":
            return row.get("unit_id", "3")
        if "type" in low:
            return row["type"]
        if "format" in low:
            return row["format"]
        if "access" in low:
            return row.get("access", "RO")
        if "regist" in low:
            return str(row["register"])
        if low == "name":
            return "a name"
        return row["object"]

    lines = ["<html><head><script>var x = '<td>';</script></head><body>"]
    lines.append("<table><tr><td>legend</td></tr></table><table>")
    lines.append("<tr>" + "".join(f"<th>{escape(t)}</th>" for t in header) + "</tr>")
    for row in rows:
        lines.append("<tr>" + "".join(f"<td>{escape(cell(t, row))}</td>" for t in header) + "</tr>")
    lines.append("</table></body></html>")
    return "\n".join(lines)


def row(register, object_name, kind, fmt, **more):
    return {"register": register, "object": object_name, "type": kind, "format": fmt, **more}


ROWS = [
    row(30053, "Nameplate.Model", "U32", "TAGLIST"),
    row(30057, "Nameplate.SerNum", "U32", "RAW"),
    row(30201, "Operation.Health", "U32", "TAGLIST"),
    row(30775, "GridMs.TotW", "S32", "FIX0"),
    row(30783, "GridMs.PhV.phsA", "U32", "FIX2"),
    row(30977, "GridMs.A.phsA", "S32", "FIX3"),
    row(30987, "Test.One", "U32", "FIX1"),
    row(30953, "Coolsys.Cab.TmpVal", "S32", "TEMP"),
    row(30513, "Metering.TotWhOut", "U64", "FIX0"),
    row(30773, "DcMs.Watt", "S32", "FIX0"),
    row(30961, "DcMs.Watt", "S32", "FIX0"),
]


def point(register, object_name, kind, fmt, cls, unit=None, **more):
    entry = {"register": register, "object": object_name, "type": kind, "format": fmt, "class": cls}
    if unit:
        entry["unit"] = unit
    return {**entry, **more}


CATALOG = {
    "helpers": {
        "device_type": {
            "register": 30053,
            "object": "Nameplate.Model",
            "type": "u32",
            "format": "TAGLIST",
        },
        "serial": {"register": 30057, "object": "Nameplate.SerNum", "type": "u32", "format": "RAW"},
    },
    "points": {
        "status": point(30201, "Operation.Health", "u32", "TAGLIST", "other", status=True),
        "ac_power": point(30775, "GridMs.TotW", "s32", "FIX0", "power", "W"),
        "ac_voltage_l1": point(30783, "GridMs.PhV.phsA", "u32", "FIX2", "voltage", "V"),
        "ac_current_l1": point(30977, "GridMs.A.phsA", "s32", "FIX3", "current", "A"),
        "one_digit": point(30987, "Test.One", "u32", "FIX1", "other", "%"),
        "inverter_temperature": point(
            30953, "Coolsys.Cab.TmpVal", "s32", "TEMP", "temperature", "°C"
        ),
        "energy_total": point(
            30513, "Metering.TotWhOut", "u64", "FIX0", "energy", "kWh", behavior="total_increasing"
        ),
        "pv1_power": point(30773, "DcMs.Watt", "s32", "FIX0", "power", "W"),
        "pv2_power": point(30961, "DcMs.Watt", "s32", "FIX0", "power", "W"),
        "pv_power": {
            "computed": "pv1_power + pv2_power",
            "at": "pv1_power",
            "class": "power",
            "unit": "W",
        },
    },
}

NAMES = list(CATALOG["points"])


def selection(**changes):
    return {
        "key": "test_family",
        "model": "Test family",
        "list": "test.html",
        "device_types": "940[1-5]",
        "points": NAMES,
        "plausible": {name: {"min": -10, "max": 100000} for name in NAMES if name != "status"},
        "roles": {"pv_power": "pv_production"},
        **changes,
    }


def entries(rows=ROWS, header=CHANNEL_LAYOUT):
    return parse_list(table(header, rows))


def built(**changes):
    return yaml.safe_load(build_profile(selection(**changes), CATALOG, entries()))


# --- the lists ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "header, unit_ids", [(CHANNEL_LAYOUT, ()), (ADDRESS_LAYOUT, ()), (UNIT_ID_LAYOUT, (2, 3))]
)
def test_the_three_layouts_give_the_same_entry(header, unit_ids):
    rows = [row(30775, "GridMs.TotW", "S32", "FIX0", unit_id="2 / 3"), row("-", "x", "U32", "RAW")]
    assert parse_list(table(header, rows)) == {
        30775: (Entry(30775, "GridMs.TotW", "S32", "FIX0", "RO", unit_ids),)
    }


def test_temperature_and_the_measurement_prefix_are_normalized():
    rows = [row(30953, "Measurement.Coolsys.Cab.TmpVal", "S32", "TEMPERATURE")]
    (entry,) = parse_list(table(UNIT_ID_LAYOUT, rows))[30953]
    assert (entry.object_name, entry.data_format) == ("Coolsys.Cab.TmpVal", "TEMP")


def test_a_table_without_a_register_column_is_refused():
    with pytest.raises(ListError, match="register"):
        parse_list(table(("Channel", "Data type", "Data format", "Access"), []))


# --- the profile ----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "name, marker",
    [
        ("one_digit", [4294967295]),
        ("ac_power", [-2147483648]),
        ("energy_total", [18446744073709551615]),
    ],
)
def test_each_type_gets_its_no_value_marker(name, marker):
    assert built()["points"][name]["stages"]["invalid"] == marker


def test_a_status_gets_both_markers_and_the_map():
    status = built()["points"]["status"]
    assert status["entity"]["entity_type"] == "text"
    assert status["stages"]["invalid"] == [16777213, 4294967295]
    assert status["stages"]["map"] == {
        "values": {35: "fault", 303: "off", 307: "ok", 455: "warning"}
    }
    assert "scale" not in status["stages"]


@pytest.mark.parametrize(
    "name, divisor",
    [
        ("one_digit", 10),
        ("ac_voltage_l1", 100),
        ("ac_current_l1", 1000),
        ("inverter_temperature", 10),
    ],
)
def test_the_format_gives_the_divisor(name, divisor):
    assert built()["points"][name]["stages"]["scale"] == {"divisor": divisor}


def test_a_whole_number_needs_no_scale():
    assert "scale" not in built()["points"]["ac_power"]["stages"]


def test_energy_in_kwh_divides_by_1000():
    energy = built()["points"]["energy_total"]
    assert energy["stages"]["scale"] == {"divisor": 1000}
    assert energy["entity"]["value_behavior"] == "total_increasing"


def test_the_address_is_the_one_of_the_list():
    addresses = built()["variants"]["modbus"]["points"]
    assert addresses["ac_power"] == {"address": 30775, "table": "holding"}
    assert addresses["device_type"] == {"address": 30053, "table": "holding"}


def test_the_computed_point_reads_at_its_first_reference():
    document = built()
    total = document["points"]["pv_power"]
    assert total["stages"]["decode"] == {"type": "s32"}
    assert total["stages"]["invalid"] == [-2147483648]
    assert total["stages"]["formula"] == {"expr": "pv1_power + pv2_power"}
    assert total["entity"]["role"] == "pv_production"
    assert document["variants"]["modbus"]["points"]["pv_power"]["address"] == 30773


def test_the_variant_asks_for_unit_3_a_pause_and_small_reads():
    variant = built()["variants"]["modbus"]
    assert variant["options"] == {"max_gap": 8}
    assert variant["setup"] == {
        "min_pause_seconds": 1.0,
        "defaults": {"address": 3},
        "hints": ["setup.modbus_enable", "setup.unit_id"],
    }


def test_the_build_loads_without_problems(tmp_path):
    path = tmp_path / "test_family.yaml"
    path.write_text(build_profile(selection(), CATALOG, entries()), encoding="utf-8")
    profile, problems = load_profile(path, default_catalog(), allow_unverified=True)
    assert problems == []
    assert profile.verification.value == "unverified" and profile.write_points() == {}
    assert (profile.manufacturer, profile.model) == ("SMA", "Test family")
    assert profile.identify.model_pattern == "940[1-5]"
    assert profile.identify.serial_point == "serial"


# --- the refusals ---------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        {"register": 30999},
        {"object": "GridMs.TotVA"},
        {"type": "U32"},
        {"format": "FIX1"},
        {"access": "RW"},
        {"unit_id": "2"},
    ],
    ids=["register", "object", "type", "format", "access", "unit_id"],
)
def test_a_list_that_does_not_fit_is_refused(change):
    rows = [{**r, **change} if r["register"] == 30775 else r for r in ROWS]
    with pytest.raises(BuildError, match="ac_power"):
        build_profile(selection(), CATALOG, entries(rows, UNIT_ID_LAYOUT))


@pytest.mark.parametrize(
    "changes, message",
    [
        ({"points": [*NAMES, "nothing"]}, "nothing"),
        ({"points": [n for n in NAMES if n != "pv2_power"]}, "pv2_power"),
        ({"plausible": {}}, "plausible"),
        ({"roles": {"no_such_point": "pv_production"}}, "no_such_point"),
    ],
)
def test_a_selection_that_does_not_fit_is_refused(changes, message):
    chosen = selection(**changes)
    if "points" in changes:
        chosen["plausible"] = {
            k: v for k, v in chosen["plausible"].items() if k in chosen["points"]
        }
    with pytest.raises(BuildError, match=message):
        build_profile(chosen, CATALOG, entries())


# --- the size of a read ---------------------------------------------------------------------------


def test_five_contiguous_values_stay_together():
    assert read_splits([(f"p{i}", 100 + 2 * i, 2) for i in range(5)]) == []


def test_the_sixth_value_starts_a_new_read():
    points = [(f"p{i}", 100 + 2 * i, 2) for i in range(11)]
    assert read_splits(points) == [["p4", "p5"], ["p9", "p10"]]


def test_a_gap_needs_no_pair():
    assert read_splits([("a", 100, 2), ("b", 200, 2)], max_values=1) == []


def test_two_points_at_one_register_count_twice():
    points = [("a", 1, 2), ("b", 1, 2), ("c", 3, 2)]
    assert read_splits(points, max_values=2) == [["b", "c"]]


def test_main_says_why_and_writes_nothing(tmp_path, capsys):
    (tmp_path / "test.html").write_text(table(CHANNEL_LAYOUT, ROWS[:2]), encoding="utf-8")
    chosen = tmp_path / "test_family.yaml"
    chosen.write_text(
        yaml.safe_dump(selection(points=["status"], plausible={}, roles={})), encoding="utf-8"
    )
    out = tmp_path / "out"
    assert main([str(chosen), "--lists", str(tmp_path), "--out", str(out)]) == 1
    assert "build refused" in capsys.readouterr().err
    assert not list(out.glob("*.yaml"))
