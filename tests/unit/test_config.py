import pytest

from confluxius.config import CORE_CROSS_CHECKS, ConfigIssue, default_settings, load_config
from confluxius.i18n import CORE_LOCALES, Translator
from confluxius.plugin_api.schema import Field, Issue, Secret


@pytest.fixture
def translator():
    translator = Translator()
    translator.load_namespace("core", CORE_LOCALES)
    return translator


def write(tmp_path, text, name="confluxius.yaml"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_missing_file_yields_the_defaults(tmp_path):
    result = load_config(tmp_path / "confluxius.yaml")
    assert result.ok
    assert result.config == default_settings()
    assert result.config["logging"] == {"level": "INFO", "ring_buffer_size": 2000}


def test_values_from_the_file_override_defaults(tmp_path):
    path = write(tmp_path, "name: Haus\nlogging:\n  level: DEBUG\n")
    result = load_config(path)
    assert result.ok
    assert result.config["name"] == "Haus"
    assert result.config["logging"]["level"] == "DEBUG"
    assert result.config["lifecycle"]["stop_timeout_seconds"] == 20


def test_issue_names_file_line_path_and_a_hint(tmp_path, translator):
    path = write(tmp_path, "language: de\nlogging:\n  level: LOUD\n")
    result = load_config(path)
    assert result.config is None
    assert result.issues == [
        ConfigIssue(
            file="confluxius.yaml",
            path=("logging", "level"),
            line=3,
            code="not_in_choices",
            params={"choices": "DEBUG, INFO, WARNING, ERROR"},
        )
    ]
    assert result.issues[0].render(translator, "en") == (
        "confluxius.yaml:3 [logging.level] The value is not one of the allowed options. "
        "Allowed: DEBUG, INFO, WARNING, ERROR."
    )
    assert (
        result.issues[0]
        .render(translator, "de")
        .startswith("confluxius.yaml:3 [logging.level] Der Wert ist keine der erlaubten Optionen.")
    )


def test_yaml_syntax_error_reports_the_line(tmp_path):
    path = write(tmp_path, "language: de\nlogging: [unclosed\n")
    result = load_config(path)
    assert [issue.code for issue in result.issues] == ["yaml_syntax"]
    assert result.issues[0].line is not None
    assert "problem" in result.issues[0].params


@pytest.mark.parametrize("sign", ["\x07", "\x00"])
def test_a_control_character_is_a_yaml_error_with_its_line(tmp_path, sign):
    path = write(tmp_path, f'language: de\nname: "x{sign}y"\n')
    issues = load_config(path).issues
    assert [(i.code, i.line) for i in issues] == [("yaml_syntax", 2)]
    assert issues[0].params == {"problem": "special characters are not allowed"}


def test_a_directory_instead_of_the_config_file_is_an_unreadable_file(tmp_path):
    path = tmp_path / "confluxius.yaml"
    path.mkdir()
    result = load_config(path)
    assert result.issues == [ConfigIssue("confluxius.yaml", (), None, "unreadable_file", {})]


def test_a_config_file_that_is_not_utf8_is_an_unreadable_file(tmp_path):
    path = tmp_path / "confluxius.yaml"
    path.write_bytes(b"language: \xff\xfe\n")
    result = load_config(path)
    assert [(issue.file, issue.code) for issue in result.issues] == [
        ("confluxius.yaml", "unreadable_file")
    ]


def test_an_unreadable_secrets_file_names_the_secrets_file(tmp_path):
    config = write(tmp_path, "language: de\n")
    secrets = tmp_path / "secrets.yaml"
    secrets.write_bytes(b"\xff\xfe")
    result = load_config(config, secrets)
    assert [(issue.file, issue.code) for issue in result.issues] == [
        ("secrets.yaml", "unreadable_file")
    ]
    secrets.unlink()
    secrets.mkdir()
    result = load_config(config, secrets)
    assert [(issue.file, issue.code) for issue in result.issues] == [
        ("secrets.yaml", "unreadable_file")
    ]


def test_duplicate_key_is_an_error_not_a_silent_overwrite(tmp_path):
    path = write(tmp_path, "language: de\nlanguage: en\n")
    result = load_config(path)
    assert result.issues == [
        ConfigIssue("confluxius.yaml", (), 2, "duplicate_key", {"key": "language"})
    ]


SECRET_SCHEMA = Field(
    kind="object",
    fields={
        "token": Field(kind="string", secret=True, required=True),
        "port": Field(kind="integer", default=1),
    },
)


def test_secret_reference_is_resolved_and_never_printed(tmp_path, translator):
    path = write(tmp_path, "token: !secret api_token\nport: wrong\n")
    secrets = write(tmp_path, "api_token: s3cr3t\n", name="secrets.yaml")

    broken = load_config(path, secrets, schema=SECRET_SCHEMA)
    rendered = " ".join(issue.render(translator, "en") for issue in broken.issues)
    assert "s3cr3t" not in rendered
    assert "s3cr3t" not in repr(broken)

    path = write(tmp_path, "token: !secret api_token\n")
    result = load_config(path, secrets, schema=SECRET_SCHEMA)
    assert result.ok
    assert result.config["token"] == Secret("s3cr3t")
    assert "s3cr3t" not in repr(result)


def test_unknown_secret_is_reported_at_the_referencing_line(tmp_path):
    path = write(tmp_path, "port: 5\ntoken: !secret nope\n")
    result = load_config(path, tmp_path / "secrets.yaml", schema=SECRET_SCHEMA)
    assert result.issues == [
        ConfigIssue("confluxius.yaml", ("token",), 2, "unknown_secret", {"name": "nope"})
    ]


def test_missing_required_key_points_at_the_nearest_existing_parent(tmp_path):
    schema = Field(
        kind="object",
        fields={
            "device": Field(kind="object", fields={"host": Field(kind="string", required=True)})
        },
    )
    path = write(tmp_path, "# comment\ndevice:\n  port: 1\n")
    result = load_config(path, schema=schema)
    required = [issue for issue in result.issues if issue.code == "required"]
    assert required == [ConfigIssue("confluxius.yaml", ("device", "host"), 2, "required", {})]


def test_later_stages_run_only_when_earlier_ones_are_clean(tmp_path):
    calls = []

    def cross(config):
        calls.append("cross")
        return [Issue(("name",), "unknown_key")]

    def plausibility(config):
        calls.append("plausibility")
        return []

    broken = write(tmp_path, "logging:\n  level: LOUD\n")
    load_config(broken, cross_checks=[cross], plausibility_checks=[plausibility])
    assert calls == []

    fine = write(tmp_path, "name: Haus\n")
    result = load_config(fine, cross_checks=[cross], plausibility_checks=[plausibility])
    assert calls == ["cross"]
    assert result.issues == [ConfigIssue("confluxius.yaml", ("name",), 1, "unknown_key", {})]


def test_every_issue_code_has_an_english_text_and_hint(translator):
    codes = [
        "wrong_type",
        "required",
        "too_small",
        "too_large",
        "not_in_choices",
        "unknown_key",
        "yaml_syntax",
        "duplicate_key",
        "unknown_secret",
        "unreadable_file",
        "not_multicast_group",
        "not_ipv4_address",
    ]
    for code in codes:
        for kind in ("error", "hint"):
            key = f"core.config.{kind}.{code}"
            assert translator.translate(key, "en") != key


def test_unhashable_key_is_reported_not_raised(tmp_path):
    result = load_config(write(tmp_path, "? [a, b]\n: 1\n"))
    assert [(i.code, i.line) for i in result.issues] == [("invalid_key", 1)]


def test_recursive_alias_is_reported_not_raised(tmp_path):
    result = load_config(write(tmp_path, "a: &x [*x]\n"))
    assert [i.code for i in result.issues] == ["recursive_alias"]


def test_syntax_error_in_secrets_does_not_quote_the_file(tmp_path):
    config = write(tmp_path, "language: en\n")
    secrets = write(tmp_path, "token: 'hunter2\n", name="secrets.yaml")
    result = load_config(config, secrets)
    assert [(i.file, i.code) for i in result.issues] == [("secrets.yaml", "secrets_yaml_syntax")]
    assert "hunter2" not in repr(result.issues)


def test_a_control_character_in_secrets_does_not_quote_the_file(tmp_path):
    config = write(tmp_path, "language: en\n")
    secrets = write(tmp_path, "a: b\ntoken: hunter2\x07\n", name="secrets.yaml")
    issues = load_config(config, secrets).issues
    assert issues == [ConfigIssue("secrets.yaml", (), 2, "secrets_yaml_syntax", {})]


def test_secrets_file_that_is_not_a_mapping_is_reported(tmp_path):
    config = write(tmp_path, "language: en\n")
    secrets = write(tmp_path, "- just\n- a list\n", name="secrets.yaml")
    result = load_config(config, secrets)
    assert [(i.file, i.code) for i in result.issues] == [("secrets.yaml", "secrets_not_mapping")]


def test_every_new_code_has_english_and_german_text(translator):
    for code in (
        "invalid_key",
        "recursive_alias",
        "secrets_yaml_syntax",
        "secrets_not_mapping",
        "not_finite",
    ):
        for kind in ("error", "hint"):
            key = f"core.config.{kind}.{code}"
            assert translator.translate(key, "en") != key
            assert translator.translate(key, "de") != translator.translate(key, "en")


def test_state_and_storage_defaults(tmp_path):
    config = load_config(tmp_path / "confluxius.yaml").config
    assert config["state"] == {"stale_factor": 3, "source_hold_seconds": 60}
    assert config["storage"]["state_save_minutes"] == 15


def test_plugin_defaults_and_empty_integrations():
    settings = default_settings()
    assert settings["plugins"]["retry_attempts"] == 5
    assert settings["integrations"] == []


def test_duplicate_integration_id_is_reported_with_line(tmp_path):
    path = write(tmp_path, "integrations:\n  - {id: a, plugin: x}\n  - {id: a, plugin: y}\n")
    result = load_config(path, cross_checks=CORE_CROSS_CHECKS)
    assert [(i.code, i.path, i.line) for i in result.issues] == [
        ("duplicate_id", ("integrations", 1, "id"), 3)
    ]


def test_duplicate_id_message_does_not_contain_the_id(tmp_path, translator):
    path = write(tmp_path, "integrations:\n  - {id: abc, plugin: x}\n  - {id: abc, plugin: y}\n")
    issue = load_config(path, cross_checks=CORE_CROSS_CHECKS).issues[0]
    for language in ("en", "de"):
        assert "abc" not in issue.render(translator, language)


def test_integration_entry_is_checked_against_the_schema(tmp_path):
    path = write(tmp_path, "integrations:\n  - {id: Bad-Id, plugin: x}\n  - {id: ok}\n")
    result = load_config(path, cross_checks=CORE_CROSS_CHECKS)
    assert [(i.code, i.path) for i in result.issues] == [
        ("pattern_mismatch", ("integrations", 0, "id")),
        ("required", ("integrations", 1, "plugin")),
    ]


def test_integration_defaults_enabled_and_empty_settings(tmp_path):
    path = write(tmp_path, "integrations:\n  - {id: a, plugin: x}\n")
    entry = load_config(path).config["integrations"][0]
    assert entry == {
        "id": "a",
        "plugin": "x",
        "title": "",
        "enabled": True,
        "profile": "",
        "variant": "",
        "settings": {},
        "schedules": [],
        "entities": {},
        "devices": {},
        "export_selection": None,
        "profile_check": None,
        "availability": {
            "offline_at_night": False,
            "after_sunset_minutes": 0,
            "before_sunrise_minutes": 0,
            "night_interval_seconds": 300,
        },
        "connection": {
            "resource": "",
            "address": "",
            "response_timeout_seconds": None,
            "min_pause_seconds": None,
        },
    }


def test_locate_maps_plugin_setting_issue_to_its_line(tmp_path):
    path = write(
        tmp_path,
        "integrations:\n  - id: a\n    plugin: x\n    settings:\n      interval: fast\n",
    )
    result = load_config(path)
    located = result.locate(Issue(("integrations", 0, "settings", "interval"), "wrong_type"))
    assert (located.file, located.line) == ("confluxius.yaml", 5)


def test_web_defaults():
    web = default_settings()["web"]
    assert web == {
        "enabled": True,
        "host": "127.0.0.1",
        "port": 8470,
        "max_streams": 4,
        "allowed_hosts": [],
        "setup_from_network": False,
        "tls": True,
        "tls_cert": "",
        "tls_key": "",
    }


def test_setup_from_network_must_be_a_boolean(tmp_path):
    path = write(tmp_path, "web:\n  setup_from_network: 5\n")
    result = load_config(path)
    assert result.config is None
    assert [issue.path for issue in result.issues] == [("web", "setup_from_network")]


@pytest.mark.parametrize("host", ["127.0.0.1", "127.0.0.2", "::1", "localhost", "LOCALHOST"])
def test_loopback_hosts_are_accepted(tmp_path, host):
    path = write(tmp_path, f'web:\n  host: "{host}"\n')
    assert load_config(path, cross_checks=CORE_CROSS_CHECKS).ok


@pytest.mark.parametrize(
    "host", ["0.0.0.0", "192.168.1.5", "::", "::ffff:127.0.0.1", "example.org"]
)
def test_web_host_may_be_any_address(tmp_path, host):
    # the login decides at start whether the socket really listens there (phase 8c-1)
    path = write(tmp_path, f'web:\n  host: "{host}"\n')
    result = load_config(path, cross_checks=CORE_CROSS_CHECKS)
    assert result.issues == []


def test_web_port_is_limited_to_unprivileged_ports(tmp_path):
    result = load_config(write(tmp_path, "web:\n  port: 80\n"))
    assert [(i.path, i.code) for i in result.issues] == [(("web", "port"), "too_small")]


RESOURCES = """
resources:
  - {id: bus1, kind: serial, device: COM3, adapter: modbus_rtu}
  - {id: gw, kind: tcp, host: 192.168.1.20, adapter: modbus_rtu}
"""


def test_resources_get_defaults(tmp_path):
    result = load_config(write(tmp_path, RESOURCES), cross_checks=CORE_CROSS_CHECKS)
    assert result.ok
    bus = result.config["resources"][0]
    assert bus["baudrate"] == 9600 and bus["parity"] == "N" and bus["frame_gap_seconds"] is None
    assert bus["max_requests"] == 8 and bus["queue_timeout_seconds"] == 30
    assert result.config["integrations"] == []


def test_kind_specific_fields_are_required(tmp_path):
    text = "resources:\n  - {id: a, kind: serial}\n  - {id: b, kind: tcp, adapter: m}\n"
    result = load_config(write(tmp_path, text), cross_checks=CORE_CROSS_CHECKS)
    found = {(issue.path, issue.code) for issue in result.issues}
    assert (("resources", 0, "device"), "required_for_kind") in found
    assert (("resources", 0, "adapter"), "required_for_kind") in found
    assert (("resources", 1, "host"), "required_for_kind") in found


def test_duplicate_endpoint_compares_the_device_path_exactly(tmp_path):
    text = (
        "resources:\n"
        "  - {id: a, kind: serial, device: /dev/ttyUSB0, adapter: m}\n"
        "  - {id: b, kind: serial_stream, device: /dev/ttyUSB0}\n"
        "  - {id: c, kind: serial_stream, device: /dev/ttyusb0}\n"
    )
    result = load_config(write(tmp_path, text), cross_checks=CORE_CROSS_CHECKS)
    # Linux paths differ by case: only the second entry repeats the first
    assert [(i.path, i.code) for i in result.issues] == [
        (("resources", 1, "device"), "duplicate_endpoint")
    ]


def test_duplicate_hardware_id_is_rejected_case_insensitively(tmp_path):
    text = (
        "resources:\n"
        "  - {id: a, kind: serial, device: /dev/ttyUSB0, adapter: m, hardware_id: FTDI-1}\n"
        "  - {id: b, kind: serial, device: /dev/ttyUSB1, adapter: m, hardware_id: ftdi-1}\n"
    )
    result = load_config(write(tmp_path, text), cross_checks=CORE_CROSS_CHECKS)
    assert [(i.path, i.code) for i in result.issues] == [
        (("resources", 1, "hardware_id"), "duplicate_endpoint")
    ]


def test_connection_must_name_a_known_resource_and_a_free_address(tmp_path):
    text = RESOURCES + (
        "integrations:\n"
        "  - {id: a, plugin: x, connection: {resource: bus1, address: 3}}\n"
        "  - {id: b, plugin: x, connection: {resource: bus1, address: '3'}}\n"
        "  - {id: c, plugin: x, connection: {resource: nope}}\n"
        "  - {id: d, plugin: x, connection: {resource: gw, address: true}}\n"
    )
    result = load_config(write(tmp_path, text), cross_checks=CORE_CROSS_CHECKS)
    found = {(issue.path, issue.code) for issue in result.issues}
    assert found == {
        (("integrations", 1, "connection", "address"), "duplicate_address"),
        (("integrations", 2, "connection", "resource"), "unknown_resource"),
        (("integrations", 3, "connection", "address"), "wrong_type"),
    }


def test_two_devices_at_one_http_resource_need_their_own_address(tmp_path):
    # the second meter of one data logger has the number of the meter as its address; the same
    # device twice (a Shelly at the same host) stays refused, it would share its device identity
    text = (
        "resources:\n"
        "  - {id: logger, kind: http, host: 192.168.1.9, adapter: http}\n"
        "integrations:\n"
        "  - {id: a, plugin: x, connection: {resource: logger, address: 1}}\n"
        "  - {id: b, plugin: x, connection: {resource: logger, address: 2}}\n"
        "  - {id: c, plugin: x, connection: {resource: logger, address: 2}}\n"
        "  - {id: d, plugin: x, connection: {resource: logger}}\n"
        "  - {id: e, plugin: x, connection: {resource: logger}}\n"
    )
    result = load_config(write(tmp_path, text), cross_checks=CORE_CROSS_CHECKS)
    assert {(i.path, i.code) for i in result.issues} == {
        (("integrations", 2, "connection", "address"), "duplicate_address"),
        (("integrations", 4, "connection", "address"), "duplicate_address"),
    }


def test_numeric_addresses_with_leading_zeros_are_the_same_address(tmp_path):
    text = RESOURCES + (
        "integrations:\n"
        "  - {id: a, plugin: x, connection: {resource: bus1, address: 1}}\n"
        "  - {id: b, plugin: x, connection: {resource: bus1, address: '01'}}\n"
        "  - {id: c, plugin: x, connection: {resource: bus1, address: '010'}}\n"
        "  - {id: d, plugin: x, connection: {resource: bus1, address: '10'}}\n"
        "  - {id: e, plugin: x, connection: {resource: bus1, address: 'A1'}}\n"
        "  - {id: f, plugin: x, connection: {resource: bus1, address: 'a1'}}\n"
    )
    result = load_config(write(tmp_path, text), cross_checks=CORE_CROSS_CHECKS)
    assert {(issue.path, issue.code) for issue in result.issues} == {
        (("integrations", 1, "connection", "address"), "duplicate_address"),
        (("integrations", 3, "connection", "address"), "duplicate_address"),
    }


def test_a_huge_numeric_address_is_checked_without_error(tmp_path):
    digits = "0" * 5000 + "7"
    text = RESOURCES + (
        "integrations:\n"
        f"  - {{id: a, plugin: x, connection: {{resource: bus1, address: '{digits}'}}}}\n"
        "  - {id: b, plugin: x, connection: {resource: bus1, address: 7}}\n"
        "  - {id: c, plugin: x, connection: {resource: bus1, address: '0'}}\n"
        "  - {id: d, plugin: x, connection: {resource: bus1, address: '000'}}\n"
    )
    result = load_config(write(tmp_path, text), cross_checks=CORE_CROSS_CHECKS)
    assert {(issue.path, issue.code) for issue in result.issues} == {
        (("integrations", 1, "connection", "address"), "duplicate_address"),
        (("integrations", 3, "connection", "address"), "duplicate_address"),
    }


def test_the_duplicate_id_texts_fit_integrations_and_resources():
    import json
    from pathlib import Path

    import confluxius.i18n

    folder = Path(confluxius.i18n.__file__).parent / "locales"
    for name, word in (("en.json", "integration"), ("de.json", "integration")):
        texts = json.loads((folder / name).read_text(encoding="utf-8"))
        for key in ("config.error.duplicate_id", "config.hint.duplicate_id"):
            assert word not in texts[key].lower()


def codes_for(*entries):
    from confluxius.config.validation import CORE_SCHEMA, resource_checks
    from confluxius.plugin_api.schema import validate

    config, issues = validate(CORE_SCHEMA, {"resources": list(entries)})
    assert issues == []
    return [(issue.path[-1], issue.code) for issue in resource_checks(config)]


def schema_codes_for(entry):
    from confluxius.config.validation import CORE_SCHEMA
    from confluxius.plugin_api.schema import validate

    _, issues = validate(CORE_SCHEMA, {"resources": [entry]})
    return [(issue.path[-1], issue.code) for issue in issues]


def test_http_needs_host_and_adapter():
    issues = codes_for({"id": "dev", "kind": "http"})
    assert ("host", "required_for_kind") in issues
    assert ("adapter", "required_for_kind") in issues


def test_connections_not_allowed_on_serial_and_rtu_over_tcp():
    assert ("connections", "connections_not_allowed") in codes_for(
        {"id": "s", "kind": "serial", "device": "COM3", "adapter": "modbus_rtu", "connections": 2}
    )
    assert ("connections", "connections_not_allowed") in codes_for(
        {"id": "g", "kind": "tcp", "host": "gw", "adapter": "modbus_rtu", "connections": 2}
    )
    assert ("connections", "connections_not_allowed") in codes_for(
        {"id": "ss", "kind": "serial_stream", "device": "COM4", "connections": 2}
    )
    assert (
        codes_for(
            {"id": "t", "kind": "tcp", "host": "inv", "adapter": "modbus_tcp", "connections": 2}
        )
        == []
    )


def test_connections_are_limited_to_sixteen():
    base = {"id": "t", "kind": "tcp", "host": "inv", "adapter": "modbus_tcp"}
    assert ("connections", "too_large") in schema_codes_for({**base, "connections": 17})
    assert ("connections", "too_small") in schema_codes_for({**base, "connections": 0})


def test_tls_fields_need_tls_and_exclude_each_other():
    base = {"id": "h", "kind": "http", "host": "dev", "adapter": "http"}
    assert ("tls_ca_file", "requires_tls") in codes_for({**base, "tls_ca_file": "ca.pem"})
    assert ("tls_fingerprint", "requires_tls") in codes_for({**base, "tls_fingerprint": "ab" * 32})
    assert ("tls_fingerprint", "tls_conflict") in codes_for(
        {**base, "tls": True, "tls_ca_file": "ca.pem", "tls_fingerprint": "ab" * 32}
    )
    assert codes_for({**base, "tls": True, "tls_ca_file": "ca.pem"}) == []


def test_a_host_with_a_zone_id_is_rejected():
    for kind, extra in (("tcp", {}), ("http", {})):
        entry = {"id": "h", "kind": kind, "host": "fe80::1%eth0", "adapter": "x", **extra}
        assert ("host", "unsupported_host") in codes_for(entry)
    assert codes_for({"id": "h", "kind": "http", "host": "fe80::1", "adapter": "x"}) == []


def test_malformed_tls_fingerprint_is_rejected():
    base = {"id": "h", "kind": "http", "host": "dev", "adapter": "http", "tls": True}
    assert ("tls_fingerprint", "pattern_mismatch") in schema_codes_for(
        {**base, "tls_fingerprint": "abcd"}
    )


def test_http_only_fields_are_not_applicable_on_other_kinds():
    issues = schema_codes_for(
        {"id": "t", "kind": "tcp", "host": "inv", "adapter": "modbus_tcp", "tls": True}
    )
    assert ("tls", "not_applicable") in issues
    assert ("username", "not_applicable") in schema_codes_for(
        {"id": "t", "kind": "tcp", "host": "inv", "adapter": "modbus_tcp", "username": "u"}
    )


def test_empty_tls_fingerprint_is_valid():
    base = {"id": "h", "kind": "http", "host": "dev", "adapter": "http", "tls_fingerprint": ""}
    assert codes_for(base) == []


def test_create_transport_builds_a_plain_tcp_transport_for_http():
    from confluxius.config.validation import RESOURCE_SCHEMA
    from confluxius.core.clock import SystemClock
    from confluxius.core.endpoints import tcp_key
    from confluxius.plugin_api.schema import validate
    from confluxius.transports import create_transports
    from confluxius.transports.resolver import Resolver
    from confluxius.transports.tcp import TcpTransport

    base = {"id": "h", "kind": "http", "host": "dev", "adapter": "http"}
    plain, _ = validate(RESOURCE_SCHEMA, base)
    secure, _ = validate(RESOURCE_SCHEMA, {**base, "tls": True})
    tcp, _ = validate(RESOURCE_SCHEMA, {"id": "t", "kind": "tcp", "host": "inv", "adapter": "m"})
    clock = SystemClock()
    resolver = Resolver()
    try:
        transports = [
            create_transports(entry, clock, resolver)[0] for entry in (plain, secure, tcp)
        ]
    finally:
        resolver.close()
    assert all(isinstance(transport, TcpTransport) for transport in transports)
    assert [next(iter(transport.keys)) for transport in transports] == [
        tcp_key("dev", 80),
        tcp_key("dev", 443),
        tcp_key("inv", 502),
    ]


def test_duplicate_endpoint_uses_the_default_port():
    first = {"id": "a", "kind": "http", "host": "Dev", "adapter": "http"}
    second = {"id": "b", "kind": "http", "host": "dev", "port": 80, "adapter": "http"}
    assert ("host", "duplicate_endpoint") in codes_for(first, second)
    # also with other credentials
    assert ("host", "duplicate_endpoint") in codes_for(first, {**second, "username": "u"})
    tls_second = {"id": "b", "kind": "http", "host": "dev", "adapter": "http", "tls": True}
    assert codes_for(first, tls_second) == []


def test_password_from_the_secrets_file_stays_secret(tmp_path):
    config = write(
        tmp_path,
        "resources:\n  - {id: h, kind: http, host: dev, adapter: http,"
        " username: admin, password: !secret dev_pw}\n",
    )
    secrets = write(tmp_path, "dev_pw: geheim\n", name="secrets.yaml")
    result = load_config(config, secrets, cross_checks=CORE_CROSS_CHECKS)
    assert result.ok
    password = result.config["resources"][0]["password"]
    assert isinstance(password, Secret)
    assert password.reveal() == "geheim"
    assert "geheim" not in repr(result)


def test_new_resource_codes_have_english_and_german_text(translator):
    for code in ("connections_not_allowed", "requires_tls", "tls_conflict", "unsupported_host"):
        for kind in ("error", "hint"):
            key = f"core.config.{kind}.{code}"
            assert translator.translate(key, "en") != key
            assert translator.translate(key, "de") != translator.translate(key, "en")


def mqtt_entry(**over):
    entry = {"id": "broker1", "kind": "mqtt", "host": "192.0.2.5", "adapter": "mqtt"}
    entry.update(over)
    return entry


def mqtt_codes(resources, integrations=()):
    """Schema issues, or if there are none the stage 2 issues of resources and connections."""
    from confluxius.config.validation import CORE_SCHEMA, connection_checks, resource_checks
    from confluxius.plugin_api.schema import validate

    config, issues = validate(
        CORE_SCHEMA, {"resources": list(resources), "integrations": list(integrations)}
    )
    if not issues:
        issues = resource_checks(config) + connection_checks(config)
    return [(issue.path[-1], issue.code) for issue in issues]


def test_mqtt_resource_is_valid_with_defaults():
    assert mqtt_codes([mqtt_entry()]) == []


def test_mqtt_needs_host_and_adapter():
    assert mqtt_codes([mqtt_entry(host="", adapter="")]) == [
        ("host", "required_for_kind"),
        ("adapter", "required_for_kind"),
    ]


def test_mqtt_password_requires_username():
    assert mqtt_codes([mqtt_entry(password="pw")]) == [("password", "requires_username")]


def test_mqtt_allows_a_single_connection_only():
    assert mqtt_codes([mqtt_entry(connections=2)]) == [("connections", "connections_not_allowed")]


def test_client_id_pattern_and_keepalive_range():
    assert mqtt_codes([mqtt_entry(client_id="bad id")]) == [("client_id", "pattern_mismatch")]
    assert mqtt_codes([mqtt_entry(keepalive_seconds=4)]) == [("keepalive_seconds", "too_small")]


def test_client_id_is_not_applicable_to_http():
    entry = {"id": "h", "kind": "http", "host": "dev", "adapter": "http", "client_id": "x"}
    assert mqtt_codes([entry]) == [("client_id", "not_applicable")]


def test_two_integrations_without_address_may_share_a_broker():
    integrations = [
        {"id": "a", "plugin": "p", "connection": {"resource": "broker1"}},
        {"id": "b", "plugin": "p", "connection": {"resource": "broker1"}},
    ]
    assert mqtt_codes([mqtt_entry()], integrations) == []


def test_two_mqtt_resources_on_one_endpoint_are_allowed():
    # each exporter with a status topic needs a resource of its own (one Last Will each)
    assert mqtt_codes([mqtt_entry(), mqtt_entry(id="broker2")]) == []


def test_mqtt_tls_rules_match_http():
    assert mqtt_codes([mqtt_entry(tls_fingerprint="AA" * 32)]) == [
        ("tls_fingerprint", "requires_tls")
    ]


def _profiles():
    from test_readplan import EXAMPLE

    from confluxius.core.catalog import default_catalog
    from confluxius.plugins.profiles import load_profile

    profile, _ = load_profile(EXAMPLE, default_catalog(), allow_unverified=False)
    return {profile.key: profile}


def _check(**entry):
    from confluxius.config import profile_checks

    instance = {"connection": {"resource": "tcp1"}, **entry}
    return [
        (i.code, i.path)
        for i in profile_checks(
            0,
            instance,
            _profiles(),
            {"tcp1": "modbus_tcp"},
            {"modbus_tcp": "register", "modbus_rtu": "register"},
        )
    ]


def test_instance_without_profile_is_not_checked():
    assert _check(profile="", variant="") == []


def test_instance_profile_unknown():
    assert _check(profile="nope", variant="") == [
        ("profile_unknown", ("integrations", 0, "profile"))
    ]


def test_instance_variant_without_profile_is_reported_at_the_profile():
    assert _check(profile="", variant="modbus") == [
        ("profile_unknown", ("integrations", 0, "profile"))
    ]


def test_instance_variant_unknown():
    assert _check(profile="ex_1000", variant="lan") == [
        ("variant_unknown", ("integrations", 0, "variant"))
    ]


def test_instance_variant_needs_reader():
    assert _check(profile="ex_1000", variant="http") == [
        ("variant_needs_reader", ("integrations", 0, "variant"))
    ]


def test_instance_profile_without_variant():
    assert _check(profile="ex_1000", variant="") == [
        ("profile_without_variant", ("integrations", 0, "variant"))
    ]


def test_instance_with_a_good_variant_is_clean():
    assert _check(profile="ex_1000", variant="modbus") == []


def test_instance_without_resource_is_not_checked_for_a_reader():
    from confluxius.config import profile_checks

    issues = profile_checks(
        0,
        {"connection": {"resource": ""}, "profile": "ex_1000", "variant": "http"},
        _profiles(),
        {},
        {},
    )
    assert issues == []


def test_single_variant_profile_needs_no_variant():
    from dataclasses import replace

    from confluxius.config import profile_checks

    profile = _profiles()["ex_1000"]
    single = replace(profile, variants={"modbus": profile.variants["modbus"]})
    issues = profile_checks(
        2,
        {"connection": {"resource": "tcp1"}, "profile": "ex_1000", "variant": ""},
        {"ex_1000": single},
        {"tcp1": "modbus_tcp"},
        {"modbus_tcp": "register"},
    )
    assert issues == []


def test_scheduler_default_interval(tmp_path):
    result = load_config(write(tmp_path, "scheduler:\n  default_interval_seconds: 0\n"))
    assert [(i.code, i.path) for i in result.issues] == [
        ("too_small", ("scheduler", "default_interval_seconds"))
    ]
    assert default_settings()["scheduler"]["default_interval_seconds"] == 30


def test_integration_profile_and_variant_default_to_empty(tmp_path):
    config = load_config(write(tmp_path, "integrations:\n  - {id: a, plugin: p}\n")).config
    assert config["integrations"][0]["profile"] == ""
    assert config["integrations"][0]["variant"] == ""


def test_profile_codes_have_english_and_german_text(translator):
    for code in (
        "profile_unknown",
        "variant_unknown",
        "variant_needs_reader",
        "profile_without_variant",
    ):
        for kind in ("error", "hint"):
            key = f"core.config.{kind}.{code}"
            assert translator.translate(key, "en") != key
            assert translator.translate(key, "de") != translator.translate(key, "en")


def test_config_meter_instance_valid(tmp_path):
    text = (
        "resources:\n"
        "  - {id: ir, kind: serial_stream, device: /dev/ttyUSB0}\n"
        "integrations:\n"
        "  - {id: house, plugin: meter, connection: {resource: ir}}\n"
    )
    result = load_config(write(tmp_path, text), cross_checks=CORE_CROSS_CHECKS)
    assert result.issues == []
    assert result.config["integrations"][0]["plugin"] == "meter"


SCHEDULE_PLUGINS = RESOURCES + (
    "integrations:\n  - id: a\n    plugin: x\n    connection: {resource: bus1, address: 1}\n"
)


def schedule_codes(tmp_path, extra):
    result = load_config(write(tmp_path, SCHEDULE_PLUGINS + extra), cross_checks=CORE_CROSS_CHECKS)
    return {(issue.path, issue.code) for issue in result.issues}


def test_schedules_are_checked_at_every_level(tmp_path):
    extra = (
        "    schedules: [{every: 0}]\n"
        "    entities: {p: {schedules: [{every: 0}]}}\n"
        "    devices: {d: {schedules: [{every: 0}], entities: {p: {schedules: [{every: 0}]}}}}\n"
    )
    base = ("integrations", 0)
    assert schedule_codes(tmp_path, extra) == {
        ((*base, "schedules", 0, "every"), "duration_invalid"),
        ((*base, "entities", "p", "schedules", 0, "every"), "duration_invalid"),
        ((*base, "devices", "d", "schedules", 0, "every"), "duration_invalid"),
        ((*base, "devices", "d", "entities", "p", "schedules", 0, "every"), "duration_invalid"),
    }


def test_entities_and_devices_have_a_fixed_form(tmp_path):
    extra = "    entities: [p]\n    devices: {d: {colour: red}}\n"
    base = ("integrations", 0)
    assert schedule_codes(tmp_path, extra) == {
        ((*base, "entities"), "wrong_type"),
        ((*base, "devices", "d", "colour"), "condition_invalid"),
    }


def test_valid_schedules_pass(tmp_path):
    extra = (
        "    schedules: [{every: 10s}, {every: 1h, when: [{entity: 'x:a:p', is: on}]}]\n"
        "    entities: {p: {schedules: [{every: 5m}]}}\n"
    )
    assert schedule_codes(tmp_path, extra) == set()


def test_entity_condition_must_name_a_configured_plugin(tmp_path):
    extra = "    schedules: [{every: 60, when: [{entity: 'nope:x:y', is: 1}]}]\n"
    assert schedule_codes(tmp_path, extra) == {
        (("integrations", 0, "schedules", 0, "when", 0, "entity"), "entity_plugin_unknown")
    }


def test_night_interval_is_zero_or_at_least_a_minute(tmp_path):
    for value, codes in (("0", set()), ("60", set()), ("30", {"night_interval_invalid"})):
        extra = f"    availability: {{night_interval_seconds: {value}}}\n"
        found = {code for _, code in schedule_codes(tmp_path, extra)}
        assert found == codes
    result = load_config(write(tmp_path, SCHEDULE_PLUGINS), cross_checks=CORE_CROSS_CHECKS)
    assert result.config["integrations"][0]["availability"]["night_interval_seconds"] == 300


def test_time_sync_grace_default(tmp_path):
    result = load_config(write(tmp_path, ""), cross_checks=CORE_CROSS_CHECKS)
    assert result.config["scheduler"]["time_sync_grace_seconds"] == 300


def test_schedule_codes_have_english_and_german_text(translator):
    codes = (
        "schedule_trigger",
        "duration_invalid",
        "time_invalid",
        "window_empty",
        "offset_invalid",
        "condition_invalid",
        "entity_plugin_unknown",
        "night_interval_invalid",
        "too_many",
        "schedules_empty",
    )
    for code in codes:
        for kind in ("error", "hint"):
            key = f"core.config.{kind}.{code}"
            assert translator.translate(key, "en") != key
            assert translator.translate(key, "de") != translator.translate(key, "en")


def test_sun_schedules_require_location(tmp_path):
    extra = "    schedules: [{every: 60, when: [{sun: up}]}, {sun: sunset}]\n"
    assert schedule_codes(tmp_path, extra) == {
        (("integrations", 0, "schedules", 0), "requires_location"),
        (("integrations", 0, "schedules", 1), "requires_location"),
    }


def test_clock_schedules_require_timezone(tmp_path):
    extra = "    schedules: [{at: '14:05'}, {every: 60, when: [{window: {from: '08:00', to: '09:00'}}]}]\n"
    assert schedule_codes(tmp_path, extra) == {
        (("integrations", 0, "schedules", 0), "requires_timezone"),
        (("integrations", 0, "schedules", 1), "requires_timezone"),
    }
    zone_only = "location: {timezone: America/New_York}\n" + SCHEDULE_PLUGINS + extra
    result = load_config(write(tmp_path, zone_only), cross_checks=CORE_CROSS_CHECKS)
    assert result.issues == []


def test_requires_timezone_has_english_and_german_text(translator):
    for kind in ("error", "hint"):
        key = f"core.config.{kind}.requires_timezone"
        assert translator.translate(key, "en") != key
        assert translator.translate(key, "de") != translator.translate(key, "en")


def test_device_keys_of_schedules_are_text():
    from confluxius.core.readplan import instance_schedules

    entry = {"schedules": [], "entities": {}, "devices": {1: {"schedules": [{"every": 10}]}}}
    assert list(instance_schedules(entry)["device_schedules"]) == ["1"]


def _mqtt_config(tmp_path, status_topic, users=1):
    text = (
        "resources:\n"
        f"  - {{id: m, kind: mqtt, host: h, adapter: mqtt, status_topic: '{status_topic}'}}\n"
        "integrations:\n"
    )
    for index in range(users):
        text += f"  - {{id: e{index}, plugin: p, connection: {{resource: m}}}}\n"
    return load_config(write(tmp_path, text), cross_checks=CORE_CROSS_CHECKS)


def test_status_topic_with_a_wildcard_is_invalid(tmp_path):
    result = _mqtt_config(tmp_path, "a/#")
    assert [(i.path, i.code) for i in result.issues] == [
        (("resources", 0, "status_topic"), "pattern_mismatch")
    ]


def test_status_topic_shared_by_two_integrations(tmp_path):
    result = _mqtt_config(tmp_path, "confluxius/status", users=3)
    assert [(i.path, i.code, dict(i.params)) for i in result.issues] == [
        (("integrations", 1, "connection", "resource"), "status_topic_shared", {"resource": "m"}),
        (("integrations", 2, "connection", "resource"), "status_topic_shared", {"resource": "m"}),
    ]


def test_broker_without_status_may_be_shared(tmp_path):
    assert _mqtt_config(tmp_path, "", users=2).issues == []


def test_status_topic_shared_has_texts():
    import json
    from pathlib import Path

    import confluxius.i18n

    locales = Path(confluxius.i18n.__file__).parent / "locales"
    texts = [
        json.loads((locales / f"{lang}.json").read_text(encoding="utf-8")) for lang in ("en", "de")
    ]
    for key in ("config.error.status_topic_shared", "config.hint.status_topic_shared"):
        assert texts[0][key] and texts[1][key] and texts[0][key] != texts[1][key]


def test_two_broker_resources_may_point_to_the_same_broker(tmp_path):
    text = (
        "resources:\n"
        "  - {id: a, kind: mqtt, host: broker, adapter: mqtt}\n"
        "  - {id: b, kind: mqtt, host: broker, adapter: mqtt}\n"
        "  - {id: c, kind: tcp, host: broker, port: 1883, adapter: modbus_tcp}\n"
    )
    result = load_config(write(tmp_path, text), cross_checks=CORE_CROSS_CHECKS)
    assert [(i.path, i.code) for i in result.issues] == [
        (("resources", 2, "host"), "duplicate_endpoint")
    ]


def test_broker_resources_on_one_broker_need_distinct_client_ids_and_status_topics(tmp_path):
    text = (
        "resources:\n"
        "  - {id: a, kind: mqtt, host: broker, adapter: mqtt, client_id: me, status_topic: s}\n"
        "  - {id: b, kind: mqtt, host: BROKER, adapter: mqtt, client_id: me, status_topic: s}\n"
        "  - {id: c, kind: mqtt, host: other, adapter: mqtt, client_id: me, status_topic: s}\n"
        "  - {id: d, kind: mqtt, host: broker, adapter: mqtt}\n"
        "  - {id: e, kind: mqtt, host: broker, adapter: mqtt}\n"
    )
    result = load_config(write(tmp_path, text), cross_checks=CORE_CROSS_CHECKS)
    assert [(i.path, i.code) for i in result.issues] == [
        (("resources", 1, "client_id"), "duplicate_client_id"),
        (("resources", 1, "status_topic"), "duplicate_status_topic"),
    ]


def test_duplicate_client_id_and_status_topic_have_texts():
    import json
    from pathlib import Path

    import confluxius.i18n

    locales = Path(confluxius.i18n.__file__).parent / "locales"
    texts = [
        json.loads((locales / f"{lang}.json").read_text(encoding="utf-8")) for lang in ("en", "de")
    ]
    for code in ("duplicate_client_id", "duplicate_status_topic"):
        for kind in ("error", "hint"):
            key = f"config.{kind}.{code}"
            assert texts[0][key] and texts[1][key] and texts[0][key] != texts[1][key]


def test_http_password_requires_username():
    http = {"id": "web", "kind": "http", "host": "192.0.2.6", "adapter": "http"}
    assert mqtt_codes([{**http, "password": "pw"}]) == [("password", "requires_username")]
    assert mqtt_codes([{**http, "password": "pw", "username": "admin"}]) == []


def test_an_empty_schedule_list_at_an_entity_or_device_is_an_error(tmp_path):
    extra = (
        "    entities: {p: {schedules: []}}\n"
        "    devices: {d: {schedules: [], entities: {q: {schedules: []}}}}\n"
    )
    base = ("integrations", 0)
    assert schedule_codes(tmp_path, extra) == {
        ((*base, "entities", "p", "schedules"), "schedules_empty"),
        ((*base, "devices", "d", "schedules"), "schedules_empty"),
        ((*base, "devices", "d", "entities", "q", "schedules"), "schedules_empty"),
    }
    assert schedule_codes(tmp_path, "    schedules: []\n") == set()  # the integration default


def test_roles_per_entity_point_are_valid(tmp_path):
    extra = (
        "    entities: {p: {role: grid_import}}\n"
        "    devices: {d: {entities: {p: {role: none, schedules: [{every: 10}]}}}}\n"
    )
    assert schedule_codes(tmp_path, extra) == set()


def test_unknown_role_and_empty_entry_are_errors(tmp_path):
    base = ("integrations", 0)
    assert schedule_codes(tmp_path, "    entities: {p: {role: sonne}}\n") == {
        ((*base, "entities", "p", "role"), "role_unknown")
    }
    assert schedule_codes(tmp_path, "    entities: {p: {}}\n") == {
        ((*base, "entities", "p"), "condition_invalid")
    }


def test_instance_roles_and_schedules_of_role_only_points():
    from confluxius.core.readplan import instance_roles, instance_schedules

    entry = {
        "entities": {"p": {"role": "grid_import"}},
        "devices": {"d": {"entities": {"p": {"role": "none", "schedules": [{"every": 10}]}}}},
    }
    assert instance_roles(entry) == {
        "entity_roles": {"p": "grid_import"},
        "device_roles": {"d": {"p": "none"}},
    }
    schedules = instance_schedules(entry)
    assert schedules["entity_schedules"] == {}
    assert list(schedules["device_schedules"]["d"].entities) == ["p"]


def test_role_unknown_has_english_and_german_text(translator):
    for kind in ("error", "hint"):
        key = f"core.config.{kind}.role_unknown"
        assert translator.translate(key, "en") != key
        assert translator.translate(key, "de") != translator.translate(key, "en")


def test_a_role_that_is_no_text_is_an_error_with_a_path(tmp_path):
    base = ("integrations", 0)
    for value in ("[grid_import]", "{x: 1}", "5"):
        assert schedule_codes(tmp_path, f"    entities: {{p: {{role: {value}}}}}\n") == {
            ((*base, "entities", "p", "role"), "role_unknown")
        }, value


def output_findings(tmp_path, outputs):
    """(path below the device, code, reason) of the findings for `outputs:` of a device."""
    result = load_config(
        write(tmp_path, SCHEDULE_PLUGINS + f"    devices: {{d: {{outputs: {outputs}}}}}\n"),
        cross_checks=CORE_CROSS_CHECKS,
    )
    base = ("integrations", 0, "devices", "d")
    assert all(issue.path[: len(base)] == base for issue in result.issues)
    return [
        (issue.path[len(base) :], issue.code, issue.params.get("reason")) for issue in result.issues
    ]


@pytest.mark.parametrize(
    "outputs",
    [
        "{}",
        "{relay_0: {}}",
        "{relay_0: {allowed: true, attached: door, confirm: false, name: Garage}}",
        "{relay_0: {allowed: true, attached: door, layout: 2}}",
        "{relay_0: {allowed: true, attached: door, layout: 3}}",
        "{relay_0: {allowed: true, attached: door, layout: 0}}",
        "{relay_0: {allowed: false, attached: socket, withdrawn: true}}",
        "{0: {allowed: false}}",
        "{relay_0: {name: " + "x" * 80 + "}}",
    ],
)
def test_valid_outputs_pass(tmp_path, outputs):
    assert output_findings(tmp_path, outputs) == []


@pytest.mark.parametrize(
    "outputs", ["{relay_0: {allowed: true, attached: sokket}}", "{relay_0: {allowed: true}}"]
)
def test_allowed_with_an_unknown_attached_is_no_finding(tmp_path, outputs):
    assert output_findings(tmp_path, outputs) == []


@pytest.mark.parametrize(
    ("outputs", "where", "reason"),
    [
        ("[relay_0]", (), "not_a_mapping"),
        ("", (), "not_a_mapping"),
        ("{relay_0: }", ("relay_0",), "entry_not_a_mapping"),
        ("{relay_0: true}", ("relay_0",), "entry_not_a_mapping"),
        ("{relay_0: {alowed: true}}", ("relay_0", "alowed"), "unknown_key"),
        ("{relay_0: {allowed: 'true'}}", ("relay_0", "allowed"), "not_a_boolean"),
        ("{relay_0: {allowed: 1}}", ("relay_0", "allowed"), "not_a_boolean"),
        ("{relay_0: {confirm: 'no'}}", ("relay_0", "confirm"), "not_a_boolean"),
        ("{relay_0: {withdrawn: 0}}", ("relay_0", "withdrawn"), "not_a_boolean"),
        ("{relay_0: {attached: 3}}", ("relay_0", "attached"), "not_text"),
        ("{relay_0: {attached: }}", ("relay_0", "attached"), "not_text"),
        ("{relay_0: {name: 3}}", ("relay_0", "name"), "not_text"),
        ("{relay_0: {layout: '2'}}", ("relay_0", "layout"), "not_an_integer"),
        ("{relay_0: {layout: true}}", ("relay_0", "layout"), "not_an_integer"),
        ("{relay_0: {layout: 2.0}}", ("relay_0", "layout"), "not_an_integer"),
        ("{relay_0: {name: " + "x" * 81 + "}}", ("relay_0", "name"), "too_long"),
    ],
)
def test_a_wrong_form_of_outputs_is_one_finding(tmp_path, outputs, where, reason):
    assert output_findings(tmp_path, outputs) == [(("outputs", *where), "output_invalid", reason)]


def test_output_invalid_has_english_and_german_text(translator):
    for kind in ("error", "hint"):
        key = f"core.config.{kind}.output_invalid"
        assert translator.translate(key, "en") != key
        assert translator.translate(key, "de") != translator.translate(key, "en")


def test_tls_settings_have_to_make_sense(tmp_path):
    for text, code in (
        ("web:\n  tls_cert: a.crt\n", "tls_incomplete"),
        ("web:\n  tls_key: a.key\n", "tls_incomplete"),
        ("web:\n  tls: false\n  tls_cert: a.crt\n  tls_key: a.key\n", "tls_off_with_certificate"),
    ):
        result = load_config(write(tmp_path, text), cross_checks=CORE_CROSS_CHECKS)
        assert [issue.code for issue in result.issues] == [code], text
    fine = load_config(
        write(tmp_path, "web:\n  tls_cert: a.crt\n  tls_key: a.key\n"),
        cross_checks=CORE_CROSS_CHECKS,
    )
    assert fine.ok
    bad = load_config(write(tmp_path, "web:\n  tls: maybe\n"))
    assert [issue.path for issue in bad.issues] == [("web", "tls")]
