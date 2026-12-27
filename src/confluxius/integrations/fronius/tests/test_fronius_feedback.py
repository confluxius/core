"""The feedback report of a Fronius plant: what the plant answered, without what names it."""

import json
from datetime import UTC, datetime

from test_fronius_plugin import FLOW, INVERTERS, LOGGER, answer, run

from confluxius.integrations.fronius.feedback import MAX_TEXT, Answer, masked, message

NOW = datetime(2026, 12, 26, 20, 0, 5, tzinfo=UTC)
SECRETS = ("29301000987160033", "Dach Mustermann", "Vienna", "240.42869", "192.168.1.20")


def values(report):
    return {value["code"]: value for value in report["values"]}


def test_only_known_fields_keep_their_content():
    document = {
        "Body": {"Data": {"1": {"DT": 1, "UniqueID": SECRETS[0], "CustomName": SECRETS[1]}}},
        "Head": {"Status": {"Code": 0, "Reason": SECRETS[4]}, "Timestamp": "2026-12-26T20:00"},
        "LoggerInfo": {"SWVersion": "3.14.1-10", "TimezoneLocation": SECRETS[2], "New": 24042869},
        SECRETS[0]: None,
        "Flag": True,
    }
    found = masked(document)
    text = json.dumps(found)
    assert not any(secret in text for secret in SECRETS)
    assert "24042869" not in text
    assert found["Body"]["Data"]["1"] == {"DT": 1, "UniqueID": "<text>", "CustomName": "<text>"}
    assert found["LoggerInfo"]["SWVersion"] == "3.14.1-10"
    assert found["LoggerInfo"]["New"] == "<number>"
    assert found["<key>"] is None
    assert found["Flag"] is True


def test_a_known_field_with_an_unexpected_content_is_masked_too():
    assert masked({"P_PV": "name", "Mode": "x" * 41, "SWVersion": 7}) == {
        "P_PV": "<text>",
        "Mode": "<text>",
        "SWVersion": "<number>",
    }


def test_a_deep_or_long_answer_stays_small():
    deep = {}
    for _ in range(200):
        deep = {"a": deep}
    assert "<deeper>" in json.dumps(masked(deep))
    long = {"P": [1] * (MAX_TEXT * 2)}
    report = message({FLOW: Answer(NOW, status=200, size=1, document=long)}, {}, failed=0)
    assert len(report["telegram"]) < MAX_TEXT + 200


def test_the_report_of_a_running_plant():
    async def scenario(rig):
        await rig.seconds(20)
        report = rig.plugin.feedback_message()
        found = values(report)
        assert report["format"] == "solar_api"
        assert report["telegram_encoding"] == "text"
        assert report["failed"] == 0
        assert found["grid_power"]["raw"] == "-500.0"
        assert found["grid_power"]["sent"] == "P_Grid -500.0"
        assert found["house_power"]["raw"] == "400.0"  # the sign is turned
        assert found["house_power"]["sent"] == "P_Load -400.0"
        assert found["battery_power"]["raw"] == "0"
        assert found["battery_power"]["sent"] == "P_Akku null"
        assert "energy_day" not in found  # the plant does not send it
        assert found["firmware"]["raw"] == "3.14.1-10"
        assert found["model"]["raw"] == "Fronius Primo 8.2-1"
        assert "last_error" not in found
        for path in (FLOW, INVERTERS, LOGGER):
            assert f"{path} · HTTP 200" in report["telegram"]
        assert "id1" not in json.dumps(report)  # the serial number of the inverter

    run(scenario)


def test_the_state_of_charge_is_named_by_its_inverter():
    site = {"Mode": "bidirectional", "P_Akku": -1200}
    flow = answer({"Data": {"Site": site, "Inverters": {"1": {"DT": 1, "SOC": 57.5}}}})
    found = values(message({FLOW: Answer(NOW, 200, 9, flow)}, {}, failed=0))
    assert found["inverter_1_soc"]["raw"] == "57.5"
    assert found["battery_power"]["raw"] == "1200"


def test_nothing_before_the_first_answer():
    assert message({}, {}, failed=0) is None


def test_a_failing_plant_reports_why_but_not_its_page():
    page = b"<html>192.168.1.20</html>"

    async def scenario(rig):
        await rig.seconds(20)
        rig.device.failures[FLOW] = (200, page)
        await rig.seconds(15)
        report = rig.plugin.feedback_message()
        assert values(report)["last_error"]["raw"] == "frame_error"
        assert "pv_power" not in values(report)
        assert f"{FLOW} · HTTP 200 · {len(page)} Byte" in report["telegram"]
        assert "<no json>" in report["telegram"]
        assert "192.168" not in json.dumps(report)
        assert report["failed"] >= 1
        rig.device.failures[FLOW] = "response_timeout"
        await rig.seconds(15)
        assert f"{FLOW} · response_timeout" in rig.plugin.feedback_message()["telegram"]

    run(scenario)
