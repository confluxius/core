"""`confluxius capture`: the file it writes, what it refuses and what it prints."""

import asyncio
import contextlib
import io
import sys
import threading

import pytest

from confluxius.__main__ import main
from confluxius.simulator.slave import ModbusSlave
from confluxius.simulator.tcp import serve_tcp
from confluxius.submission import cli
from confluxius.submission.format import dumps, loads, new_submission


@contextlib.contextmanager
def simulator(slave):
    """A Modbus TCP simulator in its own thread; yields its port."""
    loop = asyncio.new_event_loop()
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    start = serve_tcp([slave], "127.0.0.1", 0)
    server = asyncio.run_coroutine_threadsafe(start, loop).result(10)
    try:
        yield server.sockets[0].getsockname()[1]
    finally:
        loop.call_soon_threadsafe(server.close)
        loop.call_soon_threadsafe(loop.stop)
        thread.join(10)


def _slave():
    return ModbusSlave(1, inputs={0: 17254, 1: 13108})


def _modbus(port, out, *extra):
    return [
        "capture",
        "modbus-tcp",
        f"127.0.0.1:{port}",
        "--unit",
        "1",
        "--range",
        "input:0:2",
        "--out",
        str(out),
        *extra,
    ]


NEW = ["--manufacturer", "Acme", "--model", "Meter 5"]


def test_a_modbus_capture_writes_a_file(tmp_path, capsys):
    out = tmp_path / "a.json"
    with simulator(_slave()) as port:
        code = main(_modbus(port, out, *NEW, "--reading", "Spannung=230,2:V"))
    assert code == 0
    doc = loads(out.read_bytes())
    assert doc["device"]["connection"] == "modbus_tcp"
    assert doc["snapshots"][0]["readings"] == [
        {"name": "Spannung", "value": "230,2", "unit": "V", "kind": "other"}
    ]
    assert doc["snapshots"][0]["data"]["blocks"][0]["registers"] == [17254, 13108]
    assert "127.0.0.1" not in out.read_text("utf-8")
    printed = capsys.readouterr().out
    assert "do not post it publicly" in printed and "17254" in printed
    assert "only one connection" in printed


def test_add_appends_a_second_snapshot(tmp_path):
    out = tmp_path / "a.json"
    with simulator(_slave()) as port:
        assert main(_modbus(port, out, *NEW)) == 0
        second = _modbus(port, out, "--add", str(out), "--label", "Last an")
        del second[second.index("--out") : second.index("--out") + 2]
        assert main(second) == 0
    snapshots = loads(out.read_bytes())["snapshots"]
    assert [s["label"] for s in snapshots] == ["", "Last an"]


