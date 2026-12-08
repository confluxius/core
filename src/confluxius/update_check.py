"""The daily look for a newer release: one GET request to the release list of the project.

The platform only reports; it never installs anything on its own. The address is built from the
configured repository, nothing of the answer is logged and any failure keeps the old status."""

from __future__ import annotations

import http.client
import logging
import re
from collections.abc import Awaitable, Callable, Mapping

from confluxius.core.clock import Clock
from confluxius.geocode import fetch_json

log = logging.getLogger(__name__)

RELEASE_URL = "https://api.github.com/repos/{repository}/releases/latest"
FIRST_DELAY_SECONDS = 60.0
INTERVAL_SECONDS = 86400.0
RETRY_SECONDS = 3600.0  # after a request that failed
MAX_TEXT = 200
_VERSION = re.compile(r"[vV]?(\d+(?:\.\d+)*)")

Fetcher = Callable[[str, Mapping[str, str]], Awaitable[object]]


def parse_version(text: str) -> tuple[int, ...] | None:
    """`v0.10.0` as (0, 10, 0); None for anything that is not a plain dotted number."""
    found = _VERSION.fullmatch(text.strip()) if isinstance(text, str) else None
    if found is None:
        return None
    return tuple(int(part) for part in found.group(1).split("."))


def is_newer(latest: str, current: str) -> bool:
    """Whether `latest` is a higher version than `current`, compared as numbers."""
    wanted, have = parse_version(latest), parse_version(current)
    if wanted is None or have is None:
        return False
    size = max(len(wanted), len(have))
    pad = (0,) * size
    return wanted + pad[len(wanted) :] > have + pad[len(have) :]


class UpdateChecker:
    def __init__(
        self,
        clock: Clock,
        current: str,
        repository: str,
        enabled: bool,
        fetch: Fetcher = fetch_json,
    ) -> None:
        self._clock = clock
        self._current = current
        self._repository = repository
        self._enabled = enabled
        self._fetch = fetch
        self._latest: str | None = None
        self._url: str | None = None
        self._checked_at: str | None = None

    @property
    def enabled(self) -> bool:
        return self._enabled

    async def check(self) -> bool:
        """Ask once; False if the request failed, which leaves the status as it was."""
        if not self._enabled:
            return True
        headers = {
            "Accept": "application/vnd.github+json",
            "User-Agent": f"confluxius/{self._current}",
        }
        try:
            answer = await self._fetch(RELEASE_URL.format(repository=self._repository), headers)
        except (OSError, ValueError, http.client.HTTPException, RecursionError):
            log.info("the check for a newer release failed")
            return False
        self._checked_at = self._clock.utc_now().isoformat()
        self._latest, self._url = self._release(answer)
        if self._latest is None:
            # nothing from the answer in the log: it is not ours
            log.info("the answer holds no usable release")
        return True

    @staticmethod
    def _release(answer: object) -> tuple[str | None, str | None]:
        """The version and page of a published release; (None, None) for anything else."""
        if not isinstance(answer, dict) or answer.get("draft") or answer.get("prerelease"):
            return None, None
        tag, url = answer.get("tag_name"), answer.get("html_url")
        if not isinstance(tag, str) or len(tag) > MAX_TEXT or parse_version(tag) is None:
            return None, None
        if not isinstance(url, str) or len(url) > MAX_TEXT or not url.startswith("https://"):
            url = None
        return tag.strip().lstrip("vV"), url

    async def run(self) -> None:
        """Check 60 seconds after the start and then once a day, after a failed request again in
        an hour, until cancelled."""
        if not self._enabled:
            return
        await self._clock.sleep(FIRST_DELAY_SECONDS)
        while True:
            answered = await self.check()
            await self._clock.sleep(INTERVAL_SECONDS if answered else RETRY_SECONDS)

    def status(self) -> dict[str, object]:
        latest = self._latest
        return {
            "current": self._current,
            "latest": latest,
            "newer": latest is not None and is_newer(latest, self._current),
            "checked_at": self._checked_at,
            "url": self._url if latest is not None else None,
            "enabled": self._enabled,
        }
