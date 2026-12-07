"""Settings of an output, the live ControlState and the way back to an older version.

What matters here: nothing is ever switchable that the user did not release."""

import copy

import pytest

from confluxius.core.outputs import (
    ATTACHED,
    ControlState,
    OutputSetting,
    attached_choices,
    keep_stricter,
    outdated_releases,
    releases_of,
)
from confluxius.plugin_api import OutputKind

HOF = ("hof", "dev1", "relay_0")


def allow(attached="socket", **more):
    return {"allowed": True, "attached": attached, "layout": 2, **more}


def instance(ident="hof", **outputs):
    return {"id": ident, "plugin": "shelly", "devices": {"dev1": {"outputs": outputs}}}


def content(*integrations, active=None):
    built = {"integrations": list(integrations)}
    if active is not None:
        built["control"] = {"active": active}
    return built


def started(config, yaml=None):
    return ControlState.at_start(config, {} if yaml is None else yaml)


# --- what is attached ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "choices"),
    [
        (OutputKind.SWITCH, ("light", "socket", "door", "other")),
        (OutputKind.LIGHT, ("light", "socket", "door", "other")),
        (OutputKind.ROLLER, ("cover", "door", "other")),
        (OutputKind.VALUE, ("other",)),
    ],
)
def test_the_choices_of_each_kind(kind, choices):
    assert attached_choices(kind) == choices
    assert set(choices) <= set(ATTACHED)


def test_a_kind_nobody_knows_has_no_choices():
    assert attached_choices("thermostat") == ()


# --- one setting --------------------------------------------------------------------------


def test_a_release_without_layout_allows_nothing():
    setting = OutputSetting.from_entry({"allowed": True, "attached": "socket"})
    assert setting.allowed is False
    assert setting.withdrawn is True
    assert setting.attached == "socket"


def test_a_release_with_layout_2_allows():
    setting = OutputSetting.from_entry({"allowed": True, "attached": "socket", "layout": 2})
    assert setting.allowed is True
    assert setting.withdrawn is False


@pytest.mark.parametrize("layout", [True, "2", 2.0, 1, 3, None, [2]])
def test_layout_true_or_text_is_no_layout(layout):
    setting = OutputSetting.from_entry({"allowed": True, "attached": "socket", "layout": layout})
    assert setting.allowed is False
    assert setting.withdrawn is True


def test_a_locked_entry_needs_no_layout():
    setting = OutputSetting.from_entry({"allowed": False, "attached": "socket", "name": "A"})
    assert setting == OutputSetting(attached="socket", name="A")


def test_a_yaml_instance_needs_no_layout():
    state = started(
        content(instance("hof", relay_0={"allowed": True, "attached": "socket"}), active=True),
        yaml={"integrations": [{"id": "hof"}]},
    )
    assert state.allows(HOF, OutputKind.SWITCH) is True


def test_a_version_without_layout_locks_a_database_instance():
    state = started(content(instance(relay_0=allow()), active=True))
    assert state.allows(HOF, OutputKind.SWITCH) is True
    state.apply_version(
        content(instance(relay_0={"allowed": True, "attached": "socket"}), active=True)
    )
    assert state.allows(HOF, OutputKind.SWITCH) is False
    assert state.setting(HOF).withdrawn is True


def test_going_back_keeps_an_old_release_locked():
    old = content(instance(relay_0={"allowed": True, "attached": "socket"}))
    result = go_back(old, content(instance(relay_0=allow())))
    assert releases_of(result["integrations"])[HOF].allowed is False


def test_outdated_releases_lists_only_database_instances():
    old = {"allowed": True, "attached": "socket"}
    integrations = [
        instance("hof", relay_0=old, relay_1=allow(), relay_2={"allowed": False}),
        instance("yaml", relay_0=old),
        instance("done", relay_0={**old, "withdrawn": True}),
    ]
    assert outdated_releases(integrations, yaml_instances=frozenset({"yaml"})) == [HOF]
    assert outdated_releases("nothing") == []


