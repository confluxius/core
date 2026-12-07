"""Start the platform, observe it from outside, write the figures the gate checks.

Usage: python tools/measure.py --duration 600 --work-dir /tmp/confluxius-measure --out m.json
The platform runs as a child process with its configuration and data below
--work-dir. CPU percent refers to one core. Needs psutil (development dependency).
"""

from __future__ import annotations

import argparse
import http.client
import json
import math
import os
import signal
import socket
import statistics
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterable
from pathlib import Path

CPU_FREQ_FILE = Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq")
SATURATED_PERCENT = 95.0
WINDOW_SAMPLES = 600  # ten minutes at one sample per second
CLIENT_TIMEOUT = 10.0  # seconds, for connects and plain requests of a load client
READ_SLICE = 0.5  # seconds; how often a stream thread looks at the stop event
STREAM_TIMEOUT = 45.0  # read timeout of the stream; the server is silent up to 15 s
API_READY_SECONDS = 30.0
MAX_STREAM_BUFFER = 65_536  # bytes of head or unfinished line a stream reader keeps
CONFIG_MARKER = "# written by tools/measure.py\n"


def sample_loop(
    duration: float,
    sample: Callable[[], None],
    *,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
    alive: Callable[[], bool] = lambda: True,
) -> None:
    """Call `sample` once per second of the monotonic clock until `duration` seconds have
    passed. A slow sample does not stretch the run: the next one follows the clock, missed
    seconds are skipped. Raises RuntimeError if the platform ends before."""
    start = clock()
    tick = 1
    while tick <= duration:
        sleep(max(0.0, start + tick - clock()))
        if not alive():
            raise RuntimeError("platform exited during the measurement")
        sample()
        tick = max(tick + 1, math.floor(clock() - start) + 1)


def summarize(cpu_samples: list[float], rss_samples: list[float]) -> dict[str, float]:
    """Reduce one-per-second samples to the budget figures."""
    window = min(WINDOW_SAMPLES, len(cpu_samples))
    rolling = [
        statistics.fmean(cpu_samples[i : i + window]) for i in range(len(cpu_samples) - window + 1)
    ]
    longest = current = 0
    for sample in cpu_samples:
        current = current + 1 if sample >= SATURATED_PERCENT else 0
        longest = max(longest, current)
    return {
        "rss_mb": round(max(rss_samples), 1),
        "cpu_median_percent": round(statistics.median(cpu_samples), 1),
        "cpu_max_10min_percent": round(max(rolling), 1),
        "core_saturation_seconds": longest,
    }


def database_bytes(data_dir: Path) -> int:
    """Total size of the database file and its WAL and shared-memory files."""
    total = 0
    for suffix in ("", "-wal", "-shm"):
        try:
            total += (data_dir / f"confluxius.db{suffix}").stat().st_size
        except FileNotFoundError:
            pass
    return total


def stop_tree(child: subprocess.Popen, known: Iterable = ()) -> None:
    """Terminate the child, everything it started and every process in `known`.

    `known` holds processes seen earlier; they are stopped even if the child itself
    has already gone and its descendants can no longer be found through it.
    """
    import psutil

    processes = {process.pid: process for process in known}
    try:
        root = psutil.Process(child.pid)
        for process in [*root.children(recursive=True), root]:
            processes.setdefault(process.pid, process)
    except psutil.NoSuchProcess:
        pass
    targets = list(processes.values())
    for process in targets:
        try:
            process.terminate()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
    _, alive = psutil.wait_procs(targets, timeout=30)
    for process in alive:
        try:
            process.kill()
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass


def parse_sse_events(lines: Iterable[str]) -> list[str]:
    """Names of the events in the lines of a server-sent event stream.

    Comment lines (keepalive) and other fields (retry, data) do not count.
    """
    return [
        line.rstrip("\r\n")[len("event:") :].strip() for line in lines if line.startswith("event:")
    ]


def get_status(port: int, path: str) -> int | None:
    """HTTP status of a GET to the local status API, or None when it failed; never raises."""
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=CLIENT_TIMEOUT)
    try:
        connection.request("GET", path)
        response = connection.getresponse()
        response.read()
        return response.status
    except (OSError, http.client.HTTPException):
        return None
    finally:
        connection.close()


def wait_for_api(
    port: int, timeout: float = API_READY_SECONDS, alive: Callable[[], bool] | None = None
) -> bool:
    """True once GET /api/v1/health answers 200; false after `timeout` seconds or once `alive()` is false."""
    deadline = time.monotonic() + timeout
    while True:
        if alive is not None and not alive():
            return False
        if get_status(port, "/api/v1/health") == 200:
            return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.5)


