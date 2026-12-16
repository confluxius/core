"""The profile file of one device: copied from the plugin, changed by the user, never by an
update; what a changed file may and may not do."""

from datetime import UTC, datetime

import pytest

from confluxius.core.catalog import default_catalog
from confluxius.plugin_api.profile import Verification
from confluxius.plugins.device_profiles import check_files, device_file, ensure, retire
from confluxius.plugins.discovery import BUILTIN_ROOT
from confluxius.plugins.profiles import load_profile

NOW = datetime(2026, 12, 4, 12, 0, tzinfo=UTC)
CATALOG = default_catalog()
SOURCE = BUILTIN_ROOT / "eastron" / "profiles" / "sdm120.yaml"
ADDED = """  reactive_total:
    entity: {name: Blindenergie gesamt, entity_type: sensor, measurement_class: other, unit: var}
    stages: {decode: {type: f32}}
"""


def plugin_profile(path=SOURCE):
    profile, problems = load_profile(path, CATALOG, allow_unverified=True)
    assert not problems
    return profile


def made(tmp_path, *, source=SOURCE, create=True, instance="keller", profile=None):
    return ensure(
        tmp_path,
        instance,
        "eastron",
        "0.1.0",
        profile or plugin_profile(source),
        source,
        CATALOG,
        create=create,
        now=NOW,
        known={("eastron", "sdm120"), ("eastron", "sdm230")},
    )


def edit(tmp_path, old, new):
    path = device_file(tmp_path, "keller")
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new, 1), encoding="utf-8")


def add_point(tmp_path, extra=ADDED):
    # at the start of a line: `origin` has an indented `variants:` of its own
    edit(tmp_path, "\nvariants:\n", "\n" + extra + "variants:\n")
    edit(
        tmp_path,
        "      energy_total: {address: 342, table: input}\n",
        "      energy_total: {address: 342, table: input}\n"
        "      reactive_total: {address: 344, table: input}\n",
    )


def test_the_file_is_a_copy_with_its_origin(tmp_path):
    result = made(tmp_path)
    path = tmp_path / "device-profiles" / "device-keller.yaml"
    assert result.path == path and result.problem is None
    text = path.read_text(encoding="utf-8")
    assert "origin:" in text and "plugin: eastron" in text and "profile: sdm120" in text
    assert "# meter code 0x0020" in text  # the comments of the plugin's file stay
    assert result.profile.key == "sdm120"
    assert result.profile.verification is Verification.UNVERIFIED
    assert not result.modified and not result.newer


def test_an_existing_file_is_never_written_again(tmp_path):
    made(tmp_path)
    before = device_file(tmp_path, "keller").read_bytes()
    update = tmp_path / "sdm120.yaml"
    update.write_text(
        SOURCE.read_text(encoding="utf-8").replace("address: 342,", "address: 346,"),
        encoding="utf-8",
    )
    result = made(tmp_path, source=update)
    assert device_file(tmp_path, "keller").read_bytes() == before
    assert result.newer and not result.modified
    assert result.profile.variants["modbus"].points["energy_total"]["address"] == 342


def test_an_added_point_is_read_and_marks_the_file_as_changed(tmp_path):
    made(tmp_path)
    add_point(tmp_path)
    result = made(tmp_path)
    assert result.problem is None, result.problem
    assert result.modified
    assert result.profile.points["reactive_total"].entity.name == "Blindenergie gesamt"


def test_a_new_name_alone_is_no_change(tmp_path):
    made(tmp_path)
    edit(tmp_path, "name: entity.voltage,", "name: Netzspannung,")
    result = made(tmp_path)
    assert not result.modified
    assert result.profile.points["voltage"].entity.name == "Netzspannung"


