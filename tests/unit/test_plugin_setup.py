"""The setup declaration of a plugin: what the device wizard asks for (phase 10d)."""

import dataclasses

import pytest

from confluxius.plugin_api import (
    API_VERSION,
    Attachment,
    Field,
    Form,
    FormStep,
    Heard,
    Multicast,
    Plugin,
    PluginKind,
    Preset,
    Setup,
    TcpMode,
    check_setup,
)
from confluxius.plugin_api.forms import check_form

SHELLY_FORM = Form(steps=(FormStep(key="main", title_key="form.main.title", fields=("interval",)),))


def problems(setup, form=None, kind=PluginKind.DEVICE):
    return check_setup(setup, form, kind)


def test_the_api_version_follows_the_new_attribute():
    assert API_VERSION == "0.33.4"
    assert (
        Plugin.wizard is None
    )  # `setup` is the plugin's coroutine, so the declaration is `wizard`


def test_a_meter_at_a_reading_head_is_valid():
    setup = Setup(Attachment(kinds=("serial_stream",)), ("connection", "detect", "name"))
    assert problems(setup) == []


def test_an_inverter_on_a_shared_bus_is_valid():
    attachment = Attachment(
        kinds=("serial",), adapter="schueco", defaults={"baudrate": 19200}, shared=True
    )
    setup = Setup(attachment, ("connection", "address", "test", "name"))
    assert problems(setup) == []


def test_a_network_device_with_a_form_is_valid():
    attachment = Attachment(kinds=("network",), default_port=80, tls="optional", auth=True)
    setup = Setup(attachment, ("connection", "form:main", "test", "name"))
    assert problems(setup, SHELLY_FORM) == []


def test_a_service_with_one_preset_needs_no_connection_step():
    attachment = Attachment(
        kinds=("network",),
        presets=(Preset("default", "preset.default", "api.example.org", tls=True),),
    )
    assert problems(Setup(attachment, ("form:main", "name")), SHELLY_FORM, PluginKind.SERVICE) == []


def test_a_service_without_a_connection_is_valid():
    assert problems(Setup(Attachment(kinds=("none",)), ("form:main", "name")), SHELLY_FORM) == []


def test_two_presets_need_the_connection_step_to_choose():
    presets = (
        Preset("de", "preset.de", "api.example.de", tls=True),
        Preset("ch", "preset.ch", "api.example.ch", tls=True),
    )
    attachment = Attachment(kinds=("network",), presets=presets)
    assert any("connection" in p for p in problems(Setup(attachment, ("name",))))
    assert problems(Setup(attachment, ("connection", "name"))) == []


@pytest.mark.parametrize(
    ("setup", "fragment"),
    [
        (Setup(Attachment(kinds=("usb",)), ("connection",)), "usb"),
        (Setup(Attachment(kinds=("network",)), ("connection", "launch")), "launch"),
        (Setup(Attachment(kinds=("network",)), ("connection", "summary")), "summary"),
        (Setup(Attachment(kinds=("network",)), ("connection", "detect")), "detect"),
        (Setup(Attachment(kinds=("serial_stream",)), ("connection", "address")), "address"),
        (Setup(Attachment(kinds=("serial",)), ("connection", "detect")), "detect"),
        (Setup(Attachment(kinds=("serial_stream",)), ("name",)), "connection"),
        (Setup(Attachment(kinds=("serial_stream",)), ("connection", "name", "name")), "name"),
        (Setup(Attachment(kinds=("network",)), ("name", "connection")), "connection"),
        (Setup(Attachment(kinds=("network",)), ("connection", "form:other")), "form:other"),
        (Setup(Attachment(kinds=("network",)), ("connection", "test", "test")), "test"),
        (
            Setup(Attachment(kinds=("serial",), presets=(Preset("a", "l", "h"),)), ("connection",)),
            "presets",
        ),
        (
            Setup(Attachment(kinds=("network",), presets=(Preset("a", "l", ""),)), ("connection",)),
            "host",
        ),
        (
            Setup(
                Attachment(
                    kinds=("network",), presets=(Preset("a", "l", "h"), Preset("a", "m", "i"))
                ),
                ("connection",),
            ),
            "'a'",
        ),
        (Setup(Attachment(kinds=("network",), tls="sometimes"), ("connection",)), "sometimes"),
        (Setup(Attachment(kinds=()), ("name",)), "kinds"),
    ],
)
def test_every_rule_names_its_problem(setup, fragment):
    found = problems(setup, SHELLY_FORM)
    assert found, "expected a problem"
    assert any(fragment in text for text in found), found


