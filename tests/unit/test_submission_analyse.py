"""The developer side: find the typed values in the registers, and read a foreign file safely."""

import sys
from decimal import Decimal
from pathlib import Path

import pytest

from confluxius.submission import analyse
from confluxius.submission.format import add_snapshot, dumps, new_submission, snapshot
from tools import read_submission


def _snap(*blocks, readings=()):
    data = {
        "blocks": [
            {"table": "input", "start": start, "count": len(regs), "registers": list(regs)}
            for start, regs in blocks
        ]
    }
    return snapshot(taken_at="t", label="", readings=list(readings), data=data, state="unchecked")


@pytest.mark.parametrize("typed", ["230,2", "230.2"])
def test_a_typed_value_is_found_with_either_decimal_sign(typed):
    best = analyse.find_value(_snap((0, [17254, 13108])), typed, "other")[0]
    assert (best.table, best.address, best.type, best.word_order) == ("input", 0, "f32", "big")
    assert best.factor == 1 and best.registers == (17254, 13108)


def test_a_counter_with_swapped_words_and_a_factor():
    # 1234567 as u32 with the low word first, shown as 1234.567
    snap = _snap((10, [1234567 & 0xFFFF, 1234567 >> 16]))
    found = analyse.find_value(snap, "1234,567", "counter")
    assert any(
        (m.address, m.type, m.word_order, m.factor) == (10, "u32", "little", Decimal("0.001"))
        for m in found
    )


@pytest.mark.parametrize("raw,expected", [(950, True), (800, False)])
def test_power_may_move(raw, expected):
    assert bool(analyse.find_value(_snap((0, [raw])), "1000", "power")) is expected


def test_a_counter_must_match_what_was_typed():
    assert analyse.find_value(_snap((0, [950])), "1000", "counter") == []


@pytest.mark.parametrize("typed", ["0", "abc", "", "NaN", "Infinity", "1" * 40])
def test_what_cannot_be_searched(typed):
    assert analyse.find_value(_snap((0, [0, 0, 1])), typed, "other") == []


def test_a_value_across_two_blocks_is_found():
    first = [0] * 124 + [17254]
    second = [13108] + [0] * 124
    found = analyse.find_value(_snap((0, first), (125, second)), "230,2", "other")
    assert (found[0].address, found[0].type) == (124, "f32")


def test_only_differences_are_listed():
    changes = analyse.changed_registers(_snap((0, [1, 2, 3])), _snap((0, [1, 5, 3])))
    assert changes == [("input", 1, 2, 5)]


@pytest.mark.parametrize(
    "data",
    [{}, {"blocks": 5}, {"blocks": [{"table": 1}, "x", {"table": "input", "start": "a"}]}],
)
def test_foreign_data_without_usable_registers(data):
    snap = {"data": data}
    assert analyse.find_value(snap, "1", "other") == []
    assert analyse.changed_registers(snap, snap) == []


def test_the_test_case_comes_from_the_processing_of_the_platform():
    match = analyse.find_value(_snap((0, [17254, 13108])), "230,2", "other")[0]
    assert analyse.test_case(match, "voltage") == (
        "  - {variant: modbus, point: voltage, raw: {voltage: [17254, 13108]}, "
        'expected: "230.20001"}'
    )
    with pytest.raises(ValueError):
        analyse.test_case(match, "Not a point!")


def _file(tmp_path, connection="modbus_tcp", note="", snaps=()):
    doc = new_submission(
        manufacturer="Acme",
        model="X",
        connection=connection,
        created="2026-12-05",
        program_version="1",
        note=note,
    )
    for snap in snaps:
        doc = add_snapshot(doc, snap)
    path = tmp_path / "a.json"
    path.write_bytes(dumps(doc))
    return str(path)


def test_the_tool_lists_matches_changes_and_a_test_case(tmp_path, capsys):
    reading = [("U", "230,2", "V", "other")]
    path = _file(
        tmp_path,
        snaps=[
            _snap((0, [17254, 13108]), readings=reading),
            _snap((0, [17254, 13109]), readings=reading),
        ],
    )
    assert read_submission.main([path]) == 0
    out = capsys.readouterr().out
    assert "[1]" in out and "input 1: 13108 -> 13109" in out
    assert read_submission.main([path, "--pick", "1", "--point", "voltage"]) == 0
    assert 'expected: "230.20001"' in capsys.readouterr().out
    assert read_submission.main([path, "--pick", "999", "--point", "voltage"]) == 1


def test_the_tool_prints_no_control_characters_of_the_file(tmp_path, capsys):
    path = _file(tmp_path, note="a\x1b]0;x\x07b")
    assert read_submission.main([path]) == 0
    out = capsys.readouterr().out
    assert "\x1b" not in out and "\x07" not in out


@pytest.mark.parametrize("connection,data", [("http", {"responses": []}), ("serial_listen", {})])
def test_the_tool_says_when_there_are_no_registers(tmp_path, capsys, connection, data):
    snap = snapshot(taken_at="t", label="", readings=[], data=data, state="checked")
    assert read_submission.main([_file(tmp_path, connection, snaps=[snap])]) == 0
    assert "keine Register" in capsys.readouterr().out


@pytest.mark.parametrize("content", [b"{", None])
def test_the_tool_refuses_a_damaged_or_missing_file(tmp_path, capsys, content):
    path = tmp_path / "bad.json"
    if content is not None:
        path.write_bytes(content)
    assert read_submission.main([str(path)]) == 1
    assert capsys.readouterr().err.count("\n") == 1


@pytest.mark.parametrize("typed", ["12.345,6", "12,345.6"])
def test_a_value_typed_with_a_thousands_separator(typed):
    # 123456 as u32, shown with one decimal
    found = analyse.find_value(_snap((0, [1, 123456 - 65536])), typed, "counter")
    assert any((m.type, m.factor) == ("u32", Decimal("0.1")) for m in found)


def test_a_single_point_before_three_digits_may_group_thousands():
    values = {m.value for m in analyse.find_value(_snap((0, [1234])), "1.234", "counter")}
    assert {Decimal(1234), Decimal("1.234")} <= values


def test_a_comma_before_three_digits_is_a_decimal_sign():
    values = {m.value for m in analyse.find_value(_snap((0, [1234])), "1,234", "counter")}
    assert values == {Decimal("1.234")}


def test_the_tool_writes_utf8_into_a_pipe_whatever_the_system_encoding(tmp_path):
    import os
    import subprocess

    path = _file(tmp_path, snaps=[_snap((0, [1, 2]))])
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONIOENCODING", "PYTHONUTF8")}
    env["PYTHONIOENCODING"] = "cp1252"  # what a pipe gets on a German Windows
    tool = Path(read_submission.__file__)
    done = subprocess.run(
        [sys.executable, str(tool), path], capture_output=True, env=env, check=True
    )
    assert "Gerät:" in done.stdout.decode("utf-8")
