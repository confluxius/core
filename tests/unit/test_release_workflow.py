"""A tag publishes a release only after the tests of the CI have passed on that very commit."""

from pathlib import Path

import yaml

WORKFLOWS = Path(__file__).parents[2] / ".github" / "workflows"


def _load(name: str) -> dict:
    return yaml.safe_load((WORKFLOWS / name).read_text(encoding="utf-8"))


def test_the_release_waits_for_the_ci():
    jobs = _load("release.yml")["jobs"]
    tests = [name for name, job in jobs.items() if job.get("uses") == "./.github/workflows/ci.yml"]
    assert tests, "the release does not run the CI"
    assert tests[0] in jobs["release"].get("needs", [])


def test_the_ci_can_be_called_by_the_release():
    triggers = _load("ci.yml")[True]  # YAML 1.1 reads the key `on` as true
    assert "workflow_call" in triggers


def test_only_the_job_that_publishes_may_write():
    workflow = _load("release.yml")
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["jobs"]["release"]["permissions"] == {"contents": "write"}


def test_linux_tests_run_with_the_versions_a_linux_install_gets():
    root = WORKFLOWS.parents[1]
    workflows = [".github/workflows/ci.yml"]
    if (root / ".forgejo").exists():  # the own server's workflow is not published
        workflows.append(".forgejo/workflows/ci.yml")
    for workflow in workflows:
        steps = yaml.safe_load((root / workflow).read_text(encoding="utf-8"))["jobs"]["test"]
        installs = [s["run"] for s in steps["steps"] if '".[dev]"' in s.get("run", "")]
        assert len(installs) == 1 and "packaging/linux/constraints.txt" in installs[0], workflow