def test_a_unit_that_does_not_answer_writes_no_file(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(cli, "RESPONSE_SECONDS", 0.2)
    out = tmp_path / "a.json"
    with simulator(ModbusSlave(7)) as port:
        assert main(_modbus(port, out, *NEW)) == 2
    assert not out.exists() and "no answer" in capsys.readouterr().err


def test_a_closed_port_writes_no_file(tmp_path, capsys):
    out = tmp_path / "a.json"
    assert main(_modbus(1, out, *NEW)) == 2
    assert not out.exists() and capsys.readouterr().err.count("\n") == 1


def _other_file(connection):
    return dumps(
        new_submission(
            manufacturer="Acme",
            model="X",
            connection=connection,
            created="2026-12-05",
            program_version="1",
        )
    )


@pytest.mark.parametrize("content", [b"{", _other_file("http")])
def test_add_refuses_a_damaged_or_foreign_file_and_leaves_it(tmp_path, content):
    existing = tmp_path / "a.json"
    existing.write_bytes(content)
    assert main(_modbus(1, existing, "--add", str(existing))) == 1
    assert existing.read_bytes() == content


def test_an_existing_file_is_not_overwritten(tmp_path):
    out = tmp_path / "a.json"
    out.write_bytes(b"mine")
    assert main(_modbus(1, out, *NEW)) == 1
    assert out.read_bytes() == b"mine"


@pytest.mark.parametrize(
    "arguments",
    [
        ["modbus-tcp", "127.0.0.1", "--unit", "1"],  # neither --range nor --sunspec
        ["modbus-rtu", "COM9", "--unit", "1", "--baud", "9600", "--range", "input:0:2"],
        ["modbus-tcp", "127.0.0.1", "--unit", "0", "--sunspec"],
        ["modbus-tcp", "127.0.0.1", "--unit", "1", "--range", "coil:0:1"],
        ["modbus-tcp", "93.184.216.34", "--unit", "1", "--sunspec"],
        ["http", "https://192.168.1.2/"],
        ["other", "--reading", "nothing"],
        ["other", "--reading", "a=1:V:watts"],
    ],
)
def test_wrong_calls_end_with_1(tmp_path, arguments):
    out = tmp_path / "a.json"
    try:
        code = main(["capture", *arguments, *NEW, "--out", str(out)])
    except SystemExit as end:
        code = end.code
    assert code == 1 and not out.exists()


def test_other_writes_a_file_without_connecting(tmp_path):
    out = tmp_path / "a.json"
    code = main(
        [
            "capture",
            "other",
            *NEW,
            "--document",
            "Anleitung=https://example.org/a.pdf",
            "--reading",
            "Bezug=1234,5:kWh",
            "--out",
            str(out),
        ]
    )
    doc = loads(out.read_bytes())
    assert code == 0 and doc["snapshots"][0]["readings"][0]["kind"] == "counter"


def test_without_out_the_name_comes_from_the_device(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert main(["capture", "other", *NEW]) == 0
    assert (tmp_path / "geraet-Acme-Meter5.json").is_file()


def test_modbus_rtu_on_a_configured_port_is_refused_before_it_is_opened(tmp_path, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("the port must not be touched")

    monkeypatch.setattr(cli, "SerialTransport", forbidden)
    arguments = ["modbus-rtu", "COM9", "--unit", "1", "--baud", "9600", "--sole-master"]
    code = cli.capture_command(
        [*arguments, "--range", "input:0:2", *NEW, "--out", str(tmp_path / "a.json")],
        configured_devices=lambda config: {"COM9": "bus1"},
        program_version="1",
    )
    assert code == 1


def test_http_warns_that_a_request_can_switch(tmp_path, capsys):
    code = main(["capture", "http", "http://127.0.0.1:1/x", *NEW, "--out", str(tmp_path / "a")])
    assert code == 2 and "can switch" in capsys.readouterr().out


def test_show_replaces_what_the_console_cannot_print(tmp_path, monkeypatch):
    doc = new_submission(
        manufacturer="Acme",
        model="X",
        connection="other",
        created="2026-12-05",
        program_version="1",
        note="rot \x1b[31m weiter → Ende",
    )
    path = tmp_path / "a.json"
    path.write_bytes(dumps(doc))
    raw = io.BytesIO()
    monkeypatch.setattr(sys, "stdout", io.TextIOWrapper(raw, encoding="cp1252", errors="strict"))
    assert main(["capture", "show", str(path)]) == 0
    sys.stdout.flush()
    assert b"\x1b" not in raw.getvalue() and b"Ende" in raw.getvalue()


def test_help():
    with pytest.raises(SystemExit) as end:
        main(["capture", "--help"])
    assert end.value.code == 0


def test_show_lets_no_foreign_text_start_a_line_or_turn_it_around(tmp_path, capsys):
    path = tmp_path / "a.json"
    doc = new_submission(
        manufacturer="Acme",
        model="X",
        connection="other",
        created="2026-12-05",
        program_version="1",
    )
    doc["note"] = "ok\nAnonymisation: forged\r\u2028Written: forged \u202egnp.exe\u2066"
    path.write_bytes(dumps(doc))
    assert main(["capture", "show", str(path)]) == 0
    out = capsys.readouterr().out
    assert not any(
        line.startswith(("Anonymisation: forged", "Written:")) for line in out.splitlines()
    )
    assert "\u202e" not in out and "\u2066" not in out and "forged" in out


def test_add_says_which_facts_it_does_not_take_over(tmp_path, capsys):
    out = tmp_path / "a.json"
    assert main(["capture", "other", *NEW, "--out", str(out)]) == 0
    capsys.readouterr()
    again = ["capture", "other", "--add", str(out), "--note", "neu", "--firmware", "2"]
    assert main([*again, "--document", "A=https://example.org/a.pdf"]) == 0
    printed = capsys.readouterr().out
    assert "ignored with --add: --firmware, --document, --note" in printed
    assert loads(out.read_bytes())["note"] == ""


def test_add_alone_ignores_nothing(tmp_path, capsys):
    out = tmp_path / "a.json"
    assert main(["capture", "other", *NEW, "--out", str(out)]) == 0
    capsys.readouterr()
    assert main(["capture", "other", "--add", str(out)]) == 0
    assert "ignored" not in capsys.readouterr().out


def test_a_file_that_appears_during_the_capture_is_not_overwritten(tmp_path, monkeypatch):
    out = tmp_path / "a.json"

    async def slow(args, configured):
        out.write_bytes(b"mine")
        return {}, "checked", []

    monkeypatch.setattr(cli, "_capture", slow)
    assert main(["capture", "other", *NEW, "--out", str(out)]) == 1
    assert out.read_bytes() == b"mine" and list(tmp_path.iterdir()) == [out]


def test_too_many_readings_are_refused_before_anything_is_read(tmp_path, monkeypatch):
    async def forbidden(args, configured):
        raise AssertionError("nothing must be read")

    monkeypatch.setattr(cli, "_capture", forbidden)
    readings = [part for n in range(51) for part in ("--reading", f"v{n}=1")]
    out = tmp_path / "a.json"
    assert main(["capture", "other", *NEW, *readings, "--out", str(out)]) == 1
    assert not out.exists()


@pytest.mark.parametrize("seconds", ["0", "-1", "nan"])
def test_listening_needs_a_positive_number_of_seconds(tmp_path, capsys, seconds):
    out = tmp_path / "a.json"
    code = main(["capture", "serial", "COM_NONE", "--seconds", seconds, "--out", str(out), *NEW])
    assert code == 1
    assert "--seconds must be positive" in capsys.readouterr().err
    assert not out.exists()


def test_ranges_that_leave_no_room_for_sunspec_are_warned_about(tmp_path, capsys):
    out = tmp_path / "a.json"
    slave = ModbusSlave(1, inputs={a: 0 for a in range(2000)})
    with simulator(slave) as port:
        args = _modbus(port, out, *NEW, "--sunspec")
        args[args.index("input:0:2")] = "input:0:2000"
        assert main(args) == 0
    printed = capsys.readouterr().out
    assert "leave 0 of 2000 registers for the SunSpec search" in printed
    assert "SunSpec search: no_room" in printed