def verified_source(tmp_path):
    source = tmp_path / "sdm120.yaml"
    text = SOURCE.read_text(encoding="utf-8")
    text = text.replace("verification: unverified", "verification: verified_document")
    # a float register has no exact encoding, so the points that get write limits are integers
    text = text.replace(
        "{decode: {type: f32}, plausible: {min: 0, max: 500}}",
        "{decode: {type: u16}, plausible: {min: 0, max: 500}}",
    )
    text = text.replace(
        "{decode: {type: f32}, plausible: {min: 0, max: 120}}",
        "{decode: {type: u16}, plausible: {min: 0, max: 120}}",
    )
    text = (
        text[: text.index("test_cases:")]
        + "test_cases:\n  - {variant: modbus, point: voltage, raw: {voltage: [2302]}, expected: '2302'}\n"
    )
    text = text.replace(
        "plausible: {min: 0, max: 500}}",
        "plausible: {min: 0, max: 500}}\n"
        "    write: {minimum: 0, maximum: 1, min_interval_seconds: 60, address: {address: 100}}",
    )
    source.write_text(text, encoding="utf-8")
    return source


def test_a_verified_profile_stays_verified_with_its_own_write_points(tmp_path):
    result = made(tmp_path, source=verified_source(tmp_path))
    assert result.profile.verification is Verification.VERIFIED_DOCUMENT
    assert result.profile.points["voltage"].write is not None


def test_a_changed_copy_of_a_verified_profile_writes_nothing(tmp_path):
    source = verified_source(tmp_path)
    made(tmp_path, source=source)
    edit(tmp_path, "address: 6, table: input", "address: 8, table: input")
    result = made(tmp_path, source=source)
    assert result.modified and result.profile.verification is Verification.UNVERIFIED
    assert result.profile.points["voltage"].write is None


@pytest.mark.parametrize(
    "line",
    [
        # added to a point that has none
        "    write: {minimum: 0, maximum: 9, min_interval_seconds: 60, address: {address: 100}}\n",
        "    write: {minimum: 5, maximum: 99, min_interval_seconds: 60, address: {address: 100}}\n",
    ],
)
def test_a_write_the_plugin_does_not_have_is_dropped(tmp_path, line):
    source = verified_source(tmp_path)
    made(tmp_path, source=source)
    edit(tmp_path, "plausible: {min: 0, max: 120}}\n", "plausible: {min: 0, max: 120}}\n" + line)
    result = made(tmp_path, source=source)
    assert not result.modified  # write limits do not count into what is read
    assert result.profile.points["current"].write is None


def test_the_verification_line_of_the_file_does_not_count(tmp_path):
    made(tmp_path)
    edit(
        tmp_path, "verification: unverified\ndefaults", "verification: verified_document\ndefaults"
    )
    assert made(tmp_path).profile.verification is Verification.UNVERIFIED


def test_the_vendor_examples_do_not_hold_back_a_correction(tmp_path):
    made(tmp_path)
    edit(tmp_path, "plausible: {min: 0, max: 500}}", "scale: {factor: 10}}")
    result = made(tmp_path)
    assert result.problem is None, result.problem
    assert result.modified


@pytest.mark.parametrize(
    ("content", "line_known"),
    [("points: [\n", True), ("", False), ("manufacturer: X\n", False)],
    ids=["no yaml", "empty", "no origin"],
)
def test_a_broken_file_gives_a_problem_and_stays_as_it_is(tmp_path, content, line_known):
    made(tmp_path)
    path = device_file(tmp_path, "keller")
    path.write_text(content, encoding="utf-8")
    result = made(tmp_path)
    assert result.profile is None and result.problem.code
    assert (result.problem.line is not None) or not line_known
    assert result.problem.file == "device-keller.yaml"
    assert path.read_text(encoding="utf-8") == content


@pytest.mark.parametrize(
    "extra",
    [
        ADDED.replace("unit: var", "unit: furlong"),
        ADDED.replace("{type: f32}", "{type: f12}"),
    ],
    ids=["unknown unit", "unknown type"],
)
def test_a_wrong_added_point_is_named_with_its_line(tmp_path, extra):
    made(tmp_path)
    add_point(tmp_path, extra)
    result = made(tmp_path)
    assert result.profile is None
    assert "reactive_total" in result.problem.path and result.problem.line


def test_another_profile_puts_the_old_file_aside(tmp_path):
    made(tmp_path)
    other = BUILTIN_ROOT / "eastron" / "profiles" / "sdm230.yaml"
    result = made(tmp_path, source=other)
    assert result.profile.key == "sdm230" and not result.modified
    aside = [p.name for p in (tmp_path / "device-profiles").iterdir() if ".removed-" in p.name]
    assert aside == ["device-keller.yaml.removed-20261204T120000Z"]


