import json

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.core.processing import width
from confluxius.plugin_api.profile import (
    DeviceProfile,
    ProfileIdentify,
    ProfilePoint,
    ProfileVariant,
    Verification,
)
from confluxius.plugin_api.vocabulary import EntityDescription
from confluxius.plugins.discovery import BUILTIN_ROOT, find_plugins
from confluxius.plugins.profiles import load_profile
from confluxius.plugins.raw_values import raw_values_block

U32 = {"decode": {"type": "u32"}}
S16 = {"decode": {"type": "s16"}}


def _point(name, stages=U32, *, entity=True, unit="W"):
    described = (
        EntityDescription(
            point=name,
            name="entity.x",
            entity_type="sensor",
            measurement_class="power",
            unit=unit,
        )
        if entity
        else None
    )
    return ProfilePoint(name=name, entity=described, stages=stages)


def _profile(points, addresses, *, addressing="register", options=None, serial=None):
    variant = ProfileVariant(
        name="v",
        transport="modbus",
        points=addresses,
        addressing=addressing,
        options=options or {},
    )
    profile = DeviceProfile(
        key="p",
        manufacturer="m",
        model="x",
        firmware_from=None,
        firmware_to=None,
        verification=Verification.UNVERIFIED,
        points={point.name: point for point in points},
        variants={"v": variant},
        test_cases=(),
        defaults={"byte_order": "big", "word_order": "big"},
        identify=ProfileIdentify(serial_point=serial) if serial else None,
    )
    return profile, variant


def _outcome(raw, value="1", *, decoded=None, quality="valid", reason=None, steps=None):
    if steps is None:
        steps = [{"stage": "decode", "value_type": "decimal", "value": decoded or value}]
    return {
        "raw": raw,
        "truncated": False,
        "steps": steps,
        "value_type": "decimal",
        "value": value,
        "quality": quality,
        "reason": reason,
    }


def _item(points, requests=(), *, error=None):
    return {
        "group": "main",
        "started_at": "2026-12-12T09:00:05Z",
        "error": error,
        "points": points,
        "requests": [
            {"key": key, "points": list(names), "result": result} for key, names, result in requests
        ],
    }


def _rows(block):
    return {row["point"]: row for row in block["points"]}


def test_register_point_has_address_type_raw_and_decoded():
    profile, variant = _profile(
        [_point("ac_power")], {"ac_power": {"table": "holding", "address": 40}}
    )
    block = raw_values_block(profile, variant, [_item({"ac_power": _outcome([0, 4320], "4320")})])
    row = _rows(block)["ac_power"]
    assert row["address"] == {"table": "holding", "address": 40, "width": 2}
    assert (row["decode"], row["raw"], row["raw_kind"]) == ("u32", [0, 4320], "words")
    assert (row["decoded"], row["value"], row["role"]) == ("4320", "4320", "measured")
    assert (row["unit"], row["group"]) == ("W", "main")
    assert (block["profile"], block["variant"], block["addressing"]) == ("p", "v", "register")
    assert block["defaults"] == {"byte_order": "big", "word_order": "big"}


@pytest.mark.parametrize(
    ("addressing", "address", "options", "raw", "expected", "kind"),
    [
        (
            "path",
            {"path": "A.B"},
            {"request": "/pages/getinformation.php?export&meterindex=1"},
            "12.5",
            {"request": "/pages/getinformation.php", "path": "A.B"},
            "number",
        ),
        (
            "field",
            {"command": "QPIGS", "field": 3},
            {},
            "230.0",
            {"command": "QPIGS", "field": 3, "char": None},
            "number",
        ),
        (
            "offset",
            {"command": "90", "offset": 4},
            {},
            "0f3c",
            {"command": "90", "offset": 4, "width": 4},
            "bytes",
        ),
        ("elsewhere", {"x": 1}, {}, "B", None, "text"),
    ],
)
def test_each_addressing_has_its_address(addressing, address, options, raw, expected, kind):
    profile, variant = _profile(
        [_point("a")], {"a": address}, addressing=addressing, options=options
    )
    row = _rows(raw_values_block(profile, variant, [_item({"a": _outcome(raw)})]))["a"]
    assert row["address"] == expected
    assert row["raw_kind"] == kind


@pytest.mark.parametrize(
    ("key", "shown"),
    [
        ("/pages/getinformation.php?export&meterindex=1", "/pages/getinformation.php"),
        ("http://host.local/x?y=1", "/x"),
        ("//host.example/x", "/x"),
        ("192.168.1.5/x", "/x"),
        ("user:secret@host:80/x", "/x"),
        ("pages/a.php", "pages/a.php"),
    ],
)
def test_the_query_never_leaves(key, shown):
    profile, variant = _profile(
        [_point("a")], {"a": {"path": "A", "request": key}}, addressing="path"
    )
    block = raw_values_block(profile, variant, [_item({"a": _outcome("1")}, [(key, ["a"], "ok")])])
    text = json.dumps(block)
    assert "meterindex" not in text and "?" not in text and "host.local" not in text
    assert block["groups"][0]["requests"] == [{"request": shown, "points": ["a"], "result": "ok"}]


def test_helpers_only_when_referenced():
    points = [
        _point("ac_power", {"decode": {"type": "u32"}, "combine": {"op": "pow10", "with": "sf"}}),
        _point("sf", S16, entity=False),
        _point("unused", S16, entity=False),
        _point("total", {"formula": {"expr": "part * 2"}}),
        _point("part", {"formula": {"expr": "base + 1"}}, entity=False),
        _point("base", S16, entity=False),
    ]
    addresses = {point.name: {"address": n * 10} for n, point in enumerate(points)}
    profile, variant = _profile(points, addresses)
    run = _item({point.name: _outcome([1]) for point in points})
    rows = _rows(raw_values_block(profile, variant, [run]))
    assert set(rows) == {"ac_power", "sf", "total", "part", "base"}
    assert rows["sf"]["role"] == "helper" and rows["base"]["role"] == "helper"


