"""A tag publishes a release only after the tests of the CI have passed on that very commit."""

import re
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


def test_only_the_jobs_that_publish_may_write():
    workflow = _load("release.yml")
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["jobs"]["release"]["permissions"] == {"contents": "write"}
    assert workflow["jobs"]["image"]["permissions"] == {"contents": "read", "packages": "write"}


def test_the_image_is_published_for_two_platforms():
    job = _load("release.yml")["jobs"]["image"]
    assert job["needs"] == "release"
    build = next(
        s for s in job["steps"] if s.get("uses", "").startswith("docker/build-push-action")
    )
    assert build["with"]["platforms"] == "linux/amd64,linux/arm64"
    assert build["with"]["file"] == "packaging/docker/Dockerfile"
    assert build["with"]["push"] is True
    meta = next(s for s in job["steps"] if s.get("uses", "").startswith("docker/metadata-action"))
    assert meta["with"]["images"] == "ghcr.io/confluxius/core"
    tags = meta["with"]["tags"]
    assert "type=semver,pattern={{version}}" in tags
    assert "type=semver,pattern={{major}}.{{minor}}" in tags
    assert "latest" in tags


def test_the_image_gets_the_wheel_of_the_release():
    workflow = _load("release.yml")
    upload = next(
        s
        for s in workflow["jobs"]["release"]["steps"]
        if s.get("uses", "").startswith("actions/upload-artifact")
    )
    assert upload["with"]["name"] == "wheel"
    download = next(
        s
        for s in workflow["jobs"]["image"]["steps"]
        if s.get("uses", "").startswith("actions/download-artifact")
    )
    assert download["with"] == {"name": "wheel", "path": "dist"}


def test_linux_tests_run_with_the_versions_a_linux_install_gets():
    root = WORKFLOWS.parents[1]
    workflows = [".github/workflows/ci.yml"]
    if (root / ".forgejo").exists():  # the own server's workflow is not published
        workflows.append(".forgejo/workflows/ci.yml")
    for workflow in workflows:
        steps = yaml.safe_load((root / workflow).read_text(encoding="utf-8"))["jobs"]["test"]
        installs = [s["run"] for s in steps["steps"] if '".[dev]"' in s.get("run", "")]
        assert len(installs) == 1 and "packaging/linux/constraints.txt" in installs[0], workflow


def test_the_ci_builds_and_checks_the_image():
    job = _load("ci.yml")["jobs"]["image"]
    assert job["runs-on"] == "ubuntu-latest"
    runs = " ".join(step.get("run", "") for step in job["steps"])
    assert "tools/build_release.py --only wheel --out dist" in runs
    assert "packaging/docker/Dockerfile" in runs
    assert "tools/docker_smoke.sh" in runs
    upload = next(
        s for s in job["steps"] if s.get("uses", "").startswith("actions/upload-artifact")
    )
    assert upload["with"]["name"] == "image-amd64"
    assert upload["with"]["retention-days"] == 7


def test_the_release_holds_the_linux_archive_and_the_checksums_only():
    steps = _load("release.yml")["jobs"]["release"]["steps"]
    create = next(s for s in steps if s.get("name") == "Create the release")
    assert "dist/confluxius-*-linux.tar.gz" in create["run"]
    assert "dist/SHA256SUMS" in create["run"]
    assert "windows" not in create["run"]


def test_no_ci_runs_on_windows_any_more():
    for root in (WORKFLOWS, WORKFLOWS.parents[1] / ".forgejo" / "workflows"):
        for workflow in root.glob("*.yml"):
            assert "windows" not in workflow.read_text(encoding="utf-8").lower(), workflow


def test_no_example_plugin_names_a_windows_platform():
    root = WORKFLOWS.parents[1] / "examples" / "plugins"
    manifests = sorted(root.glob("*/manifest.yaml"))
    assert manifests
    for manifest in manifests:
        assert "windows" not in manifest.read_text(encoding="utf-8"), manifest


def test_every_action_is_fixed_to_a_commit():
    for name in ("ci.yml", "release.yml"):
        for job in _load(name)["jobs"].values():
            for used in [job.get("uses"), *(step.get("uses") for step in job.get("steps", []))]:
                if used is not None and not used.startswith("./"):
                    assert re.fullmatch(r"[\w./-]+@[0-9a-f]{40}", used), f"{name}: {used}"