def test_a_form_step_needs_the_form():
    setup = Setup(Attachment(kinds=("none",)), ("form:main",))
    assert any("form:main" in p for p in problems(setup, None))


def test_the_declaration_is_immutable():
    setup = Setup(Attachment(kinds=("none",)), ("name",))
    with pytest.raises(dataclasses.FrozenInstanceError):
        setup.steps = ()  # type: ignore[misc]


def _network(**changes):
    from confluxius.plugin_api import Attachment, Setup

    presets = changes.pop("presets", ())
    return Setup(
        Attachment(kinds=changes.pop("kinds", ("network",)), presets=presets, **changes),
        ("connection", "name"),
    )


def test_a_preset_needs_a_key_and_a_valid_port():
    from confluxius.plugin_api import Preset, check_setup

    for preset in (
        Preset("", "l", "h.example"),
        Preset("a", "l", "h.example", port=0),
        Preset("a", "l", "h.example", port=70000),
    ):
        assert check_setup(_network(presets=(preset,)), None, "service") != []


def test_kinds_are_not_listed_twice_and_test_needs_something_to_test():
    from confluxius.plugin_api import Attachment, Setup, check_setup

    assert check_setup(_network(kinds=("network", "network")), None, "device") != []
    nothing = Setup(Attachment(kinds=("none",)), ("test", "name"))
    assert check_setup(nothing, None, "service") != []


def test_detect_and_address_come_after_connection():
    from confluxius.plugin_api import Attachment, Setup, check_setup

    wrong = Setup(Attachment(kinds=("serial",)), ("address", "connection", "name"))
    assert check_setup(wrong, None, "device") != []


BROKER_FORM = Form(steps=(FormStep(key="target", title_key="t", fields=("base_topic",)),))


def broker_setup(**changes):
    attachment = Attachment(
        **{"kinds": ("broker",), "adapter": "mqtt", "default_port": 1883, "auth": True, **changes}
    )
    return Setup(attachment, ("connection", "test", "name"))


def test_an_export_at_a_broker_is_valid():
    assert problems(broker_setup(), BROKER_FORM, PluginKind.EXPORT) == []


def test_a_broker_attachment_is_for_exports_only():
    assert problems(broker_setup(), BROKER_FORM, PluginKind.DEVICE) != []
    both = broker_setup(kinds=("broker", "network"))
    assert problems(both, BROKER_FORM, PluginKind.EXPORT) != []


def test_a_broker_setup_needs_an_adapter_and_a_base_topic():
    assert problems(broker_setup(adapter=""), BROKER_FORM, PluginKind.EXPORT) != []
    assert problems(broker_setup(), None, PluginKind.EXPORT) != []
    assert problems(broker_setup(), SHELLY_FORM, PluginKind.EXPORT) != []
    preset = (Preset("default", "preset.default", "broker.example.org"),)
    assert problems(broker_setup(presets=preset), BROKER_FORM, PluginKind.EXPORT) != []
    no_connection = Setup(broker_setup().attachment, ("name",))
    assert problems(no_connection, BROKER_FORM, PluginKind.EXPORT) != []


def test_hidden_fields_of_a_form():
    schema = Field(kind="object", fields={"a": Field(kind="string"), "b": Field(kind="string")})
    step = FormStep(key="main", title_key="t", fields=("a",))
    assert check_form(Form(steps=(step,), hidden=("b",)), schema) == []
    assert check_form(Form(steps=(step,)), schema) != []
    assert check_form(Form(steps=(step,), hidden=("a", "b")), schema) != []
    assert check_form(Form(steps=(step,), hidden=("b", "c")), schema) != []


def server_setup(**changes):
    given = {"kinds": ("server",), "adapter": "http", "default_port": 8086, **changes}
    return Setup(Attachment(**given), ("connection", "test", "name"))


def test_a_server_attachment_is_for_exports_alone_and_without_auth():
    assert problems(server_setup(), None, PluginKind.EXPORT) == []
    preset = (Preset("default", "preset.default", "influx.example.org"),)
    for broken, kind in (
        (server_setup(), PluginKind.DEVICE),
        (server_setup(kinds=("server", "network")), PluginKind.EXPORT),
        (server_setup(adapter=""), PluginKind.EXPORT),
        (server_setup(default_port=None), PluginKind.EXPORT),
        (server_setup(auth=True), PluginKind.EXPORT),
        (server_setup(tls="optional"), PluginKind.EXPORT),
        (server_setup(presets=preset), PluginKind.EXPORT),
    ):
        assert problems(broken, None, kind) != [], broken


