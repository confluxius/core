"""The section `automations` of the configuration (Automationen 2a)."""

from confluxius.config import CORE_CROSS_CHECKS, load_config
from confluxius.config.merge import VersionDocument

RULE = (
    "automations:\n"
    "  - id: abends\n"
    "    name: Abends\n"
    "    trigger:\n"
    "      - sun: {event: sunset}\n"
    "      - time: {at: '22:00'}\n"
    "    action:\n"
    "      - output: {device: 'shelly:abc', output: relay_0, do: 'off'}\n"
)


def load(tmp_path, text, version=None):
    path = tmp_path / "confluxius.yaml"
    path.write_text(text, encoding="utf-8")
    return load_config(path, cross_checks=CORE_CROSS_CHECKS, version=version)


def codes(result):
    return [(issue.path, issue.code) for issue in result.issues]


def test_a_config_without_the_section_has_no_rules(tmp_path):
    result = load(tmp_path, "")
    assert result.issues == []
    assert result.config["automations"] == []


def test_a_config_with_automations_loads(tmp_path):
    result = load(tmp_path, RULE)
    assert result.issues == []
    assert result.config["automations"][0]["id"] == "abends"


def test_a_bad_automation_names_its_path(tmp_path):
    bad = RULE.replace("'22:00'", "'25:00'")
    result = load(tmp_path, bad)
    assert codes(result) == [(("automations", 0, "trigger", 1), "automation_invalid")]
    assert result.issues[0].params == {"reason": "trigger_invalid"}


def test_a_wrong_form_of_the_section_is_refused(tmp_path):
    result = load(tmp_path, "automations: nein\n")
    assert [code for _, code in codes(result)] == ["wrong_type"]


def test_the_section_comes_from_a_version_when_the_file_has_none(tmp_path):
    version = VersionDocument(
        3,
        {
            "automations": [
                {
                    "id": "aus_version",
                    "name": "Aus Version",
                    "trigger": [{"time": {"at": "07:00"}}],
                    "action": [{"output": {"device": "d", "output": "o", "do": "on"}}],
                }
            ]
        },
    )
    result = load(tmp_path, "", version)
    assert result.issues == []
    assert [rule["id"] for rule in result.config["automations"]] == ["aus_version"]


def test_a_bad_automation_in_a_version_is_found_too(tmp_path):
    version = VersionDocument(4, {"automations": [{"id": "x", "name": "x"}]})
    result = load(tmp_path, "", version)
    assert [code for _, code in codes(result)] == ["automation_invalid", "automation_invalid"]
    reasons = {issue.params["reason"] for issue in result.issues}
    assert reasons == {"no_trigger", "no_action"}
