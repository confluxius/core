"""Records SMA Energy Meter packets from the multicast group into an anonymised file.

Usage: python tools/sma/em_capture.py [--seconds 10] [--interface ADDR] OUTFILE

One line per meter packet: the datagram as hex, with the serial number replaced by
1900000001, 1900000002, ... (one number per distinct serial, in order of appearance).
The tool only listens; it sends nothing. The port is shared, so a running confluxius or
evcc keeps receiving.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from confluxius.integrations.sma_energy_meter.protocol import parse
from confluxius.transports.multicast import MulticastTransport

GROUP = "239.12.255.254"
PORT = 9522
_SERIAL_AT = slice(20, 24)
_FIRST_FAKE = 1900000001


def _write(outfile: Path, lines: list[str]) -> None:
    outfile.write_text("".join(f"{line}\n" for line in lines))


async def capture(transport, seconds: float, outfile: Path) -> tuple[int, int]:
    """Listens for ``seconds`` and writes the lines; returns (packets, meters)."""
    fake: dict[int, int] = {}
    lines: list[str] = []
    await transport.open()
    try:
        deadline = time.monotonic() + seconds
        while (left := deadline - time.monotonic()) > 0:
            datagram = await transport.receive(left)
            telegram = parse(datagram) if datagram else None
            if telegram is None:
                continue
            number = fake.setdefault(telegram.serial, _FIRST_FAKE + len(fake))
            lines.append(
                (
                    datagram[: _SERIAL_AT.start]
                    + number.to_bytes(4, "big")
                    + datagram[_SERIAL_AT.stop :]
                ).hex()
            )
    finally:
        await transport.close(timeout=1.0)
    _write(outfile, lines)
    return len(lines), len(fake)


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--seconds", type=float, default=10.0)
    parser.add_argument("--interface", default="", help="local address of the network interface")
    parser.add_argument("outfile", type=Path)
    args = parser.parse_args(argv)
    transport = MulticastTransport(GROUP, PORT, args.interface)
    try:
        packets, meters = asyncio.run(capture(transport, args.seconds, args.outfile))
    except OSError as exc:
        print(f"cannot listen on {GROUP}:{PORT} (error {exc.errno})", file=sys.stderr)
        return 1
    print(f"{packets} packets from {meters} meters written to {args.outfile}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
