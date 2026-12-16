"""Splits the test run into parts for parallel CI jobs: `pytest --shard 2/3` runs the second third.

Each test goes to the part named by a checksum of its id, so every worker of pytest-xdist and every
job picks the same tests, and the parts together are the whole suite. Without the option nothing
is left out."""

import zlib

import pytest


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--shard",
        default="",
        metavar="K/N",
        help="run only part K of N (1 <= K <= N), for splitting the suite over CI jobs",
    )


def _shard(text: str) -> tuple[int, int] | None:
    if not text:
        return None
    part, _, count = text.partition("/")
    try:
        k, n = int(part), int(count)
    except ValueError:
        raise pytest.UsageError(f"--shard expects K/N, got {text!r}") from None
    if not 1 <= k <= n:
        raise pytest.UsageError(f"--shard expects 1 <= K <= N, got {text!r}")
    return k, n


def pytest_configure(config: pytest.Config) -> None:
    _shard(config.getoption("--shard"))  # a wrong value stops the run before anything is collected


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    shard = _shard(config.getoption("--shard"))
    if shard is None:
        return
    k, n = shard
    kept, left = [], []
    for item in items:
        (kept if zlib.crc32(item.nodeid.encode("utf-8")) % n == k - 1 else left).append(item)
    if left:
        config.hook.pytest_deselected(items=left)
        items[:] = kept
