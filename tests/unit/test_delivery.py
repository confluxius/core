"""How far a target has got that sends from the history, and which values it never gets."""

from dataclasses import replace
from datetime import UTC, datetime

import pytest
from test_history_export import A_ENERGY, A_POWER, B_POWER, A, B, chosen, run, spec
from test_plugin_context import discovery

from confluxius.config.validation import HISTORY_SCHEMA
from confluxius.core.delivery import delivery_of
from confluxius.core.registry import EntityOverrides
from confluxius.plugin_api.schema import validate
from confluxius.storage.history_policy import PolicyResolver
from confluxius.storage.history_settings import HistorySettings
from confluxius.storage.never_recorded import LIMIT, NeverRecorded

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
NOTHING = {
    "state": None,
    "cause": "",
    "last_success": None,
    "backlog_age_seconds": None,
    "gap": None,
}
SEEN = "2026-11-27T11:59:00+00:00"


# --- what a plugin says about itself -----------------------------------------------------------


def test_a_description_is_passed_on_field_by_field():
    described = {
        "state": "unreachable",
        "cause": "response_timeout",
        "last_success": SEEN,
        "backlog_since": "2026-11-27T11:55:00+00:00",
        "gap": ["2026-11-20T00:00:00+00:00", "2026-11-21T00:00:00+00:00"],
        "token": "t0ken-geheim",
        "url": "http://user:hunter2@host",
    }

    assert delivery_of(described, NOW) == {
        "state": "unreachable",
        "cause": "response_timeout",
        "last_success": SEEN,
        "backlog_age_seconds": 300,
        "gap": ["2026-11-20T00:00:00+00:00", "2026-11-21T00:00:00+00:00"],
    }


def test_nothing_described_is_state_none_not_ok():
    assert delivery_of({}, NOW) == NOTHING


@pytest.mark.parametrize(
    "state",
    [
        "starting",
        "ok",
        "unreachable",
        "login_refused",
        "unknown_target",
        "too_large",
        "rejected",
        "all_refused",
        "history_off",
        "resource_credentials",
    ],
)
def test_the_known_states_are_passed_on(state):
    assert delivery_of({"state": state}, NOW)["state"] == state


@pytest.mark.parametrize(
    ("described", "expected"),
    [
        ({"state": "fine"}, {"state": "unknown"}),
        ({"state": ["ok"]}, {"state": "unknown"}),
        ({"state": None}, {"state": "unknown"}),
        ({"counters": 3}, {"state": "unknown"}),
        ({"cause": "token t0ken-geheim"}, {"cause": ""}),
        ({"cause": "A" * 3}, {"cause": ""}),
        ({"cause": "a" * 41}, {"cause": ""}),
        ({"cause": "a" * 40}, {"cause": "a" * 40}),
        ({"cause": "http_503\n"}, {"cause": ""}),
        ({"cause": 7}, {"cause": ""}),
        ({"last_success": "2026-11-27T11:59:00"}, {"last_success": None}),
        ({"last_success": "gestern"}, {"last_success": None}),
        ({"last_success": 1_795_000_000}, {"last_success": None}),
        # whatever stands between date and time is not passed on
        ({"last_success": "2026-11-27X11:59:00+00:00"}, {"last_success": SEEN}),
        ({"backlog_since": "2026-11-27T11:00:00"}, {"backlog_age_seconds": None}),
        ({"backlog_since": {}}, {"backlog_age_seconds": None}),
        ({"gap": [SEEN]}, {"gap": None}),
        ({"gap": [SEEN, SEEN, SEEN]}, {"gap": None}),
        ({"gap": [SEEN, "morgen"]}, {"gap": None}),
        ({"gap": SEEN}, {"gap": None}),
        ({"gap": 2}, {"gap": None}),
    ],
)
def test_odd_descriptions_are_made_harmless(described, expected):
    found = delivery_of(described, NOW)

    assert {key: found[key] for key in expected} == expected
    assert set(found) == set(NOTHING)


def test_a_gap_that_ends_before_it_starts_is_none():
    early, late = "2026-11-20T10:00:00+00:00", "2026-11-21T11:00:00+00:00"

    assert delivery_of({"state": "ok", "gap": [late, early]}, NOW)["gap"] is None
    assert delivery_of({"state": "ok", "gap": [early, early]}, NOW)["gap"] == [early, early]


def test_the_backlog_age_is_never_negative():
    found = delivery_of({"state": "ok", "backlog_since": "2026-11-27T13:00:00+00:00"}, NOW)

    assert found["backlog_age_seconds"] == 0


# --- values the history never stores -------------------------------------------------------------


def resolver(*rules):
    values, found = validate(HISTORY_SCHEMA, {"rules": [dict(rule) for rule in rules]})
    assert not found, found

    class Counting(PolicyResolver):
        asked = 0

        def resolve(self, subject):
            Counting.asked += 1
            return super().resolve(subject)

    return Counting(HistorySettings.from_settings(values), lambda key: False)


def never(*patterns):
    return {"match": {"entities": list(patterns)}, "strategy": "never"}


def named(record):
    return record.display_name


def found_by(source, target="out", entry=None, language="en"):
    items, total = source.of(target, entry or {}, named, language)
    return [item["uid"] for item in items], total


