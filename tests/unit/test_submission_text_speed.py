"""The patterns for mail addresses and host names take time in proportion to the text: a device
may answer with up to 128 KiB, and the anonymising runs on the event loop."""

import random
import re
import time

import pytest

from confluxius.submission.anonymize_data import anonymize_body
from confluxius.submission.text import HOST, MAIL

_FLAGS = re.ASCII | re.IGNORECASE
# what is to be found, said in the plainest way (and too slow for long texts)
_PLAIN = {
    "mail": (MAIL, r"[a-z0-9._%+-]+@[a-z0-9-]+(?:\.[a-z0-9-]+)+"),
    "host": (HOST, r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}\b"),
}


@pytest.mark.parametrize("piece", ["a", "a-", "a.", "1", "a@"])
@pytest.mark.parametrize("answer", ["{}", '{{"value": "{}"}}'])
def test_a_long_answer_is_anonymised_quickly(piece, answer):
    body = answer.format(piece * (40_000 // len(piece))).encode()
    start = time.perf_counter()
    assert anonymize_body(body, "text/plain") is not None
    assert time.perf_counter() - start < 2


@pytest.mark.parametrize("name", ["mail", "host"])
def test_the_same_places_are_found_as_with_the_plain_pattern(name):
    fast, source = _PLAIN[name]
    plain = re.compile(source, _FLAGS)
    pieces = ["a", "b", "de", "1", ".", ".", "-", "_", "@", "%", "+", " ", "ä", "/", ".com"]
    rng = random.Random(7)
    for _ in range(20_000):
        text = "".join(rng.choices(pieces, k=rng.randrange(1, 14)))
        expected = [m.span() for m in plain.finditer(text)]
        assert [m.span() for m in fast.finditer(text)] == expected, repr(text)
        assert fast.sub("#", text) == plain.sub("#", text), repr(text)
