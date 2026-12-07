"""The example of the guide goes through the same check as a real configuration."""

import re
from pathlib import Path

import yaml

from confluxius.core.automation_rules import parse_rules

GUIDE = Path(__file__).parents[2] / "docs" / "admin" / "automationen.md"


def test_the_example_of_the_guide_is_valid():
    text = GUIDE.read_text(encoding="utf-8")
    blocks = re.findall(r"```yaml\n(.*?)```", text, flags=re.DOTALL)
    assert blocks, "the guide has no example"
    for block in blocks:
        rules, issues = parse_rules(yaml.safe_load(block)["automations"])
        assert issues == []
        assert [rule.id for rule in rules] == ["rollladen_abends", "akku_leer"]
