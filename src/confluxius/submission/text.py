"""The rules for free text in a submission file.

`scrub` is the Python twin of `scrub()` in `ui/src/profileReport.ts`; both are checked against
`tests/fixtures/scrub_cases.json`. All patterns are `re.ASCII`: word boundaries and digits of
JavaScript are ASCII, those of Python are not, and a number behind an umlaut would otherwise stay."""

from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Callable, Iterator, Sequence
from urllib.parse import unquote_plus

REMOVED = "[entfernt]"
# a parameter or key whose name holds one of these carries a credential
SECRET_NAMES = ("user", "pass", "password", "token", "key", "auth")
_MASK = "XXX"
# characters that turn the reading direction around: `exe.png` could be shown for another name
_DIRECTION = frozenset(
    map(chr, (0x061C, 0x200E, 0x200F, *range(0x202A, 0x202F), *range(0x2066, 0x206A)))
)
_MIN_KNOWN = 3  # a shorter name would eat ordinary words
_FLAGS = re.ASCII | re.IGNORECASE


class _Finder:
    """`sub` and `finditer` like a pattern, for the two things a plain pattern looks for in time
    that grows with the square of the text: it tries again at every character of a long word,
    and a device may answer with 128 KiB."""

    def __init__(self, spans: Callable[[str], Iterator[tuple[int, int]]]) -> None:
        self._spans = spans

    def finditer(self, text: str) -> Iterator[re.Match[str]]:
        for start, end in self._spans(text):
            found = _ANY.fullmatch(text, start, end)
            assert found is not None
            yield found

    def sub(self, replacement: str, text: str) -> str:
        parts: list[str] = []
        done = 0
        for start, end in self._spans(text):
            parts += (text[done:start], replacement)
            done = end
        return "".join(parts) + text[done:]


_ANY = re.compile(r"(?s).*")
# a whole word, with the domain if one follows: every character is looked at once
_LOCAL_PART = re.compile(r"[a-z0-9._%+-]+(@[a-z0-9-]+(?:\.[a-z0-9-]+)+)?", _FLAGS)
_NAME_CHAIN = re.compile(r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)*", _FLAGS)
_NAME_ENDING = re.compile(r"\.[a-z]{2,}\b", _FLAGS)


def _mails(text: str) -> Iterator[tuple[int, int]]:
    return (found.span() for found in _LOCAL_PART.finditer(text) if found.group(1))


def _hosts(text: str) -> Iterator[tuple[int, int]]:
    """A chain of labels up to its last part that can be a top-level domain."""
    endings = [found.span() for found in _NAME_ENDING.finditer(text)]
    points = [point for point, _ in endings]
    for chain in _NAME_CHAIN.finditer(text):
        # the last ending whose point lies inside the chain, behind its first label
        last = bisect_left(points, chain.end()) - 1
        if last >= 0 and points[last] > chain.start():
            yield chain.start(), endings[last][1]


MAIL = _Finder(_mails)
MAC = re.compile(
    r"(?<![0-9a-f])(?:[0-9a-f]{2}([:-])[0-9a-f]{2}(?:\1[0-9a-f]{2}){4}|[0-9a-f]{12})(?![0-9a-f])",
    _FLAGS,
)
IPV4 = re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", re.ASCII)
HOST = _Finder(_hosts)
_IPV6 = re.compile(r"\b(?:[0-9a-f]{0,4}:){2,7}[0-9a-f]{0,4}\b", _FLAGS)
# a long run of letters and digits that looks like a serial number; `10000TL3` stays
IDENTIFIER = re.compile(r"\b(?=[a-z0-9]*\d{4})[a-z0-9]{10,}\b", _FLAGS)
LONG_NUMBER = re.compile(r"\b\d{8,}\b", re.ASCII)
# the same for a firmware, where a build time in front of the version is no serial number:
# `20230913-112003/v1.14.0-gcb84623` (Shelly, first generation)
_VERSION_LONG_NUMBER = re.compile(
    r"\b(?!20\d\d(?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])-\d{6}/v?\d+\.\d)\d{8,}\b",
    re.ASCII,
)


def remove_words(text: str, known: Sequence[str]) -> str:
    """Every occurrence of a known word, in any case, replaced. All words are looked for in the
    text as it came, so no word is found inside an inserted marker and a text cannot grow
    without limit; occurrences that overlap are replaced as one."""
    words = {name.strip() for name in known}
    words = sorted((w for w in words if len(w) >= _MIN_KNOWN), key=len, reverse=True)
    if not words:
        return text
    # a look-ahead finds a word that starts inside another one; at one place the longest wins
    either = "|".join(map(re.escape, words))
    parts: list[str] = []
    done = start = end = 0
    for found in re.finditer(f"(?=({either}))", text, flags=re.IGNORECASE):
        first, last = found.span(1)
        if first < end:
            end = max(end, last)
            continue
        if end:
            parts += (text[done:start], REMOVED)
            done = end
        start, end = first, last
    if end:
        parts += (text[done:start], REMOVED)
        done = end
    return "".join(parts) + text[done:]


def mask_query(path: str) -> tuple[str, list[str]]:
    """A path or address with the values of secret parameters masked, and those values as
    typed and decoded."""
    base, separator, query = path.partition("?")
    secrets: list[str] = []
    parameters = []
    for parameter in query.split("&"):
        name, equals, value = parameter.partition("=")
        if value and any(word in unquote_plus(name).lower() for word in SECRET_NAMES):
            secrets += dict.fromkeys((value, unquote_plus(value)))
            parameter = name + equals + _MASK
        parameters.append(parameter)
    return base + separator + "&".join(parameters), secrets


def scrub(text: str, *, version: bool = False, known: Sequence[str] = ()) -> str:
    """`text` without what could name a person, a device or a place. A firmware (`version`) is
    not an address: `1.2.3.4` stays there, and so does its build time."""
    text = remove_words(text, known)
    text = MAIL.sub(REMOVED, text)
    text = MAC.sub(REMOVED, text)
    if not version:
        text = HOST.sub(REMOVED, IPV4.sub(REMOVED, text))
    for pattern in (_IPV6, IDENTIFIER, _VERSION_LONG_NUMBER if version else LONG_NUMBER):
        text = pattern.sub(REMOVED, text)
    return text


def clean_controls(text: str) -> str:
    """Control and direction characters of foreign text replaced; line breaks and tabs stay."""
    return "".join(
        "?" if (c < " " and c not in "\n\t") or "\x7f" <= c <= "\x9f" or c in _DIRECTION else c
        for c in text
    )
