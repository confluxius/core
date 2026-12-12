"""The raw values of the last runs of a device, prepared for a feedback report.

A pure function like `profile_check_block`: it takes the runs in the form of the diagnostics
and keeps back what must not leave the home: the serial number, the content of text points and
the query of an HTTP request. The user interface only formats what it gets."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from decimal import Decimal, InvalidOperation
from typing import Any

from confluxius.core.processing import references, width
from confluxius.plugin_api.profile import DeviceProfile, ProfilePoint, ProfileVariant
from confluxius.plugins.profile_check import stage_value

ROLE_MEASURED = "measured"
ROLE_HELPER = "helper"
ROLE_COMPUTED = "computed"
ROLE_POSTPROCESS = "postprocess"

Address = Mapping[str, Any]
Options = Mapping[str, Any]


def _path_only(target: str) -> str:
    """A request without its query and without a host: also one written without a scheme, as
    `//host/x`, `192.168.1.5/x` or `user:secret@host/x` in a changed profile file."""
    path = target.split("?", 1)[0]
    if "://" in path:
        path = "//" + path.split("://", 1)[1]
    if path.startswith("//"):
        first, rest = path[2:], ""
        if "/" in first:
            first, rest = first.split("/", 1)
        return f"/{rest}"
    first, slash, rest = path.partition("/")
    if slash and ("." in first or ":" in first):
        return f"/{rest}"
    return path


def _register_address(point: ProfilePoint, address: Address, options: Options) -> dict[str, Any]:
    decode = point.stages.get("decode")
    return {
        "table": address.get("table", "holding"),
        "address": address.get("address"),
        "width": None if decode is None else width("register", decode, address),
    }


def _path_address(point: ProfilePoint, address: Address, options: Options) -> dict[str, Any]:
    request = address.get("request") or options.get("request") or ""
    return {"request": _path_only(str(request)), "path": address.get("path")}


def _field_address(point: ProfilePoint, address: Address, options: Options) -> dict[str, Any]:
    return {name: address.get(name) for name in ("command", "field", "char")}


def _offset_address(point: ProfilePoint, address: Address, options: Options) -> dict[str, Any]:
    decode = point.stages.get("decode")
    return {
        "command": address.get("command"),
        "offset": address.get("offset"),
        "width": None if decode is None else width("offset", decode, address),
    }


_ADDRESS: dict[str, Callable[[ProfilePoint, Address, Options], dict[str, Any]]] = {
    "register": _register_address,
    "path": _path_address,
    "field": _field_address,
    "offset": _offset_address,
}


def _address(point: ProfilePoint, variant: ProfileVariant) -> dict[str, Any] | None:
    address = variant.points.get(point.name)
    build = _ADDRESS.get(variant.addressing)
    if address is None or build is None:
        return None
    return build(point, address, variant.options)


def _is_number(text: str) -> bool:
    try:
        return Decimal(text).is_finite()
    except InvalidOperation:
        return False


def _raw_kind(raw: object, addressing: str) -> str:
    if raw is None:
        return "none"
    if isinstance(raw, list):
        return "bits" if raw and isinstance(raw[0], bool) else "words"
    if addressing == "offset" and isinstance(raw, str):
        return "bytes"
    return "number" if _is_number(str(raw)) else "text"


def _role(point: ProfilePoint) -> str:
    if "formula" in point.stages:
        return ROLE_COMPUTED
    if point.stages.get("postprocess"):
        return ROLE_POSTPROCESS
    return ROLE_HELPER if point.entity is None else ROLE_MEASURED


def _decode_type(point: ProfilePoint) -> str | None:
    decode = point.stages.get("decode")
    return None if decode is None else decode.get("type")


def _final_value(outcome: Mapping[str, Any]) -> Any:
    """The end value; of an implausible point what the device sent, not the last valid value."""
    if outcome.get("quality") == "implausible":
        return stage_value(outcome, None)
    return outcome.get("value")


def _row(
    point: ProfilePoint, variant: ProfileVariant, group: str, outcome: Mapping[str, Any] | None
) -> dict[str, object]:
    outcome = outcome or {}
    role = _role(point)
    decode = _decode_type(point)
    raw = outcome.get("raw")
    kind = _raw_kind(raw, variant.addressing)
    if decode == "string" and kind != "none":
        raw, kind = None, "text_withheld"  # any text can sit in there, a serial number too
    if role == ROLE_COMPUTED:
        raw, kind = None, "none"  # its own address is a placeholder
    read = bool(outcome)
    return {
        "point": point.name,
        "group": group,
        "role": role,
        "address": _address(point, variant),
        "decode": decode,
        "raw": raw,
        "raw_kind": kind,
        "truncated": bool(outcome.get("truncated")),
        "decoded": stage_value(outcome, "decode") if read else None,
        "value": _final_value(outcome) if read else None,
        "unit": None if point.entity is None else point.entity.unit,
        "quality": outcome.get("quality"),
        "reason": outcome.get("reason"),
        "refs": sorted(references(point.stages)),
    }


def _referenced(profile: DeviceProfile, roots: Sequence[str]) -> set[str]:
    """The points the shown ones are computed from, over any number of steps."""
    found: set[str] = set()
    waiting = list(roots)
    while waiting:
        point = profile.points.get(waiting.pop())
        if point is None:
            continue
        new = references(point.stages) - found
        found |= new
        waiting.extend(new)
    return found


def _candidates(profile: DeviceProfile, item: Mapping[str, Any]) -> list[str]:
    """The points of a run, read or asked for, in the order of the profile."""
    named = set(item.get("points") or {})
    for request in item.get("requests") or []:
        named.update(request.get("points") or [])
    return [name for name in profile.points if name in named]


def _group(item: Mapping[str, Any], addressing: str, serial: str | None) -> dict[str, object]:
    requests = []
    for request in item.get("requests") or []:
        key = str(request.get("key"))
        if addressing == "path":
            key = _path_only(key)
        requests.append(
            {
                "request": key,
                "points": [name for name in request.get("points") or [] if name != serial],
                "result": request.get("result"),
            }
        )
    return {
        "group": item.get("group"),
        "started_at": item.get("started_at"),
        "error": item.get("error"),
        "requests": requests,
    }


def raw_values_block(
    profile: DeviceProfile,
    variant: ProfileVariant,
    items: Sequence[Mapping[str, Any]],
    *,
    waiting: Sequence[str] = (),
) -> dict[str, object]:
    """One block of the report: the groups with the result of each request, and one row per
    point. `items` are runs as the diagnostics show them; `waiting` names the groups that have
    not run yet."""
    serial = None if profile.identify is None else profile.identify.serial_point
    candidates = [(item, _candidates(profile, item)) for item in items]
    roots = [
        name
        for _, names in candidates
        for name in names
        if name != serial and profile.points[name].entity is not None
    ]
    shown = set(roots) | _referenced(profile, roots)
    shown.discard(serial or "")
    rows = [
        _row(profile.points[name], variant, item.get("group"), (item.get("points") or {}).get(name))
        for item, names in candidates
        for name in names
        if name in shown
    ]
    groups = [_group(item, variant.addressing, serial) for item in items]
    groups += [
        {"group": name, "started_at": None, "error": None, "requests": []} for name in waiting
    ]
    return {
        "profile": profile.key,
        "variant": variant.name,
        "addressing": variant.addressing,
        "defaults": dict(profile.defaults),
        "groups": groups,
        "points": rows,
        "withheld": sum(serial in names for _, names in candidates),
    }