@pytest.mark.parametrize("allowed", [False, None, 1, "true", "yes", [True], {"a": 1}])
def test_only_true_allows(allowed):
    setting = OutputSetting.from_entry({"allowed": allowed, "attached": "socket"})
    assert setting.allowed is False
    assert setting.attached == "socket"


@pytest.mark.parametrize("raw", [None, True, "allowed", ["allowed"], 1, {}])
def test_an_entry_that_says_nothing_is_locked(raw):
    assert OutputSetting.from_entry(raw) == OutputSetting()
    assert OutputSetting().allowed is False


@pytest.mark.parametrize("attached", ["sokket", "Socket", "", None, 3, ["socket"], {"a": 1}])
def test_an_unknown_attached_is_dropped_and_the_flag_stays(attached):
    setting = OutputSetting.from_entry({"allowed": True, "attached": attached, "layout": 2})
    assert setting == OutputSetting(allowed=True, attached=None)


def test_confirm_defaults_to_true_only_for_a_door():
    for attached in ATTACHED:
        setting = OutputSetting.from_entry(allow(attached))
        assert setting.confirm is (attached == "door"), attached
    assert OutputSetting.from_entry({"allowed": True}).confirm is False


def test_an_explicit_confirm_wins_over_the_default():
    assert OutputSetting.from_entry(allow("door", confirm=False)).confirm is False
    assert OutputSetting.from_entry(allow("socket", confirm=True)).confirm is True
    assert OutputSetting.from_entry(allow("door", confirm="no")).confirm is True


def test_the_name_and_the_withdrawn_mark_are_read():
    setting = OutputSetting.from_entry({"name": "Garage", "withdrawn": True})
    assert setting == OutputSetting(name="Garage", withdrawn=True)
    assert OutputSetting.from_entry({"name": 4, "withdrawn": "yes"}) == OutputSetting()


def test_an_entry_marked_withdrawn_allows_nothing_even_if_it_says_allowed():
    setting = OutputSetting.from_entry(allow(withdrawn=True))
    assert (setting.allowed, setting.withdrawn) == (False, True)


# --- the releases of a list of integrations -----------------------------------------------


def test_releases_name_instance_device_and_output():
    found = releases_of([instance(relay_0=allow(), relay_1={"name": "Pump"})])
    assert found == {
        HOF: OutputSetting(allowed=True, attached="socket"),
        ("hof", "dev1", "relay_1"): OutputSetting(name="Pump"),
    }


def test_keys_of_digits_are_text_like_in_the_read_plan():
    entry = {"id": "hof", "devices": {123: {"outputs": {0: allow()}}}}
    assert list(releases_of([entry])) == [("hof", "123", "0")]


@pytest.mark.parametrize(
    "devices",
    [
        {1: {"outputs": {"a": allow()}}, "1": {"outputs": {"a": {"allowed": False}}}},
        {"1": {"outputs": {"a": {"allowed": False}}}, 1: {"outputs": {"a": allow()}}},
        {
            "1": {"outputs": {"a": allow("socket"), 2: allow()}},
            1: {"outputs": {"a": allow("door")}},
        },
    ],
)
def test_two_keys_with_the_same_text_never_widen_a_release(devices):
    found = releases_of([{"id": "hof", "devices": devices}])
    assert found[("hof", "1", "a")].allowed is False


@pytest.mark.parametrize(
    "integrations",
    [
        None,
        {},
        "hof",
        [None, "hof", 3],
        [{"devices": {"d": {"outputs": {"a": allow()}}}}],
        [{"id": 5, "devices": {"d": {"outputs": {"a": allow()}}}}],
        [{"id": "hof"}],
        [{"id": "hof", "devices": None}],
        [{"id": "hof", "devices": ["d"]}],
        [{"id": "hof", "devices": {"d": None}}],
        [{"id": "hof", "devices": {"d": {"outputs": None}}}],
        [{"id": "hof", "devices": {"d": {"outputs": ["a"]}}}],
    ],
)
def test_anything_malformed_releases_nothing(integrations):
    assert releases_of(integrations) == {}


# --- the live state -----------------------------------------------------------------------


