from pathlib import Path

import pytest

from confluxius.plugins.contract import check_plugin, errors

EXAMPLES = Path(__file__).resolve().parents[2] / "examples" / "plugins"


@pytest.mark.parametrize(
    "directory", sorted(p for p in EXAMPLES.iterdir() if p.is_dir()), ids=lambda p: p.name
)
def test_example_plugin_fulfils_contract(directory):
    assert errors(check_plugin(directory)) == []
