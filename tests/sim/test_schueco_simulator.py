"""The Schüco bus simulator over TCP and, on Linux, over a pseudo terminal."""

import asyncio
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from confluxius.integrations.schueco.framing import FrameError, frame_end, payload
from confluxius.simulator.schueco import (
    SchuecoBus,
    SchuecoFaults,
    load_answers,
    serve_schueco_tcp,
)

ANSWERS = Path(__file__).resolve().parents[1] / "fixtures" / "schueco" / "answers.yaml"
ROOT = Path(__file__).resolve().parents[2]


async def ask(reader, writer, data, timeout=2.0):
    """Send a request and return the first complete answer, or b"" on silence."""
    writer.write(data)
    await writer.drain()
    buffer = b""
    end = time.monotonic() + timeout
    while frame_end(buffer) is None:
        left = end - time.monotonic()
        if left <= 0:
            return buffer
        try:
            chunk = await asyncio.wait_for(reader.read(256), left)
        except TimeoutError:
            return buffer
        if not chunk:
            return buffer
        buffer += chunk
    return buffer


def on_bus(faults, scenario):
    """Run `scenario(bus, reader, writer)` against a bus served over TCP."""

    async def main():
        bus = SchuecoBus(load_answers(ANSWERS), faults)
        server = await serve_schueco_tcp(bus, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        try:
            return await scenario(bus, reader, writer)
        finally:
            writer.close()
            server.close()
            await server.wait_closed()

    return asyncio.run(main())


def quick(**changes):
    faults = SchuecoFaults(delay=0.0)
    for key, value in changes.items():
        setattr(faults, key, value)
    return faults


def test_answers_cycle_and_carry_a_valid_checksum():
    async def scenario(bus, reader, writer):
        first = await ask(reader, writer, b"#010\r")
        second = await ask(reader, writer, b"#010\r")
        model = await ask(reader, writer, b"#029\r")
        return first, second, model

    first, second, model = on_bus(quick(), scenario)
    assert first.startswith(b"\n*010")
    assert payload(first, 1, "0") == "   1 296.9  0.00     0 227.1  0.00     0   1      0"
    assert payload(second, 1, "0") != payload(first, 1, "0")
    assert payload(model, 2, "9").split() == ["SG3502"]


def test_answers_wrap_around():
    async def scenario(bus, reader, writer):
        return [payload(await ask(reader, writer, b"#020\r"), 2, "0") for _ in range(5)]

    seen = on_bus(quick(), scenario)
    assert seen[4] == seen[0]


def test_unknown_address_command_and_silent_address_get_no_answer():
    async def scenario(bus, reader, writer):
        silent = [
            await ask(reader, writer, r, timeout=0.3) for r in (b"#070\r", b"#01v\r", b"#020\r")
        ]
        bus.faults.silent = set()  # morning: the device answers again
        return silent, await ask(reader, writer, b"#020\r")

    silent, morning = on_bus(quick(silent={2}), scenario)
    assert silent == [b"", b"", b""]
    assert payload(morning, 2, "0")


def test_corrupt_every_second_answer():
    async def scenario(bus, reader, writer):
        return await ask(reader, writer, b"#010\r"), await ask(reader, writer, b"#010\r")

    good, bad = on_bus(quick(corrupt="checksum", corrupt_every=2), scenario)
    payload(good, 1, "0")
    with pytest.raises(FrameError) as caught:
        payload(bad, 1, "0")
    assert caught.value.reason == "checksum"


def test_truncated_answer_has_no_end():
    async def scenario(bus, reader, writer):
        return await ask(reader, writer, b"#010\r", timeout=0.3)

    cut = on_bus(quick(corrupt="truncated", corrupt_every=1), scenario)
    assert cut.startswith(b"\n*010")
    assert frame_end(cut) is None


def test_answer_with_foreign_address():
    async def scenario(bus, reader, writer):
        return await ask(reader, writer, b"#010\r")

    foreign = on_bus(quick(corrupt="address", corrupt_every=1), scenario)
    with pytest.raises(FrameError) as caught:
        payload(foreign, 1, "0")
    assert caught.value.reason == "address"
    assert payload(foreign, 2, "0")  # a well-formed answer of another device


def test_garbage_before_request_is_skipped():
    async def scenario(bus, reader, writer):
        return await ask(reader, writer, b"\x00zz#010\r")

    assert payload(on_bus(quick(), scenario), 1, "0")


def test_broken_request_is_ignored_and_the_next_one_answered():
    async def scenario(bus, reader, writer):
        broken = await ask(reader, writer, b"#0x0\r", timeout=0.3)
        return broken, await ask(reader, writer, b"#010\r")

    broken, good = on_bus(quick(), scenario)
    assert broken == b""
    assert payload(good, 1, "0")


def test_delay_before_the_answer():
    async def scenario(bus, reader, writer):
        start = time.monotonic()
        answer = await ask(reader, writer, b"#019\r")
        return answer, time.monotonic() - start

    answer, took = on_bus(quick(delay=0.2), scenario)
    assert payload(answer, 1, "9")
    assert took >= 0.15  # the delay is 0.2; a Windows timer is coarse (15 ms) and may be early


@pytest.mark.parametrize(
    "text",
    [
        "0: {'0': ['1']}\n",
        "100: {'0': ['1']}\n",
        "1: {'0': []}\n",
        "1: {'0': [1]}\n",
        "1: {'00': ['1']}\n",
        '1: {"0": ["a\\rb"]}\n',  # a CR inside an answer
        "[1, 2]\n",
        "1: [1]\n",
        "1: {'0': ['ä']}\n",
        "{{\n",
    ],
)
def test_load_answers_rejects_bad_files(tmp_path, text):
    path = tmp_path / "answers.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError):
        load_answers(path)


def test_load_answers_of_the_fixture():
    answers = load_answers(ANSWERS)
    assert sorted(answers) == [1, 2]
    assert answers[1]["9"] == [" SG3502"]


def child_env():
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join(
        [str(ROOT / "src"), str(ROOT), *filter(None, [env.get("PYTHONPATH")])]
    )
    return env


def start_cli(*args):
    process = subprocess.Popen(
        [sys.executable, "-m", "confluxius.simulator", "schueco", "--answers", str(ANSWERS), *args],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=child_env(),
        text=True,
    )
    line = process.stdout.readline()
    if not line:
        process.kill()
        raise AssertionError(process.stderr.read())
    return process, json.loads(line)


def test_cli_tcp_answers():
    process, info = start_cli("--tcp", "--port", "0", "--delay", "0")
    try:

        async def main():
            reader, writer = await asyncio.open_connection(info["host"], info["port"])
            try:
                return await ask(reader, writer, b"#029\r")
            finally:
                writer.close()

        assert payload(asyncio.run(main()), 2, "9").split() == ["SG3502"]
    finally:
        process.kill()
        process.wait(5)


def test_cli_needs_exactly_one_of_tcp_and_pty():
    result = subprocess.run(
        [sys.executable, "-m", "confluxius.simulator", "schueco", "--answers", str(ANSWERS)],
        capture_output=True,
        check=False,
        env=child_env(),
        timeout=30,
    )
    assert result.returncode == 2


@pytest.mark.skipif(sys.platform == "win32", reason="pty needs POSIX")
def test_cli_pty_answers():
    import termios
    import tty

    process, info = start_cli("--pty", "--delay", "0")
    try:
        fd = os.open(info["path"], os.O_RDWR | os.O_NOCTTY)
        try:
            tty.setraw(fd)
            termios.tcflush(fd, termios.TCIOFLUSH)
            os.write(fd, b"#010\r")
            buffer = b""
            end = time.monotonic() + 5
            while frame_end(buffer) is None and time.monotonic() < end:
                time.sleep(0.02)
                try:
                    buffer += os.read(fd, 256)
                except BlockingIOError:
                    pass
            assert payload(buffer, 1, "0")
        finally:
            os.close(fd)
    finally:
        process.kill()
        process.wait(5)
