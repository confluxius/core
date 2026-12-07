"""Anonymise raw answers of Shelly devices into test fixtures.

Usage: python tools/anonymize_shelly.py --in DIR --out DIR --device PREFIX=NAME [--device ...]

For every device the files `PREFIX-shelly.json`, `PREFIX-status.json` and
`PREFIX-settings.json` (generation 1) or `PREFIX-config.json` (generation 2) are read from
DIR and written to the output directory as `NAME_shelly.json`, `NAME_status.json` and
`NAME_settings.json` / `NAME_config.json`. Example: `--device a=gen2_plus1pm`.

Replaces MAC addresses (any case, with or without colons, also inside ids and host names),
IPv4 addresses (-> 192.0.2.x), device names, SSIDs, server names, credentials-like fields and
the location.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from confluxius.submission.anonymize_data import NUMBER_KEYS, TEXT_KEYS

_KINDS = ("shelly", "status", "settings", "config")

_MAC_COLON = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}(?![0-9A-Fa-f])")
_MAC_PLAIN = re.compile(r"(?<![0-9A-Fa-f])[0-9A-Fa-f]{12}(?![0-9A-Fa-f])")
_IPV4 = re.compile(r"(?<![0-9.])\d{1,3}(?:\.\d{1,3}){3}(?![0-9.])")
_FAKE_MAC = "AABBCCDDEEFF"


class _Anonymizer:
    def __init__(self) -> None:
        self._ips: dict[str, str] = {}

    def _mac(self, match: re.Match[str]) -> str:
        text = match.group(0)
        fake = (
            _FAKE_MAC
            if ":" not in text
            else ":".join(_FAKE_MAC[i : i + 2] for i in range(0, 12, 2))
        )
        return fake.lower() if text == text.lower() and text != text.upper() else fake

    def _ip(self, match: re.Match[str]) -> str:
        return self._ips.setdefault(match.group(0), f"192.0.2.{len(self._ips) + 1}")

    def text(self, value: str) -> str:
        value = _MAC_COLON.sub(self._mac, value)
        value = _MAC_PLAIN.sub(self._mac, value)
        return _IPV4.sub(self._ip, value)

    def walk(self, node: Any, key: str = "") -> Any:
        if isinstance(node, dict):
            return {k: self.walk(v, k) for k, v in node.items()}
        if isinstance(node, list):
            return [self.walk(v, key) for v in node]
        if isinstance(node, str):
            if node and key in TEXT_KEYS:
                return TEXT_KEYS[key]
            return self.text(node)
        if isinstance(node, float) and key in NUMBER_KEYS:
            return 0.0
        return node


def _device(text: str) -> tuple[str, str]:
    prefix, sep, name = text.partition("=")
    if not sep or not prefix or not name:
        raise argparse.ArgumentTypeError("expected PREFIX=NAME")
    return prefix, name


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Anonymise raw Shelly answers into fixtures.")
    parser.add_argument("--in", dest="source", type=Path, required=True)
    parser.add_argument("--out", dest="target", type=Path, required=True)
    parser.add_argument("--device", type=_device, action="append", required=True)
    args = parser.parse_args(argv)
    args.target.mkdir(parents=True, exist_ok=True)
    anonymizer = _Anonymizer()
    for prefix, name in args.device:
        for kind in _KINDS:
            source = args.source / f"{prefix}-{kind}.json"
            if not source.is_file():
                continue
            data = json.loads(source.read_text(encoding="utf-8"))
            text = json.dumps(anonymizer.walk(data), indent=2, ensure_ascii=False) + "\n"
            fixture = f"{name}_{kind}.json"
            (args.target / fixture).write_text(text, encoding="utf-8", newline="\n")
            print(f"wrote {fixture}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
