"""The touchstone of the format: from the capture of a known meter the test case of its profile
follows exactly."""

from pathlib import Path

import yaml
from test_capture_cli import NEW, simulator

from confluxius.__main__ import main
from confluxius.simulator.slave import ModbusSlave
from confluxius.submission import analyse
from confluxius.submission.format import loads

PROFILE = (
    Path(__file__).resolve().parents[2] / "src/confluxius/integrations/eastron/profiles/sdm230.yaml"
)


def test_the_capture_of_an_sdm230_yields_the_test_case_of_its_profile(tmp_path):
    out = tmp_path / "sdm230.json"
    with simulator(ModbusSlave(1, inputs={0: 17254, 1: 13108})) as port:
        arguments = ["capture", "modbus-tcp", f"127.0.0.1:{port}", "--unit", "1"]
        arguments += ["--range", "input:0:2", "--reading", "Spannung=230,2:V", "--out", str(out)]
        assert main(arguments + NEW) == 0
    snap = loads(out.read_bytes())["snapshots"][0]
    reading = snap["readings"][0]
    match = analyse.find_value(snap, reading["value"], reading["kind"])[0]

    (found,) = yaml.safe_load(analyse.test_case(match, "voltage"))
    expected = yaml.safe_load(PROFILE.read_text(encoding="utf-8"))["test_cases"][0]

    assert expected["expected"] == "230.20001"
    assert found == {key: expected[key] for key in ("variant", "point", "raw", "expected")}
