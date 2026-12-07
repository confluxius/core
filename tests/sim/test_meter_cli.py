import json
import os
import queue
import select
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from confluxius.integrations.meter.d0 import D0Framer, parse_d0
from confluxius.integrations.meter.sml import SmlFramer, parse_sml

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "meter"


def _read_for(path: str, seconds: float) -> bytes:
    fd = os.open(path, os.O_RDONLY | os.O_NOCTTY | os.O_NONBLOCK)
    data = b""
    try:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            if select.select([fd], [], [], 0.1)[0]:
                try:
                    data += os.read(fd, 4096)
                except BlockingIOError:
                    pass
    finally:
        os.close(fd)
    return data


@pytest.mark.skipif(sys.platform == "win32", reason="pseudo terminals are POSIX")
def test_meter_simulator_sends_a_valid_telegram_on_every_port():
    source = str(Path(__file__).resolve().parents[2] / "src")
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "confluxius.simulator",
            "meter",
            "--pty",
            "--telegrams",
            str(FIXTURES / "sml_basic.bin"),
            "--telegrams",
            str(FIXTURES / "d0_basic.txt"),
            "--interval",
            "0.5",
        ],
        stdout=subprocess.PIPE,
        text=True,
        env={
            **os.environ,
            "PYTHONPATH": os.pathsep.join(filter(None, [source, os.environ.get("PYTHONPATH")])),
        },
    )
    lines = queue.Queue()
    threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True).start()
    try:
        ports = json.loads(lines.get(timeout=20))["ports"]
        assert len(ports) == 2
        sml = SmlFramer().feed(_read_for(ports[0], 3.0))
        d0 = D0Framer().feed(_read_for(ports[1], 3.0))
        assert sml and parse_sml(sml[0]).values
        assert d0 and parse_d0(d0[0]).server_id == "TEST0001"
    finally:
        process.kill()
        process.communicate(timeout=10)
