"""Drive a probe on a fake clock until it ends."""

import asyncio
from collections.abc import Awaitable, Callable


async def drive(
    task: asyncio.Task,
    clock,
    step: float = 0.5,
    *,
    pause: float = 0.01,
    each: Callable[[], Awaitable[None]] | None = None,
    limit: float = 60.0,
):
    """Advance `clock` by `step` until `task` ends, for at most `limit` seconds of real time.

    Real time passes between the steps too: the probe does part of its work in threads (a
    throwaway directory, the series store), and on a slow machine a fixed number of steps ran
    out before the probe even began to wait on the clock; it then waited for good."""

    async def run():
        while not task.done():
            if each is not None:
                await each()
            await asyncio.sleep(pause)
            await clock.advance(step)
        return await task

    return await asyncio.wait_for(run(), limit)