def test_everything_is_off_without_a_usable_config():
    state = ControlState.at_start({}, {})
    assert state.active is False
    assert state.yaml_owns_switch is False
    assert state.setting(HOF) is None
    assert state.allows(HOF, OutputKind.SWITCH) is False
    assert state.summary() == {"active": False, "allowed_outputs": 0, "locked_outputs": 0}


def test_a_yaml_file_that_is_no_mapping_is_nothing():
    state = ControlState.at_start({}, None)
    assert (state.active, state.yaml_owns_switch, state.from_yaml("hof")) == (False, False, False)


def test_the_state_at_start_is_the_effective_configuration():
    state = started(content(instance(relay_0=allow()), active=True))
    assert state.active is True
    assert state.allows(HOF, OutputKind.SWITCH) is True
    assert state.setting(HOF) == OutputSetting(allowed=True, attached="socket")


@pytest.mark.parametrize("control", [None, {}, {"active": 1}, {"active": "true"}, True])
def test_the_switch_is_off_unless_it_says_true(control):
    assert started({"control": control}).active is False
    state = started(content(active=True))
    state.apply_version({"control": control})
    assert state.active is False


def test_a_version_without_a_control_section_switches_off():
    state = started(content(active=True))
    state.apply_version(content())
    assert state.active is False


def test_an_applied_version_replaces_switch_and_releases():
    state = started(content(instance(relay_0=allow())))
    state.apply_version(content(instance(relay_1=allow()), active=True))
    assert state.active is True
    assert state.allows(HOF, OutputKind.SWITCH) is False
    assert state.setting(HOF) is None
    assert state.allows(("hof", "dev1", "relay_1"), OutputKind.SWITCH) is True


def test_a_release_belongs_to_one_instance_device_and_output():
    state = started(content(instance(relay_0=allow())))
    for other in [("keller", "dev1", "relay_0"), ("hof", "dev2", "relay_0")]:
        assert state.allows(other, OutputKind.SWITCH) is False
    assert state.allows(("hof", "dev1", "relay_1"), OutputKind.SWITCH) is False


def test_changing_the_content_afterwards_changes_nothing():
    built = content(instance(relay_0={"allowed": False, "attached": "socket"}), active=False)
    state = started({})
    state.apply_version(built)
    built["integrations"][0]["devices"]["dev1"]["outputs"]["relay_0"]["allowed"] = True
    built["control"]["active"] = True
    assert state.allows(HOF, OutputKind.SWITCH) is False
    assert state.active is False


def test_the_switch_is_not_part_of_allows():
    state = started(content(instance(relay_0=allow()), active=False))
    assert state.allows(HOF, OutputKind.SWITCH) is True


def test_a_roller_does_not_accept_attached_socket():
    state = started(content(instance(roller_0=allow("socket"))))
    roller = ("hof", "dev1", "roller_0")
    assert state.allows(roller, OutputKind.ROLLER) is False
    assert state.allows(roller, OutputKind.SWITCH) is True


def test_allowed_without_a_known_attached_stays_locked():
    state = started(content(instance(relay_0=allow("sokket"))))
    for kind in OutputKind:
        assert state.allows(HOF, kind) is False


def test_settings_of_one_instance_by_device_and_output():
    state = started(
        content(
            instance(relay_0=allow(), relay_1={"name": "Pump"}),
            instance("keller", relay_0=allow()),
        )
    )
    assert state.settings_of("hof") == {
        ("dev1", "relay_0"): OutputSetting(allowed=True, attached="socket"),
        ("dev1", "relay_1"): OutputSetting(name="Pump"),
    }
    assert state.settings_of("nobody") == {}


# --- what comes from the YAML file --------------------------------------------------------


def yaml_and_config():
    yaml = {
        "control": {"active": False},
        "integrations": [{"id": "keller"}],
    }
    config = content(instance("keller", relay_0=allow()), instance(relay_0=allow()), active=False)
    return config, yaml


