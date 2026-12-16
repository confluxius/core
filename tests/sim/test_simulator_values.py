"""The simulator takes register values from a YAML file."""

import pytest

from confluxius.simulator.__main__ import _slaves, parse_args


def test_simulator_values_file(tmp_path):
    values = tmp_path / "v.yaml"
    values.write_text("holding: {30775: 500, 30776: 1}\n", encoding="utf-8")
    slaves = _slaves(parse_args(["tcp", "--values", str(values)]))
    assert slaves[0].holding[30775] == 500 and slaves[0].holding[30776] == 1


def test_values_override_the_default_registers_and_cover_all_tables(tmp_path):
    values = tmp_path / "v.yaml"
    values.write_text(
        "holding: {5: 77}\ninput: {2: 9}\ncoil: {1: true}\ndiscrete: {3: false}\n",
        encoding="utf-8",
    )
    args = parse_args(["tcp", "--units", "1,2", "--registers", "10", "--values", str(values)])
    slaves = _slaves(args)
    assert [s.unit for s in slaves] == [1, 2]
    for slave in slaves:
        assert slave.holding[5] == 77 and slave.holding[4] == 4  # default stays elsewhere
        assert slave.inputs == {2: 9}
        assert slave.coils == {1: True} and slave.discrete == {3: False}
    slaves[0].holding[5] = 1
    assert slaves[1].holding[5] == 77  # units do not share their tables


@pytest.mark.parametrize(
    "text",
    [
        "holding: [1, 2]\n",
        "holding: {70000: 1}\n",
        "holding: {1: 70000}\n",
        "other: {1: 1}\n",
        "holding: {1: 2\n",  # syntax error
    ],
)
def test_invalid_values_file_is_refused(tmp_path, text):
    values = tmp_path / "v.yaml"
    values.write_text(text, encoding="utf-8")
    with pytest.raises(SystemExit):
        _slaves(parse_args(["tcp", "--values", str(values)]))


def test_missing_values_file_is_refused(tmp_path):
    with pytest.raises(SystemExit):
        _slaves(parse_args(["tcp", "--values", str(tmp_path / "absent.yaml")]))


def test_a_units_section_gives_each_unit_its_own_values(tmp_path):
    values = tmp_path / "v.yaml"
    values.write_text(
        "units:\n  100: {holding: {840: 522}}\n  226: {holding: {771: 5240}, input: {1: 2}}\n",
        encoding="utf-8",
    )
    slaves = _slaves(parse_args(["tcp", "--registers", "0", "--values", str(values)]))
    assert [s.unit for s in slaves] == [100, 226]  # the file names the units, not --units
    system, charger = slaves
    assert system.holding == {840: 522} and system.inputs == {}
    assert charger.holding == {771: 5240} and charger.inputs == {1: 2}


def test_the_default_registers_still_fill_every_unit_of_a_units_section(tmp_path):
    values = tmp_path / "v.yaml"
    values.write_text("units:\n  3: {holding: {1: 9}}\n", encoding="utf-8")
    (slave,) = _slaves(parse_args(["tcp", "--registers", "3", "--values", str(values)]))
    assert slave.holding == {0: 0, 1: 9, 2: 2}


@pytest.mark.parametrize(
    "text",
    [
        "units:\n  1: {holding: {1: 1}}\nholding: {2: 2}\n",  # both forms at once
        "units: [1, 2]\n",
        "units: {}\n",
        "units:\n  0: {holding: {1: 1}}\n",
        "units:\n  248: {holding: {1: 1}}\n",
        "units:\n  x: {holding: {1: 1}}\n",
        "units:\n  1: [1]\n",
        "units:\n  1: {other: {1: 1}}\n",
    ],
)
def test_an_invalid_units_section_is_refused(tmp_path, text):
    values = tmp_path / "v.yaml"
    values.write_text(text, encoding="utf-8")
    with pytest.raises(SystemExit):
        _slaves(parse_args(["tcp", "--values", str(values)]))