def test_selected_values_the_history_never_stores_are_named(tmp_path):
    async def body(rig):
        rig.device()
        rig.device("B", ("power",))
        rig.exports.add("out", spec(chosen(A="all")))  # B is not selected
        power = rig.registry.entity(A_POWER).entity_id
        source = NeverRecorded(
            rig.exports, rig.registry, resolver(never(power, "*b*")), lambda uid: "sim"
        )

        items, total = source.of("out", {}, named, "en")

        assert total == 1
        assert items == [{"uid": A_POWER, "name": rig.registry.entity(A_POWER).display_name}]
        rig.registry.orphan_device(A)
        assert found_by(source) == ([], 0)
        assert B_POWER not in found_by(source)[0] and B != A

    run(tmp_path / "db", body)


def test_a_switched_off_value_is_not_called_never_recorded(tmp_path):
    async def body(rig):
        rig.device()
        rig.exports.add("out", spec())
        source = NeverRecorded(rig.exports, rig.registry, resolver(never("*")), lambda uid: "sim")
        assert found_by(source)[1] == 2

        record = rig.registry.entity(A_POWER)
        rig.registry.set_overrides(A_POWER, EntityOverrides(enabled=False))

        assert record.uid == A_POWER
        assert found_by(source) == ([A_ENERGY], 1)

    run(tmp_path / "db", body)


def test_the_values_of_a_removed_device_are_not_named(tmp_path):
    async def body(rig):
        rig.device()
        rig.exports.add("out", spec())
        source = NeverRecorded(rig.exports, rig.registry, resolver(never("*")), lambda uid: "sim")
        assert found_by(source)[1] == 2

        rig.registry.orphan_device(A)
        rig.exports.entities_removed([A_POWER, A_ENERGY])

        assert found_by(source) == ([], 0)

    run(tmp_path / "db", body)


def test_the_names_are_capped_and_counted(tmp_path):
    async def body(rig):
        rig.device("A", ("power",))
        one = discovery("A", ("power",)).entities[0]
        rig.registry.sync_entities(
            A, [replace(one, point=f"power{number:02d}") for number in range(LIMIT + 3)]
        )
        rig.exports.add("out", spec())
        source = NeverRecorded(rig.exports, rig.registry, resolver(never("*")), lambda uid: "sim")

        def backwards(record):  # the order is that of the names, not of the registry
            return f"{99 - int(record.description.point[5:] or 99):02d}"

        items, total = source.of("out", {}, backwards, "en")

        assert (len(items), LIMIT) == (LIMIT, 50)
        assert total == LIMIT + 3  # the first point is gone from the device and not counted
        assert [item["name"] for item in items] == sorted(item["name"] for item in items)

    run(tmp_path / "db", body)


def test_the_list_is_computed_once_until_registry_or_selection_change(tmp_path):
    async def body(rig):
        rig.device()
        rig.exports.add("out", spec())
        rules = resolver(never("*"))
        source = NeverRecorded(rig.exports, rig.registry, rules, lambda uid: "sim")
        assert found_by(source)[1] == 2
        asked = type(rules).asked

        assert found_by(source)[1] == 2
        assert type(rules).asked == asked

        rig.exports.set_selection("out", chosen(A=["power"]))
        assert found_by(source) == ([A_POWER], 1)

        rig.device("B", ("power",))
        rig.exports.set_selection("out", None)
        assert found_by(source)[1] == 3

        record = rig.registry.entity(B_POWER)
        rig.registry.set_overrides(B_POWER, replace(record.overrides, enabled=False))
        assert found_by(source)[1] == 2

    run(tmp_path / "db", body)


def test_a_target_made_anew_under_the_same_name_gets_its_own_list(tmp_path):
    async def body(rig):
        rig.device()
        rig.exports.add("out", spec(chosen(A="all")))
        source = NeverRecorded(rig.exports, rig.registry, resolver(never("*")), lambda uid: "sim")
        assert found_by(source)[1] == 2

        rig.exports.remove("out")
        assert found_by(source) == ([], 0)
        rig.exports.add("out", spec(chosen(A=["power"])))

        assert found_by(source) == ([A_POWER], 1)

    run(tmp_path / "db", body)


def test_the_file_filter_narrows_the_list(tmp_path):
    async def body(rig):
        rig.device()
        rig.exports.add("out", spec())
        source = NeverRecorded(rig.exports, rig.registry, resolver(never("*")), lambda uid: "sim")
        power = rig.registry.entity(A_POWER).entity_id

        assert found_by(source, entry={"settings": {"include": {"entities": [power]}}}) == (
            [A_POWER],
            1,
        )
        assert found_by(source, entry={"settings": {"exclude": {"entities": [power]}}}) == (
            [A_ENERGY],
            1,
        )

    run(tmp_path / "db", body)


def test_a_value_whose_owner_is_not_known_yet_waits_to_be_judged(tmp_path):
    """A filter by instance cannot be asked before the instance has registered its device;
    that can happen without any change of the registry, so such a list is not kept."""

    async def body(rig):
        rig.device()
        rig.exports.add("out", spec())
        owners = {}
        source = NeverRecorded(rig.exports, rig.registry, resolver(never("*")), owners.get)
        entry = {"settings": {"include": {"integrations": ["zaehler"]}}}

        assert found_by(source, entry=entry) == ([], 0)
        owners[A] = "zaehler"

        assert found_by(source, entry=entry)[1] == 2

    run(tmp_path / "db", body)


def test_a_target_the_history_does_not_know_has_no_list(tmp_path):
    async def body(rig):
        rig.device()
        source = NeverRecorded(rig.exports, rig.registry, resolver(never("*")), lambda uid: "sim")

        assert found_by(source, "nobody") == ([], 0)

    run(tmp_path / "db", body)
