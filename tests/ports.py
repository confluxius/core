"""Ports for tests that start their server a moment later.

A port from `bind(0)` comes from the range the system hands out on its own: before the server binds
it, another test process may get it, as a listener or as the local end of a connection. These ports
lie below that range, and every worker of a parallel run has its own block of them."""

import itertools
import os
import socket

FIRST, BLOCK, BLOCKS = 20000, 500, 24  # 20000 to 31999
_calls = itertools.count()


def block(worker: str) -> range:
    """The ports of an xdist worker ("gw3"); any other name counts as the first one."""
    number = int(worker[2:]) if worker.startswith("gw") else 0
    start = FIRST + number % BLOCKS * BLOCK
    return range(start, start + BLOCK)


def _can_bind(host: str, port: int) -> bool:
    with socket.socket() as probe:
        try:
            probe.bind((host, port))
        except OSError:
            return False
    return True


def free_port() -> int:
    mine = block(os.environ.get("PYTEST_XDIST_WORKER", ""))
    for _ in mine:
        port = mine[next(_calls) % len(mine)]
        # both: some tests listen on 0.0.0.0, and Windows allows that beside a busy 127.0.0.1
        if _can_bind("127.0.0.1", port) and _can_bind("0.0.0.0", port):
            return port
    raise RuntimeError("no free port left in the block of this worker")