def test_all_problems_of_a_declaration_come_in_a_fixed_order():
    setup = Setup(
        Attachment(
            kinds=("network", "network", "bogus"),
            tls="bad",
            presets=(
                Preset("a", "l", "h"),
                Preset("a", "l", "", port=0),
                Preset("", "l", "h"),
            ),
        ),
        ("name", "test", "detect", "address", "connection", "form:x", "weird", "name"),
    )
    assert problems(setup) == [
        "attachment kinds are listed more than once",
        "unknown attachment kind 'bogus'",
        "unknown tls mode 'bad'",
        "preset 'a' has no host",
        "preset 'a' has an invalid port",
        "preset key 'a' is not unique",
        "a preset has an empty key",
        "step 'form:x' names no step of the plugin's form",
        "unknown step 'weird'",
        "step 'name' appears more than once",
        "step 'detect' needs the attachment kind 'serial_stream', 'multicast' or 'bluetooth'",
        "step 'address' needs the attachment kind 'serial' or 'tcp'",
        "step 'detect' must come after step 'connection'",
        "step 'address' must come after step 'connection'",
        "step 'test' must come after step 'connection'",
        "step 'name' must come after step 'connection'",
    ]


# --- the step "profile" -------------------------------------------------------------------------

PROFILE_STEPS = ("profile", "connection", "address", "test", "name")
ONE = "step 'profile' needs a plugin with at least two profiles"
BEFORE = "step 'profile' must come before step 'connection'"


def modbus_bus(steps=PROFILE_STEPS):
    return Setup(Attachment(kinds=("serial",), adapter="modbus_rtu"), steps)


def test_the_profile_step_is_valid_before_the_connection():
    assert check_setup(modbus_bus(), None, PluginKind.DEVICE, profile_count=2) == []


def test_the_profile_step_after_the_connection_is_refused():
    setup = modbus_bus(("connection", "profile", "address", "test", "name"))
    assert BEFORE in check_setup(setup, None, PluginKind.DEVICE, profile_count=2)


@pytest.mark.parametrize("count", [0, 1])
def test_the_profile_step_needs_two_profiles(count):
    assert check_setup(modbus_bus(), None, PluginKind.DEVICE, profile_count=count) == [ONE]


def test_the_profile_count_is_optional():
    assert check_setup(modbus_bus(), None, PluginKind.DEVICE) == []


def test_the_profile_step_twice_is_refused():
    setup = modbus_bus(("profile", "profile", "connection", "address", "test", "name"))
    found = check_setup(setup, None, PluginKind.DEVICE, profile_count=2)
    assert "step 'profile' appears more than once" in found


def test_a_plugin_without_the_step_ignores_the_count():
    setup = Setup(
        Attachment(kinds=("serial",), adapter="schueco"), ("connection", "address", "test", "name")
    )
    assert check_setup(setup, None, PluginKind.DEVICE, profile_count=1) == []


# --- the attachment kind "tcp" -----------------------------------------------------------------

MODBUS_TCP = TcpMode("modbus_tcp", "modbus_tcp", False, "mode.modbus_tcp", 502)
RTU_OVER_TCP = TcpMode("rtu_over_tcp", "modbus_rtu", True, "mode.rtu_over_tcp", 502)
TCP_STEPS = ("connection", "address", "test", "name")


def tcp_setup(modes=(MODBUS_TCP, RTU_OVER_TCP), kinds=("tcp",), steps=TCP_STEPS):
    return Setup(Attachment(kinds=kinds, tcp_modes=modes), steps)


def test_a_tcp_attachment_with_modes_is_valid():
    assert problems(tcp_setup()) == []


def test_serial_and_tcp_together_allow_the_address_step():
    assert problems(tcp_setup(kinds=("serial", "tcp"))) == []


def test_tcp_without_modes_is_refused():
    assert problems(tcp_setup(modes=())) == ["attachment kind 'tcp' needs at least one tcp mode"]


def test_modes_without_tcp_are_refused():
    assert "tcp modes need the attachment kind 'tcp'" in problems(tcp_setup(kinds=("serial",)))


def test_tcp_mode_keys_must_be_unique():
    twice = TcpMode("modbus_tcp", "modbus_rtu", True, "mode.other")
    assert problems(tcp_setup(modes=(MODBUS_TCP, twice))) == ["tcp mode keys are not unique"]


def test_a_tcp_mode_needs_an_adapter():
    bare = TcpMode("bare", "", False, "mode.bare")
    assert problems(tcp_setup(modes=(bare,))) == ["tcp mode 'bare' has no adapter"]


