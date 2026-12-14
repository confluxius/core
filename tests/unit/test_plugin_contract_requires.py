"""The contract kit maps declared requirements to their top-level modules."""

from confluxius.plugins import contract


def test_a_distribution_without_a_name_is_skipped(monkeypatch):
    # a half-written dist-info (an install running at the same time) has no Name
    monkeypatch.setattr(
        contract, "packages_distributions", lambda: {"yaml": ["PyYAML"], "broken": [None]}
    )
    assert contract._required_modules(["pyyaml>=6"]) == frozenset({"yaml"})
