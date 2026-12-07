"""What the plugin takes from the answers of the Solar API. All answers are written by hand."""

from decimal import Decimal

import pytest

from confluxius.integrations.fronius.answers import (
    BadAnswer,
    body_data,
    parse_firmware,
    parse_flow,
    parse_inverters,
)
from confluxius.integrations.fronius.types import model_name


def answer(data, code=0):
    return {"Head": {"Status": {"Code": code}}, "Body": {"Data": data}}


def flow(inverters=None, **site):
    base = {"Mode": "bidirectional", "P_PV": 941.6, "P_Grid": -511.9, "P_Akku": -384.7}
    base["P_Load"] = -45.0
    base.update(site)
    return answer({"Site": base, "Inverters": inverters or {"1": {"DT": 102, "P": 500}}})


def test_the_site_values_of_a_day_with_meter_and_battery():
    parsed = parse_flow(flow(E_Total=7604385.5, rel_SelfConsumption=40, rel_Autonomy=100))
    assert parsed.mode == "bidirectional"
    assert parsed.site["pv_power"] == Decimal("941.6")
    assert parsed.site["grid_power"] == Decimal("-511.9")
    assert parsed.site["battery_power"] == Decimal("384.7")  # charging counts positive
    assert parsed.site["house_power"] == Decimal(45)  # consuming counts positive
    assert parsed.site["energy_total"] == Decimal("7604385.5")  # still Wh
    assert (parsed.site["self_consumption"], parsed.site["autonomy"]) == (40, 100)


def test_a_discharging_battery_is_negative():
    assert parse_flow(flow(P_Akku=800)).site["battery_power"] == Decimal(-800)


def test_at_night_pv_and_battery_are_zero_and_the_rest_has_no_value():
    parsed = parse_flow(flow(P_PV=None, P_Akku=None, P_Grid=None, P_Load=None, E_Total=None))
    assert parsed.site["pv_power"] == 0
    assert parsed.site["battery_power"] == 0
    for point in ("grid_power", "house_power", "energy_total", "energy_day", "autonomy"):
        assert parsed.site[point] is None, point


@pytest.mark.parametrize("junk", ["12", True, float("inf"), float("nan"), [1], 1e400])
def test_what_is_no_finite_number_has_no_value_and_is_not_zero(junk):
    parsed = parse_flow(flow(P_PV=junk, P_Grid=junk))
    assert parsed.site["pv_power"] is None
    assert parsed.site["grid_power"] is None


def test_type_and_charge_of_every_inverter():
    parsed = parse_flow(flow(inverters={"2": {"DT": 99, "SOC": 63.5}, "1": {"DT": 102}}))
    assert parsed.types == {"1": 102, "2": 99}
    assert parsed.soc == {"2": Decimal("63.5")}


def test_an_inverter_with_a_strange_number_is_left_out():
    parsed = parse_flow(flow(inverters={"1": {"DT": 102}, "x.y": {"DT": 1}, "3": "junk"}))
    assert parsed.types == {"1": 102}


def test_an_answer_with_an_error_code_is_refused():
    with pytest.raises(BadAnswer, match="device_exception"):
        body_data(answer({}, code=8))


@pytest.mark.parametrize("document", [[], {}, {"Head": {}}, answer([1]), {"Body": {"Data": {}}}])
def test_something_else_than_an_answer_is_a_frame_error(document):
    with pytest.raises(BadAnswer, match="frame_error"):
        body_data(document)


@pytest.mark.parametrize("data", [{}, {"Site": 5}, {"Site": {}}, {"Site": {"Mode": 7}}])
def test_a_power_flow_without_a_site_mode_is_a_frame_error(data):
    with pytest.raises(BadAnswer, match="frame_error"):
        parse_flow(answer(data))


def test_model_serial_and_status_of_the_inverters():
    parsed = parse_inverters(
        answer(
            {
                "10": {"DT": 5000, "UniqueID": "u10", "StatusCode": 7},
                "2": {"DT": 102, "UniqueID": "29301000", "InverterState": "Running"},
                "1": {"DT": 1, "UniqueID": "a\nb" + "x" * 200, "StatusCode": 7},
            }
        )
    )
    assert [i.number for i in parsed] == ["1", "2", "10"]
    assert [i.model for i in parsed] == ["GEN24", "Fronius Primo 8.2-1", "Typ 5000"]
    assert parsed[0].serial == "ab" + "x" * 98
    assert (parsed[0].status, parsed[1].status) == ("7", "Running")


def test_an_inverter_entry_without_anything_has_empty_texts():
    (only,) = parse_inverters(answer({"1": {}}))
    assert (only.model, only.serial, only.status) == ("", "", "")


def test_the_firmware_of_the_logger():
    document = {"Head": {"Status": {"Code": 0}}, "Body": {"LoggerInfo": {"SWVersion": "3.14.1-10"}}}
    assert parse_firmware(document) == "3.14.1-10"


@pytest.mark.parametrize("document", [answer({}, code=255), {}, [], None])
def test_no_firmware_where_the_logger_does_not_tell(document):
    assert parse_firmware(document) == ""


def test_a_gen24_reports_type_1():
    assert model_name(1) == "GEN24"
