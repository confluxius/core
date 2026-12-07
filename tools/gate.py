"""Phase gate: compare a measurement with the budget of a reference device.

Usage: python tools/gate.py measurement.json --device pi2
Exit code 0 if every figure is within budget, 1 otherwise.
"""

from __future__ import annotations

import argparse
import json
import sys
import tomllib
from pathlib import Path

CHECKED = (
    "rss_mb",
    "cpu_median_percent",
    "cpu_max_10min_percent",
    "core_saturation_seconds",
    "lag_p99_ms",
    "lag_max_ms",
    "cold_start_seconds",
)


def check(measurement: dict, budget: dict) -> list[str]:
    """Return one line per violated or missing figure; an empty list passes."""
    failures = []
    for key in CHECKED:
        if key not in measurement:
            failures.append(f"{key}: not measured")
        elif measurement[key] > budget[key]:
            failures.append(f"{key}: {measurement[key]} exceeds the budget of {budget[key]}")
    return failures


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("measurement", type=Path)
    parser.add_argument("--device", required=True, choices=("pi2", "pi4"))
    parser.add_argument(
        "--budget", type=Path, default=Path(__file__).resolve().parents[1] / "budget.toml"
    )
    args = parser.parse_args(argv)

    measurement = json.loads(args.measurement.read_text(encoding="utf-8"))
    budget = tomllib.loads(args.budget.read_text(encoding="utf-8"))[args.device]
    failures = check(measurement, budget)
    for failure in failures:
        print(f"GATE FAILED {failure}")
    if not failures:
        over_target = measurement["rss_mb"] > budget["rss_target_mb"]
        note = " (above the RAM target)" if over_target else ""
        print(f"gate passed for {args.device}{note}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