def test_formula_point_is_computed_without_raw():
    profile, variant = _profile(
        [
            _point("power", {"decode": {"type": "u16"}, "formula": {"expr": "voltage * current"}}),
            _point("voltage", S16),
            _point("current", S16),
        ],
        {"power": {"address": 1}, "voltage": {"address": 2}, "current": {"address": 3}},
    )
    run = _item({"power": _outcome([7], "1250")})
    row = _rows(raw_values_block(profile, variant, [run]))["power"]
    assert (row["role"], row["raw"], row["raw_kind"]) == ("computed", None, "none")
    assert row["refs"] == ["current", "voltage"]
    assert row["value"] == "1250"


def test_a_postprocessed_point_says_so():
    profile, variant = _profile(
        [_point("a", {"decode": {"type": "u16"}, "postprocess": True})], {"a": {"address": 1}}
    )
    row = _rows(raw_values_block(profile, variant, [_item({"a": _outcome([5], "5")})]))["a"]
    assert (row["role"], row["raw"]) == ("postprocess", [5])


def test_text_point_keeps_its_value_but_not_its_raw():
    profile, variant = _profile(
        [_point("name", {"decode": {"type": "string"}}, unit=None)],
        {"name": {"address": 30, "length": 16}},
    )
    run = _item({"name": _outcome([0x4142], "AB")})
    block = raw_values_block(profile, variant, [run])
    row = _rows(block)["name"]
    assert (row["raw"], row["raw_kind"], row["value"]) == (None, "text_withheld", "AB")
    assert row["address"]["width"] == 16
    assert "16706" not in json.dumps(block)


def test_implausible_shows_the_last_stage():
    profile, variant = _profile([_point("a")], {"a": {"address": 1}})
    steps = [
        {"stage": "decode", "value_type": "decimal", "value": "5002"},
        {"stage": "plausible", "value_type": "decimal", "value": "5.002E+3"},
    ]
    outcome = _outcome([0, 5002], "10", quality="implausible", reason="out_of_range", steps=steps)
    row = _rows(raw_values_block(profile, variant, [_item({"a": outcome})]))["a"]
    assert (row["value"], row["decoded"], row["reason"]) == ("5002", "5002", "out_of_range")


def test_unread_point_comes_from_the_requests():
    profile, variant = _profile([_point("a")], {"a": {"address": 1}})
    run = _item({}, [("holding:1", ["a"], "response_timeout")], error="response_timeout")
    block = raw_values_block(profile, variant, [run])
    row = _rows(block)["a"]
    assert (row["raw"], row["raw_kind"], row["value"], row["quality"]) == (None, "none", None, None)
    assert block["groups"][0]["error"] == "response_timeout"


def test_waiting_groups_are_named():
    profile, variant = _profile([_point("a")], {"a": {"address": 1}})
    block = raw_values_block(profile, variant, [], waiting=["daily"])
    assert block["groups"] == [
        {"group": "daily", "started_at": None, "error": None, "requests": []}
    ]


def _bundled_with_serial():
    catalog = default_catalog()
    found = []
    candidates = find_plugins([BUILTIN_ROOT])
    for candidate in candidates:
        for path in sorted((candidate.directory / "profiles").glob("*.yaml")):
            profile, _ = load_profile(path, catalog, allow_unverified=True)
            if profile is None or profile.identify is None or not profile.identify.serial_point:
                continue
            found += [(profile, variant) for variant in profile.variants.values()]
    return found


def _made_up_raw(number, point, variant):
    """A raw value of the right shape that can be found again in the answer."""
    decode = point.stages.get("decode") or {"type": "u16"}
    address = variant.points[point.name]
    if decode["type"] == "string":
        return f"SECRET{number:04d}", f"SECRET{number:04d}"
    if variant.addressing == "register":
        words = [40000 + number] * width(variant.addressing, decode, address)
        return words, json.dumps(words)
    if variant.addressing == "offset":
        data = f"ab{number:04x}cd"
        return data, data
    return f"{70000 + number}.5", f"{70000 + number}.5"


def test_serial_point_never_appears_in_any_bundled_profile():
    bundled = _bundled_with_serial()
    assert len(bundled) >= 6
    for profile, variant in bundled:
        serial = profile.identify.serial_point
        if serial not in variant.points:
            continue
        points, marker = {}, ""
        for number, name in enumerate(n for n in profile.points if n in variant.points):
            raw, shown = _made_up_raw(number, profile.points[name], variant)
            points[name] = _outcome(raw, "1")
            if name == serial:
                marker = shown.strip("[]")
                points[name] = _outcome(raw, shown)
        run = _item(points, [("all", list(points), "ok")])
        block = raw_values_block(profile, variant, [run])
        assert serial not in _rows(block), (profile.key, variant.name)
        assert marker not in json.dumps(block), (profile.key, variant.name)
        assert block["withheld"] >= 1


def test_the_serial_point_is_not_named_among_the_points_of_a_request():
    profile, variant = _profile(
        [_point("a"), _point("sn", entity=False)],
        {"a": {"address": 1}, "sn": {"address": 2}},
        serial="sn",
    )
    item = _item({"a": _outcome("1")}, [("holding:1", ["a", "sn"], "ok")])
    block = raw_values_block(profile, variant, [item])
    assert block["groups"][0]["requests"][0]["points"] == ["a"]
    assert block["withheld"] == 1