def test_apply_version_keeps_the_yaml_part_as_read_at_start():
    config, yaml = yaml_and_config()
    state = started(config, yaml)
    assert state.yaml_owns_switch is True
    assert (state.from_yaml("keller"), state.from_yaml("hof")) == (True, False)
    # the file objects change afterwards, and a version tries to speak for the YAML part
    yaml["integrations"].append({"id": "hof"})
    config["integrations"][0]["devices"]["dev1"]["outputs"]["relay_0"]["allowed"] = False
    state.apply_version(
        content(instance("keller", relay_0=allow("door"), relay_9=allow()), active=True)
    )
    assert state.active is False
    assert state.settings_of("keller") == {
        ("dev1", "relay_0"): OutputSetting(allowed=True, attached="socket")
    }
    assert state.from_yaml("hof") is False
    assert state.setting(HOF) is None  # the version no longer holds hof


def test_a_switch_from_yaml_stays_on():
    state = started({"control": {"active": True}}, {"control": {"active": True}})
    state.apply_version(content(active=False))
    assert state.active is True


@pytest.mark.parametrize("section", [None, {}, {"keep_days": 90}])
def test_any_control_section_in_yaml_owns_the_switch(section):
    state = started({"control": {"active": False}}, {"control": section})
    assert state.yaml_owns_switch is True
    state.apply_version(content(active=True))
    assert state.active is False


def test_a_yaml_instance_without_a_release_gets_none_from_a_version():
    state = started(content({"id": "keller"}), {"integrations": [{"id": "keller"}]})
    state.apply_version(content(instance("keller", relay_0=allow())))
    assert state.settings_of("keller") == {}
    assert state.allows(("keller", "dev1", "relay_0"), OutputKind.SWITCH) is False


# --- withdrawn at run time ----------------------------------------------------------------


def withdrawn_state():
    state = started(content(instance(relay_0=allow()), active=True))
    assert state.withdraw(HOF) is True
    return state


def test_withdraw_locks_the_output_at_once():
    state = withdrawn_state()
    assert state.allows(HOF, OutputKind.SWITCH) is False
    expected = OutputSetting(attached="socket", withdrawn=True)
    assert state.setting(HOF) == expected
    assert state.settings_of("hof") == {("dev1", "relay_0"): expected}
    assert state.active is True
    assert state.summary() == {"active": True, "allowed_outputs": 0, "locked_outputs": 0}


def test_a_withdrawn_output_stays_blocked_over_an_unrelated_version():
    state = withdrawn_state()
    state.apply_version(content(instance(relay_0=allow(), relay_1=allow()), active=True))
    assert state.allows(HOF, OutputKind.SWITCH) is False
    # changing what is attached is no new release either
    state.apply_version(content(instance(relay_0=allow("light")), active=True))
    assert state.allows(HOF, OutputKind.SWITCH) is False


@pytest.mark.parametrize(
    "without",
    [
        {"relay_0": {"allowed": False, "attached": "socket", "withdrawn": True}},
        {"relay_0": {"allowed": False}},
        {},
    ],
)
def test_a_withdrawn_output_is_free_again_after_a_version_without_it_and_one_with_it(without):
    state = withdrawn_state()
    state.apply_version(content(instance(**without)))
    assert state.allows(HOF, OutputKind.SWITCH) is False
    state.apply_version(content(instance(relay_0=allow())))
    assert state.allows(HOF, OutputKind.SWITCH) is True


def test_a_version_that_does_not_name_the_instance_ends_no_withdrawal():
    state = withdrawn_state()
    state.apply_version(content())
    state.apply_version(content(instance(relay_0=allow())))
    assert state.allows(HOF, OutputKind.SWITCH) is False


def test_forget_withdrawn_frees_what_the_version_allows():
    state = withdrawn_state()
    state.forget_withdrawn(HOF)
    assert state.allows(HOF, OutputKind.SWITCH) is True
    state.forget_withdrawn(HOF)  # a second time says nothing


def test_forget_withdrawn_allows_nothing_by_itself():
    state = started(content(instance(relay_0={"allowed": False, "attached": "socket"})))
    state.withdraw(HOF)
    state.forget_withdrawn(HOF)
    assert state.allows(HOF, OutputKind.SWITCH) is False


