"""The rules for free text in a submission file."""

import json
from pathlib import Path

import pytest

from confluxius.submission.text import clean_controls, scrub

CASES = json.loads(
    (Path(__file__).resolve().parents[1] / "fixtures" / "scrub_cases.json").read_text("utf-8")
)


@pytest.mark.parametrize("case", CASES, ids=[c["in"] for c in CASES])
def test_shared_cases(case):
    assert scrub(case["in"], version=case["version"]) == case["out"]


@pytest.mark.parametrize(
    "secret", ["aa:bb:cc:11:22:33", "AABBCC112233", "AA-BB-CC-11-22-33", "max.muster@example.org"]
)
def test_mac_and_mail_are_removed(secret):
    text = scrub(f"hier {secret} da")
    assert secret not in text and "max.muster" not in text
    assert text.startswith("hier ") and text.endswith(" da")


def test_known_words():
    assert scrub("im Keller-WR", known=["Keller-WR"]) == "im [entfernt]"


def test_control_characters_are_replaced():
    assert clean_controls("a\x1b[31mb\x07\n\tc\x9b") == "a?[31mb?\n\tc?"
