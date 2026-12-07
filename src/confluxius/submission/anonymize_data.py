"""Takes names of places, addresses, credentials and serial numbers out of HTTP answers and
Modbus registers."""

from __future__ import annotations

import ipaddress
import json
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from confluxius.submission.text import (
    HOST,
    IDENTIFIER,
    IPV4,
    LONG_NUMBER,
    MAC,
    MAIL,
    REMOVED,
    SECRET_NAMES,
    remove_words,
)

# keys whose value is always replaced, with what `tools/anonymize_shelly.py` puts there
TEXT_KEYS = {
    "name": "Test device",
    "ssid": "TestWLAN",
    "hostname": "shelly-test",
    "server": "server.example.invalid",
    "peer": "server.example.invalid",
    "user": "user",
    "username": "user",
    "pass": "secret",
    "password": "secret",
    "key": "secret",
    "pin_code": "000000",
    "client_id": "shelly-test",
    "topic_prefix": "shelly-test",
    "id": "shelly-test",  # only text ids (mqtt); numeric ids stay
}
NUMBER_KEYS = frozenset({"lat", "lon", "lng", "latitude", "longitude"})

# In a submission these often label measurements: only the rules for strings apply to them.
_LABEL_KEYS = frozenset({"name", "id", "client_id", "topic_prefix"})
_FORCED_KEYS = (frozenset(TEXT_KEYS) - _LABEL_KEYS) | NUMBER_KEYS
_FORCED_KEYS |= {"devicename", "friendlyname", "serial", "sn", "serialnumber", "uniqueid"}
# and every key that holds one of these words: `MqttHost`, `api_token`, `CustomName`
_FORCED_WORDS = (
    *SECRET_NAMES,
    *("host", "ssid", "topic", "location", "mqttclient", "serialn", "serial_n"),
    *("customname", "devicename", "friendlyname", "deviceid", "device_id"),
)

# what may be an IPv6 address; a time like `12:34:56` is told apart by parsing it
_IPV6 = re.compile(
    r"(?<![0-9a-z_:])[0-9a-f]{0,4}(?::[0-9a-f]{0,4}){2,7}(?:%\w+)?(?![0-9a-z_:])",
    re.ASCII | re.IGNORECASE,
)

_SUNSPEC_COMMON = 1
_SN_OFFSET, _SN_LENGTH = 52, 16  # from the base: marker, id, length, Mn, Md, Opt, Vr, SN
_BLANK = 0x5858  # "XX"
# models 11 to 19 describe the network: MAC, addresses, host names, PPP and modem data
_NETWORK_MODELS = range(11, 20)
_END_MODEL = 0xFFFF


def _ipv6(match: re.Match[str]) -> str:
    found = match.group(0)
    try:
        ipaddress.IPv6Address(found.partition("%")[0])
    except ValueError:
        return found
    return found if found == "::" else REMOVED


def _clean_text(text: str, known: Sequence[str]) -> str:
    """Addresses and the known words."""
    text = _IPV6.sub(_ipv6, remove_words(text, known))
    for pattern in (MAIL, MAC, IPV4):
        text = pattern.sub(REMOVED, text)
    return text


def _clean_value(text: str, known: Sequence[str]) -> str:
    return HOST.sub(REMOVED, _clean_key(text, known))


def _clean_key(text: str, known: Sequence[str]) -> str:
    """No host names here: keys like `meter.power` name measurements."""
    text = _clean_text(text, known)
    return LONG_NUMBER.sub(REMOVED, IDENTIFIER.sub(REMOVED, text))


def _forced(key: str) -> bool:
    lowered = key.lower()
    if lowered in _LABEL_KEYS:
        return False
    return (
        lowered in _FORCED_KEYS
        or lowered.rstrip("0123456789") in _FORCED_KEYS
        or lowered.endswith("serial")  # `inverter_serial`, but not `SerialConfig`
        or any(word in lowered for word in _FORCED_WORDS)
    )


def _walk(node: Any, forced: bool, known: Sequence[str]) -> Any:
    if isinstance(node, dict):
        result: dict[str, Any] = {}
        for key, value in node.items():
            clean = name = _clean_key(key, known)
            number = 1
            while name in result:  # two removed keys must not swallow one another
                number += 1
                name = f"{clean} {number}"
            result[name] = _walk(value, forced or _forced(key), known)
        return result
    if isinstance(node, list):
        return [_walk(value, forced, known) for value in node]
    if isinstance(node, str):
        return REMOVED if forced and node else _clean_value(node, known)
    if forced and isinstance(node, int | float) and not isinstance(node, bool):
        return 0
    return node


