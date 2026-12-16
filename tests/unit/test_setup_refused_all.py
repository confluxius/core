"""A test that reads no value fails only when the device refused registers (not on a timeout)."""

from confluxius.setup_service import _refused_all


def item(*results, points=None):
    return {"points": points or {}, "requests": [{"result": r} for r in results]}


def test_every_register_refused_is_no_device_of_this_kind():
    assert _refused_all({"items": [item("split", "empty", "empty")]})


def test_no_refused_register_is_not_judged_here():
    # a group skipped by its condition or a run without requests says nothing about the device
    assert not _refused_all({"items": [item()]})
    assert not _refused_all({"items": [item("ok")]})
    assert not _refused_all({"items": []})
    assert not _refused_all({})