def test_an_instance_from_yaml_is_not_withdrawn():
    config, yaml = yaml_and_config()
    state = started(config, yaml)
    keller = ("keller", "dev1", "relay_0")
    assert state.withdraw(keller) is False
    assert state.allows(keller, OutputKind.SWITCH) is True
    assert state.setting(keller).withdrawn is False


def test_withdrawing_an_unknown_output_releases_nothing():
    state = started({})
    assert state.withdraw(HOF) is True
    assert state.setting(HOF) is None
    assert state.settings_of("hof") == {}


# --- closing ------------------------------------------------------------------------------


def test_close_switches_off_and_allows_nothing_until_the_next_apply():
    config, yaml = yaml_and_config()
    config["control"] = {"active": True}
    state = started(config, yaml)
    keller = ("keller", "dev1", "relay_0")
    state.close()
    assert state.active is False
    for ident in (HOF, keller):
        assert state.allows(ident, OutputKind.SWITCH) is False
        setting = state.setting(ident)
        assert setting is None or setting.allowed is False
    assert state.summary() == {"active": False, "allowed_outputs": 0, "locked_outputs": 0}
    assert (state.from_yaml("keller"), state.yaml_owns_switch) == (True, True)
    state.apply_version(content(instance(relay_0=allow())))
    assert state.active is True
    assert state.allows(keller, OutputKind.SWITCH) is True
    assert state.allows(HOF, OutputKind.SWITCH) is True


def test_close_does_not_forget_what_was_withdrawn():
    state = withdrawn_state()
    state.close()
    state.apply_version(content(instance(relay_0=allow()), active=True))
    assert state.allows(HOF, OutputKind.SWITCH) is False


def test_summary_counts_releases_and_those_that_lack_what_is_attached():
    state = started(
        content(
            instance(
                a=allow(),
                b=allow("door"),
                c=allow("sokket"),
                d={"allowed": True, "layout": 2},
                e={"allowed": False, "attached": "socket"},
            ),
            active=True,
        )
    )
    assert state.summary() == {"active": True, "allowed_outputs": 2, "locked_outputs": 2}


def test_a_content_that_cannot_be_read_leaves_nothing_half_applied():
    state = started(content(instance(relay_0=allow()), active=False))
    with pytest.raises(AttributeError):
        state.apply_version(None)
    assert state.active is False
    assert state.allows(HOF, OutputKind.SWITCH) is True


# --- going back to an older version -------------------------------------------------------


def go_back(previous, failed):
    """keep_stricter, and the proof that it leaves its inputs alone."""
    before = copy.deepcopy((previous, failed))
    result = keep_stricter(previous, failed)
    assert (previous, failed) == before
    return result


def entry_of(result, output="relay_0"):
    return result["integrations"][0]["devices"]["dev1"]["outputs"][output]


@pytest.mark.parametrize(
    "failed",
    [
        content(instance(relay_0={"allowed": False, "attached": "socket"})),  # revoked
        content(instance(relay_0={"attached": "socket"})),
        content(instance(relay_0=None)),  # null-removed
        content(instance()),
        content({"id": "hof", "devices": {}}),
        content({"id": "hof"}),
        content(instance(relay_0=allow("door"))),  # attached changed
        content(instance(relay_0={"allowed": True})),
        content(instance(relay_0=allow("sokket"))),
        content(instance(relay_0=allow(withdrawn=True))),
        content({"id": "hof", "devices": {"dev2": {"outputs": {"relay_0": allow()}}}}),
    ],
)
def test_going_back_never_revives_a_revoked_output(failed):
    result = go_back(content(instance(relay_0=allow())), failed)
    assert entry_of(result)["allowed"] is False
    assert releases_of(result["integrations"])[HOF].allowed is False


def test_going_back_keeps_a_release_both_versions_give():
    previous = content(instance(relay_0=allow(name="Old")))
    result = go_back(previous, content(instance(relay_0=allow(name="New"))))
    assert result == previous
    assert result is not previous