class LoadClients:
    """Threads that read the status API like a browser would; they keep counters only."""

    def __init__(self, port: int, stream_clients: int, poll_seconds: float) -> None:
        self.port = port
        self.stream_clients = stream_clients
        self.poll_seconds = poll_seconds
        self.stop = threading.Event()
        self.stream_events = 0
        self.stream_connects = 0
        self.poll_requests = 0
        self.poll_errors = 0
        self._lock = threading.Lock()
        self._threads: list[threading.Thread] = []

    def start(self) -> None:
        targets = [self._stream] * self.stream_clients
        if self.poll_seconds > 0:
            targets.append(self._poll)
        for target in targets:
            thread = threading.Thread(target=target, daemon=True)
            thread.start()
            self._threads.append(thread)

    def close(self) -> None:
        self.stop.set()  # stream threads look at it every READ_SLICE seconds
        for thread in self._threads:
            thread.join(timeout=CLIENT_TIMEOUT + 2)

    def _stream(self) -> None:
        while not self.stop.is_set():
            try:
                self._read_stream()
            except OSError:
                pass  # connect failed or connection lost: reconnect
            self.stop.wait(1.0)

    def _read_stream(self) -> None:
        """One connection: count its events until it ends, goes silent too long or stop is set."""
        request = (
            f"GET /api/v1/events HTTP/1.0\r\nHost: 127.0.0.1:{self.port}\r\n"
            "Accept: text/event-stream\r\nConnection: close\r\n\r\n"
        )
        # Raw socket: a read timeout on a buffered file object cannot be resumed, and
        # shutdown() from another thread does not wake a blocked read on Windows.
        with socket.create_connection(("127.0.0.1", self.port), timeout=CLIENT_TIMEOUT) as sock:
            sock.sendall(request.encode("ascii"))
            sock.settimeout(READ_SLICE)
            buffer = b""
            connected = False
            last_data = time.monotonic()
            while not self.stop.is_set():
                try:
                    data = sock.recv(4096)
                except TimeoutError:
                    if time.monotonic() - last_data > STREAM_TIMEOUT:
                        return
                    continue
                if not data:
                    return  # the server closed the stream
                last_data = time.monotonic()
                buffer += data
                if not connected:
                    if b"\r\n\r\n" not in buffer:
                        if len(buffer) > MAX_STREAM_BUFFER:
                            return  # a head that never ends
                        continue
                    head, _, buffer = buffer.partition(b"\r\n\r\n")
                    if head.split(b"\r\n", 1)[0].split()[1:2] != [b"200"]:
                        return
                    connected = True
                    with self._lock:
                        self.stream_connects += 1
                *lines, buffer = buffer.split(b"\n")
                if len(buffer) > MAX_STREAM_BUFFER:
                    return  # a line that never ends: drop the connection, the caller reconnects
                found = len(parse_sse_events(line.decode("utf-8", "replace") for line in lines))
                if found:
                    with self._lock:
                        self.stream_events += found

    def _poll(self) -> None:
        while not self.stop.is_set():
            ok = get_status(self.port, "/api/v1/states") == 200
            with self._lock:
                self.poll_requests += 1
                self.poll_errors += 0 if ok else 1
            self.stop.wait(self.poll_seconds)


def write_web_config(config_dir: Path, web_port: int, web_enabled: bool) -> None:
    """Write the web section; a configuration written by hand stays as it is."""
    path = config_dir / "confluxius.yaml"
    if path.exists() and not path.read_text(encoding="utf-8").startswith(CONFIG_MARKER):
        return
    enabled = "true" if web_enabled else "false"
    path.write_text(
        f"{CONFIG_MARKER}web:\n  enabled: {enabled}\n  port: {web_port}\n", encoding="utf-8"
    )


def add_metrics(result: dict, metrics: dict) -> None:
    """Copy the figures of the platform's metrics.json into the measurement."""
    result["lag_p99_ms"] = metrics["lag_p99_ms"]
    result["lag_max_ms"] = metrics["lag_max_ms"]
    result["bus_transactions"] = metrics.get("bus_transactions", 0)
    result["resources"] = metrics.get("resources", [])
    result["scheduler"] = metrics.get("scheduler", {})


