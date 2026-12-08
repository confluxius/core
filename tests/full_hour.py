"""For tests with hourly prices: what they expect holds only within one hour."""

import time
from collections.abc import Callable

MARGIN = 90.0  # longer than such a test takes


def keep_away_from_the_full_hour(
    *, clock: Callable[[], float] = time.time, sleep: Callable[[float], None] = time.sleep
) -> None:
    """In the last seconds of an hour, wait until the next one has begun."""
    left = 3600 - clock() % 3600
    if left <= MARGIN:
        sleep(left + 1)