def test_retiring_renames_and_never_overwrites(tmp_path):
    assert retire(tmp_path, "keller", NOW) is False
    for _ in range(2):
        made(tmp_path)
        assert retire(tmp_path, "keller", NOW) is True
    assert len(list((tmp_path / "device-profiles").iterdir())) == 2
    assert not device_file(tmp_path, "keller").exists()


def test_without_create_nothing_is_written(tmp_path):
    result = made(tmp_path, create=False)
    assert result.profile.key == "sdm120" and not result.modified
    assert not (tmp_path / "device-profiles").exists()


def test_a_directory_that_cannot_be_written_is_a_problem(tmp_path):
    (tmp_path / "device-profiles").write_text("a file stands in the way", encoding="utf-8")
    result = made(tmp_path)
    assert result.profile is None and result.problem.code == "unwritable"


def test_a_file_cannot_claim_that_the_device_reported_it(tmp_path):
    made(tmp_path)
    edit(tmp_path, "  verification: unverified", "  verification: device_reported")
    result = made(tmp_path)
    assert result.profile is None and result.problem.code == "origin_invalid"


def test_a_file_nested_beyond_reading_is_a_problem_of_that_file(tmp_path):
    made(tmp_path)
    device_file(tmp_path, "keller").write_text("origin: " + "[" * 5000, encoding="utf-8")
    assert made(tmp_path).profile is None
    assert [p.file for p in check_files(tmp_path, CATALOG)] == ["device-keller.yaml"]


def test_a_point_added_without_an_address_is_named_with_its_line(tmp_path):
    made(tmp_path)
    edit(tmp_path, "\nvariants:\n", "\n" + ADDED + "variants:\n")
    result = made(tmp_path)
    assert result.profile is None and result.problem.code == "point_without_address"
    assert result.problem.path == ("points", "reactive_total") and result.problem.line


def test_the_origin_line_cannot_make_a_profile_verified(tmp_path):
    made(tmp_path)
    edit(tmp_path, "  verification: unverified", "  verification: verified_document")
    assert made(tmp_path).profile.verification is Verification.UNVERIFIED


@pytest.mark.parametrize(
    ("old", "new"),
    [("  profile: sdm120", "  profile: sdm12"), ("  plugin: eastron", "  plugin: eastorn")],
)
def test_a_typo_in_the_origin_does_not_replace_the_file(tmp_path, old, new):
    made(tmp_path)
    edit(tmp_path, old, new)
    before = device_file(tmp_path, "keller").read_bytes()
    result = made(tmp_path)
    assert result.profile is None and result.problem.code == "origin_invalid"
    assert device_file(tmp_path, "keller").read_bytes() == before


def test_the_check_of_the_files_knows_the_variant_an_entry_names(tmp_path):
    made(tmp_path)
    assert check_files(tmp_path, CATALOG, {"keller": "modbus"}) == []
    (found,) = check_files(tmp_path, CATALOG, {"keller": "rtu"})
    assert found.code == "variant_unknown" and found.line


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("address: {address: 100}}", "address: {address: 101}}"),
        ("address: {address: 100}}", "address: {address: 100}, readback: voltage}"),
        (
            "min_interval_seconds: 60, address: {address: 100}}",
            "min_interval_seconds: 300, address: {address: 100}, persistent: true}",
        ),
    ],
    ids=["address", "readback", "persistent"],
)
def test_a_changed_write_spec_drops_the_write_and_its_spec(tmp_path, old, new):
    source = verified_source(tmp_path)
    made(tmp_path, source=source)
    edit(tmp_path, old, new)
    result = made(tmp_path, source=source)
    point = result.profile.points["voltage"]
    assert not result.modified  # write: is not part of the hash
    assert point.write is None and point.write_spec is None
    assert result.profile.write_points() == {}


def test_an_unchanged_copy_keeps_write_and_spec(tmp_path):
    result = made(tmp_path, source=verified_source(tmp_path))
    point = result.profile.points["voltage"]
    assert point.write is not None and point.write_spec is not None
    assert "voltage" in result.profile.write_points()