def anonymize_body(body: bytes, content_type: str, *, known: Sequence[str] = ()) -> str | None:
    """The anonymised answer as text; None for what cannot be checked."""
    if b"\x00" in body:
        return None
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError:
        if not content_type.strip().lower().startswith("text/"):
            return None
        text = body.decode("latin-1")
    try:
        document = json.loads(text)
    except (ValueError, RecursionError):
        return _clean_text(text, known)
    try:
        return json.dumps(_walk(document, False, known), ensure_ascii=False)
    except RecursionError:
        return None


def is_json(text: str) -> bool:
    try:
        json.loads(text)
    except (ValueError, RecursionError):
        return False
    return True


@dataclass(frozen=True, slots=True)
class Span:
    """Registers of one table: `holding` or `input`."""

    table: str
    start: int
    count: int

    def covers(self, table: str, address: int) -> bool:
        return table == self.table and self.start <= address < self.start + self.count


def _values(blocks: list[dict]) -> dict[str, dict[int, int]]:
    """Table -> address -> register of every block that was read."""
    tables: dict[str, dict[int, int]] = {}
    for block in blocks:
        for offset, register in enumerate(block.get("registers", ())):
            tables.setdefault(block["table"], {})[block["start"] + offset] = register
    return tables


def _runs(values: dict[int, int]) -> list[list[int]]:
    """The addresses in runs of neighbours."""
    runs: list[list[int]] = []
    for address in sorted(values):
        if runs and runs[-1][-1] == address - 1:
            runs[-1].append(address)
        else:
            runs.append([address])
    return runs


def _identifiers(values: dict[int, int]) -> dict[int, int]:
    """Address -> new register, for every register that holds part of a long identifier
    written as text, in either byte order."""
    changed: dict[int, int] = {}
    for run in _runs(values):
        for order in ((8, 0), (0, 8)):  # the shifts of the first and the second character
            text = "".join(chr(values[a] >> shift & 0xFF) for a in run for shift in order)
            for pattern in (MAIL, MAC, IPV4, HOST, IDENTIFIER, LONG_NUMBER):
                for match in pattern.finditer(text):
                    for at in range(match.start(), match.end()):
                        address, shift = run[at // 2], order[at % 2]
                        register = changed.get(address, values[address])
                        changed[address] = register & ~(0xFF << shift) | ord("X") << shift
    return changed


def _serial_field(values: dict[int, int], base: int) -> dict[int, int]:
    """The serial number of SunSpec model 1, however short it is."""
    if values.get(base + 2) != _SUNSPEC_COMMON:
        return {}
    field = range(base + _SN_OFFSET, base + _SN_OFFSET + _SN_LENGTH)
    return {address: _BLANK for address in field if values.get(address)}


def _models(values: dict[int, int], base: int) -> list[tuple[int, int, int]]:
    """`(model, first address, length)` of the SunSpec chain, as far as its heads were read."""
    models = []
    at = base + 2
    while at in values and at + 1 in values and values[at] != _END_MODEL:
        model, length = values[at], values[at + 1]
        models.append((model, at + 2, length))
        at += 2 + length
    return models


def sunspec_models(blocks: list[dict], base: int) -> list[int]:
    return [model for model, _, _ in _models(_values(blocks).get("holding", {}), base)]


def _network_fields(values: dict[int, int], base: int) -> dict[int, int]:
    return {
        address: _BLANK
        for model, start, length in _models(values, base)
        if model in _NETWORK_MODELS
        for address in range(start, start + length)
        if values.get(address)
    }


def anonymize_registers(
    blocks: list[dict],
    *,
    sunspec_base: int | None,
    blank: Sequence[Span] = (),
    keep: Sequence[Span] = (),
) -> tuple[list[dict], list[str]]:
    """New blocks, and the replaced stretches as `table:start:count`. `blank` is overwritten
    in any case, `keep` stays as it was read."""
    replaced: list[str] = []
    new: dict[str, dict[int, int]] = {}
    for table, values in _values(blocks).items():
        changed = _identifiers(values)
        if table == "holding" and sunspec_base is not None:
            changed |= _serial_field(values, sunspec_base)
            changed |= _network_fields(values, sunspec_base)
        changed |= {a: _BLANK for a in values if any(s.covers(table, a) for s in blank)}
        changed = {
            address: register
            for address, register in changed.items()
            if register != values[address] and not any(s.covers(table, address) for s in keep)
        }
        new[table] = values | changed
        replaced += [f"{table}:{run[0]}:{len(run)}" for run in _runs(changed)]
    result = [
        block
        if "registers" not in block
        else {
            **block,
            "registers": [
                new[block["table"]][block["start"] + offset]
                for offset in range(len(block["registers"]))
            ],
        }
        for block in blocks
    ]
    return result, replaced
