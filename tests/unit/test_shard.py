"""The --shard option of conftest.py: the parts of a run are disjoint and together the whole."""

import zlib

import pytest

import conftest


def test_no_option_leaves_everything():
    assert conftest._shard("") is None


@pytest.mark.parametrize("text", ["0/3", "4/3", "3", "a/b", "1/0"])
def test_a_wrong_value_stops_the_run(text):
    with pytest.raises(pytest.UsageError):
        conftest._shard(text)


def test_every_test_is_in_exactly_one_part():
    ids = [f"tests/unit/test_x.py::test_{i}[{i % 7}]" for i in range(500)]
    parts = [
        {i for i in ids if zlib.crc32(i.encode("utf-8")) % 3 == k - 1}
        for k, _ in (conftest._shard(f"{k}/3") for k in (1, 2, 3))
    ]
    assert set().union(*parts) == set(ids)
    assert sum(len(p) for p in parts) == len(ids)
    assert all(len(p) > 100 for p in parts)  # roughly even
