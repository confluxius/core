"""Turn a raw SML capture into a small anonymised test fixture.

Usage: python -I tools/anonymize_sml.py [--keep] CAPTURE OUTPUT

The first three CRC-valid frames are kept. Every occurrence of the server id is
replaced, length-preserving, by ``0a 01 'XXX' 00 ...``; the manufacturer flag in
the value of 96.50.1*1 becomes ``XXX``. Message and transport CRCs are recomputed.
With ``--keep`` nothing is replaced but the CRCs are still recomputed.

This tool only reads the capture and writes the output file; it never opens a
serial port.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from confluxius.integrations.meter.anonymize import anonymize_sml_frame
from confluxius.integrations.meter.sml import SmlFramer

FRAMES = 3


def anonymize(data: bytes, keep: bool = False) -> bytes:
    frames = SmlFramer().feed(data)[:FRAMES]
    return b"".join(anonymize_sml_frame(frame, keep) for frame in frames)


def main(argv: list[str]) -> int:
    args = [a for a in argv if a != "--keep"]
    keep = len(args) != len(argv)
    if len(args) != 2:
        print("usage: anonymize_sml.py [--keep] CAPTURE OUTPUT", file=sys.stderr)
        return 2
    out = anonymize(Path(args[0]).read_bytes(), keep)
    if not out:
        print("no valid frame found", file=sys.stderr)
        return 1
    Path(args[1]).write_bytes(out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