def measure(
    duration: int,
    work_dir: Path,
    startup_timeout: float = 120.0,
    web_port: int = 8470,
    stream_clients: int = 0,
    poll_seconds: float = 0.0,
) -> dict:
    import psutil

    config_dir, data_dir = work_dir / "config", work_dir / "data"
    config_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)
    web_load = stream_clients > 0 or poll_seconds > 0
    write_web_config(config_dir, web_port, web_load)
    metrics_file = data_dir / "metrics.json"
    metrics_file.unlink(missing_ok=True)
    env = {
        **os.environ,
        "CONFLUXIUS_CONFIG_DIR": str(config_dir),
        "CONFLUXIUS_DATA_DIR": str(data_dir),
    }

    seen: dict = {}
    clients: LoadClients | None = None
    api_ok: bool | None = None
    started = time.monotonic()
    child = subprocess.Popen([sys.executable, "-m", "confluxius"], env=env)
    try:
        while not metrics_file.exists():
            if child.poll() is not None:
                raise RuntimeError(f"platform exited with code {child.returncode} during start")
            if time.monotonic() - started > startup_timeout:
                raise RuntimeError("platform did not become ready in time")
            time.sleep(0.05)
        cold_start = time.monotonic() - started
        mode = json.loads(metrics_file.read_text(encoding="utf-8")).get("mode")
        if mode != "normal":
            raise RuntimeError("platform is in diagnose mode")

        if web_load:
            api_ok = wait_for_api(web_port, alive=lambda: child.poll() is None)
            if stream_clients > 0 and not api_ok:
                raise RuntimeError("status API not reachable")
            clients = LoadClients(web_port, stream_clients, poll_seconds)
            clients.start()
        elif get_status(web_port, "/api/v1/health") is not None:
            raise RuntimeError("status API answers although web is disabled")

        root = psutil.Process(child.pid)
        cpu_samples, rss_samples, freq_samples = [], [], []

        def sample() -> None:
            cpu = rss = 0.0
            # A virtual environment on Windows starts Python through a launcher,
            # so the interpreter is a child of the process we started.
            for process in [root, *root.children(recursive=True)]:
                process = seen.setdefault(process.pid, process)
                cpu += process.cpu_percent(interval=None)
                rss += process.memory_info().rss
            cpu_samples.append(cpu)
            rss_samples.append(rss / 1_000_000)
            if CPU_FREQ_FILE.exists():
                freq_samples.append(int(CPU_FREQ_FILE.read_text()) / 1000)

        sample_loop(duration, sample, alive=lambda: child.poll() is None)
        metrics = json.loads(metrics_file.read_text(encoding="utf-8"))
    finally:
        if clients is not None:
            clients.close()
        stop_tree(child, seen.values())

    # The first CPU sample of every process is 0.0 by definition of psutil; drop it.
    result = summarize(cpu_samples[1:] or cpu_samples, rss_samples)
    result["cold_start_seconds"] = round(cold_start, 2)
    add_metrics(result, metrics)
    result["duration_seconds"] = duration
    result["db_bytes"] = database_bytes(data_dir)
    if api_ok is not None:
        result["api_ok"] = api_ok
    result["web_listening"] = bool(api_ok)
    if clients is not None:
        result["stream_events"] = clients.stream_events
        result["stream_connects"] = clients.stream_connects
        result["poll_requests"] = clients.poll_requests
        result["poll_errors"] = clients.poll_errors
    if freq_samples:
        result["cpu_freq_min_mhz"] = round(min(freq_samples))
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--duration", type=int, default=60, help="seconds to observe")
    parser.add_argument("--work-dir", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--web-port", type=int, default=8470, help="port of the status API")
    parser.add_argument("--stream-clients", type=int, default=0, help="clients on the event stream")
    parser.add_argument(
        "--poll-seconds", type=float, default=0.0, help="interval of GET /api/v1/states, 0 = off"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.duration < 30:
        parser.error("--duration must be at least 30 seconds")
    if args.duration < 600:
        print("note: cpu_max_10min_percent covers the whole run", file=sys.stderr)

    def stop_on_sigterm(signum, frame):
        raise SystemExit(143)  # lets `finally: stop_tree(...)` run

    signal.signal(signal.SIGTERM, stop_on_sigterm)
    result = measure(
        args.duration,
        args.work_dir,
        web_port=args.web_port,
        stream_clients=args.stream_clients,
        poll_seconds=args.poll_seconds,
    )
    args.out.write_text(json.dumps(result, indent=2), encoding="utf-8")
    print(json.dumps(result, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