def test_going_back_never_allows_more_than_before():
    previous = content(instance(relay_0={"allowed": False, "attached": "socket"}))
    failed = content(instance(relay_0=allow(), relay_1=allow()), instance("new", a=allow()))
    assert go_back(previous, failed) == previous


@pytest.mark.parametrize(
    "failed_entry",
    [allow(confirm=True), allow("door"), {"allowed": False, "confirm": True}],
)
def test_going_back_asks_when_either_version_asks(failed_entry):
    result = go_back(content(instance(relay_0=allow())), content(instance(relay_0=failed_entry)))
    assert entry_of(result)["confirm"] is True


def test_going_back_does_not_stop_asking():
    for previous_entry in (allow(confirm=True), allow("door")):
        failed = content(instance(relay_0={**previous_entry, "confirm": False}))
        result = go_back(content(instance(relay_0=previous_entry)), failed)
        assert releases_of(result["integrations"])[HOF].confirm is True


def test_going_back_matches_keys_by_their_text():
    previous = content({"id": "hof", "devices": {"1": {"outputs": {"2": allow()}}}})
    same = content({"id": "hof", "devices": {1: {"outputs": {2: allow()}}}})
    revoked = content({"id": "hof", "devices": {1: {"outputs": {2: {"allowed": False}}}}})
    assert go_back(previous, same) == previous
    assert (
        releases_of(go_back(previous, revoked)["integrations"])[("hof", "1", "2")].allowed is False
    )


def test_going_back_never_switches_control_on():
    off = go_back(content(active=True), content(active=False))
    assert off["control"] == {"active": False}
    for failed in (content(active=True), content(active=False), content(), {"control": {}}):
        assert go_back(content(active=False), failed)["control"] == {"active": False}


def test_going_back_keeps_the_rest_of_the_control_section():
    previous = {"control": {"active": True, "keep_days": 90}}
    result = go_back(previous, {"control": {"active": False, "keep_days": 40}})
    assert result == {"control": {"active": False, "keep_days": 90}}


@pytest.mark.parametrize("failed", [{}, {"control": {}}, {"control": None}, content(active=True)])
def test_going_back_leaves_the_switch_alone_without_an_explicit_off(failed):
    previous = content(active=True)
    assert go_back(previous, failed) == previous


@pytest.mark.parametrize("previous", [{}, {"control": {}}, {"control": {"keep_days": 90}}])
def test_going_back_never_invents_a_control_section(previous):
    assert go_back(previous, content(active=False)) == previous


def test_going_back_restores_a_removed_integration_unchanged():
    previous = content(instance(relay_0=allow()), instance("keller", relay_0=allow("door")))
    result = go_back(previous, content(instance(relay_0=allow())))
    assert result == previous
    assert go_back(previous, {}) == previous


# --- the block of an off that is not stored yet ---------------------------------------------------


def test_a_blocked_switch_is_off_and_no_version_lifts_the_block():
    state = started(content(instance(relay_0=allow()), active=True))

    state.block_off()
    state.apply_version(content(instance(relay_0=allow()), active=True))

    assert state.blocked_off is True and state.active is False
    assert state.summary() == {"active": False, "allowed_outputs": 1, "locked_outputs": 0}
    assert state.allows(HOF, OutputKind.SWITCH)  # the releases stay


def test_closing_does_not_lift_the_block_either():
    state = started(content(active=True))
    state.block_off()
    state.close()
    state.apply_version(content(active=True))
    assert state.blocked_off is True and state.active is False


def test_only_the_newest_ticket_lifts_the_block():
    state = started(content(active=True))
    before = state.off_ticket
    state.block_off()
    first = state.off_ticket
    state.block_off()

    for old in (before, first):
        state.lift_block(old)
        assert state.blocked_off is True
    state.lift_block(state.off_ticket)

    assert state.blocked_off is False and state.active is True


def test_lifting_the_block_switches_nothing_on():
    state = started(content(active=False))
    state.block_off()
    state.lift_block(state.off_ticket)
    assert state.active is False
