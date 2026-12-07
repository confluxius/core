"""Measure what importing modules adds to the resident memory of this process.

Usage: python tools/import_cost.py starlette.applications uvicorn
Prints one JSON line with the growth in MB, the Python version and the machine.
The base load (json, asyncio, decimal, logging, yaml) is imported before measuring.
Needs psutil (development dependency).
"""

from __future__ import annotations

import argparse
import importlib
import json
import platform
import struct
import sys
from collections.abc import Sequence

BASE_MODULES = ("json", "asyncio", "decimal", "logging", "yaml")


def import_cost(modules: Sequence[str]) -> float:
    """Return the RSS growth in MB caused by importing `modules` in this process."""
    import psutil

    process = psutil.Process()
    for name in BASE_MODULES:
        importlib.import_module(name)
    growth = 0
    for name in modules:
        before = process.memory_info().rss
        importlib.import_module(name)
        growth += process.memory_info().rss - before
    return round(max(growth, 0) / 1_000_000, 1)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("modules", nargs="+", help="modules to import, in order")
    args = parser.parse_args(argv)
    try:
        import psutil  # noqa: F401
    except ImportError:
        print("psutil is required: pip install psutil", file=sys.stderr)
        return 2
    result = {
        "modules": args.modules,
        "rss_mb": import_cost(args.modules),
        "python": platform.python_version(),
        "machine": f"{platform.machine()}-{struct.calcsize('P') * 8}bit",
    }
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())