@pytest.mark.parametrize("port", [0, 70000])
def test_a_tcp_mode_port_must_be_valid(port):
    bad = TcpMode("bad", "modbus_tcp", False, "mode.bad", port)
    assert problems(tcp_setup(modes=(bad,))) == ["tcp mode 'bad' has an invalid port"]


def test_the_address_step_needs_serial_or_tcp():
    setup = Setup(Attachment(kinds=("network",)), ("connection", "address", "test", "name"))
    assert "step 'address' needs the attachment kind 'serial' or 'tcp'" in problems(setup)


def test_a_tcp_mode_with_rtu_frames_needs_the_serial_bus():
    """The engine refuses modbus_rtu on a tcp resource whose serial bus is switched off."""
    bad = TcpMode("rtu", "modbus_rtu", False, "mode.rtu", 502)
    assert problems(tcp_setup(modes=(bad,))) == [
        "tcp mode 'rtu' uses modbus_rtu without a serial bus"
    ]


def identify(datagram):
    return Heard("1900000001", "Meter", "summary")


def multicast_setup(**changes):
    attachment = Attachment(kinds=("multicast",), multicast=Multicast("239.12.255.254", 9522))
    setup = Setup(attachment, ("connection", "detect", "name"), identify=identify)
    return dataclasses.replace(setup, **changes)


def test_a_multicast_attachment_is_valid():
    assert problems(multicast_setup()) == []
    assert Setup(Attachment(kinds=("none",)), ("name",)).identify is None


def test_multicast_kind_needs_the_group():
    setup = Setup(Attachment(kinds=("multicast",)), ("connection", "name"))
    assert "attachment kind 'multicast' needs a multicast group and port" in problems(setup)


@pytest.mark.parametrize("group", ["192.168.1.5", "not-an-address", "", "ff02::1"])
def test_multicast_group_must_be_in_224_0_0_0_4(group):
    attachment = Attachment(kinds=("multicast",), multicast=Multicast(group, 9522))
    setup = Setup(attachment, ("connection", "name"))
    assert f"multicast group '{group}' is not an IPv4 multicast address" in problems(setup)


@pytest.mark.parametrize("port", [0, 65536, -1])
def test_multicast_port_must_be_valid(port):
    attachment = Attachment(kinds=("multicast",), multicast=Multicast("239.12.255.254", port))
    setup = Setup(attachment, ("connection", "name"))
    assert "multicast port is invalid" in problems(setup)


def test_multicast_without_the_kind_is_refused():
    attachment = Attachment(kinds=("network",), multicast=Multicast("239.12.255.254", 9522))
    setup = Setup(attachment, ("connection", "name"))
    assert "multicast needs the attachment kind 'multicast'" in problems(setup)


def test_multicast_kind_stands_alone():
    attachment = Attachment(
        kinds=("multicast", "network"), multicast=Multicast("239.12.255.254", 9522)
    )
    setup = Setup(attachment, ("connection", "name"))
    assert "the attachment kind 'multicast' stands alone" in problems(setup)


def test_detect_at_multicast_needs_identify():
    found = problems(multicast_setup(identify=None))
    assert "step 'detect' at the attachment kind 'multicast' needs identify" in found


def test_identify_without_detect_at_multicast_is_valid():
    assert problems(multicast_setup(steps=("connection", "name"))) == []


def test_detect_stays_refused_for_other_kinds():
    setup = Setup(Attachment(kinds=("network",)), ("connection", "detect"))
    assert (
        "step 'detect' needs the attachment kind 'serial_stream', 'multicast' or 'bluetooth'"
        in problems(setup)
    )


def bluetooth_setup(kinds=("bluetooth",), adapter="ble_bms", recognize=lambda name: None):
    return Setup(
        Attachment(kinds=kinds, adapter=adapter, shared=True),
        ("connection", "detect", "test", "name"),
        recognize=recognize,
    )


def test_a_bluetooth_attachment_is_valid():
    assert problems(bluetooth_setup()) == []


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"adapter": ""}, "attachment kind 'bluetooth' needs an adapter"),
        (
            {"recognize": None},
            "step 'detect' at the attachment kind 'bluetooth' needs recognize",
        ),
    ],
)
def test_a_wrong_bluetooth_attachment(change, problem):
    assert problems(bluetooth_setup(**change)) == [problem]


def test_bluetooth_stands_alone():
    found = problems(bluetooth_setup(kinds=("bluetooth", "serial")))
    assert "the attachment kind 'bluetooth' stands alone" in found
