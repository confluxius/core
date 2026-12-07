import json
import subprocess
import sys
import time
import tomllib
from pathlib import Path

import psutil
import pytest
from net import free_port

from tools import gate, import_cost, measure
from tools.measure import build_parser, parse_sse_events, stop_tree, summarize, wait_for_api

ROOT = Path(__file__).resolve().parents[2]
BUDGET = tomllib.loads((ROOT / "budget.toml").read_text(encoding="utf-8"))

WITHIN = {
    "rss_mb": 120.0,
    "cpu_median_percent": 3.0,
    "cpu_max_10min_percent": 9.0,
    "core_saturation_seconds": 0,
    "lag_p99_ms": 12.0,
    "lag_max_ms": 80.0,
    "cold_start_seconds": 4.2,
}


def test_budget_file_has_every_checked_figure_for_both_devices():
    for device in ("pi2", "pi4"):
        assert set(gate.CHECKED) <= set(BUDGET[device])
        assert BUDGET[device]["rss_target_mb"] <= BUDGET[device]["rss_mb"]


def test_measurement_within_budget_passes():
    assert gate.check(WITHIN, BUDGET["pi2"]) == []


def test_each_exceeded_figure_is_named():
    measurement = {**WITHIN, "rss_mb": 451.0, "lag_max_ms": 600.0}
    assert gate.check(measurement, BUDGET["pi2"]) == [
        "rss_mb: 451.0 exceeds the budget of 450",
        "lag_max_ms: 600.0 exceeds the budget of 500",
    ]


def test_same_measurement_can_pass_on_pi2_and_fail_on_pi4():
    measurement = {**WITHIN, "cpu_median_percent": 30.0}
    assert gate.check(measurement, BUDGET["pi2"]) == []
    assert gate.check(measurement, BUDGET["pi4"]) == [
        "cpu_median_percent: 30.0 exceeds the budget of 20"
    ]


def test_missing_figure_fails_instead_of_passing_silently():
    measurement = {key: value for key, value in WITHIN.items() if key != "lag_p99_ms"}
    assert gate.check(measurement, BUDGET["pi2"]) == ["lag_p99_ms: not measured"]


def test_gate_command_returns_exit_code(tmp_path, capsys):
    good = tmp_path / "good.json"
    good.write_text(json.dumps(WITHIN), encoding="utf-8")
    bad = tmp_path / "bad.json"
    bad.write_text(json.dumps({**WITHIN, "cold_start_seconds": 31}), encoding="utf-8")
    budget = str(ROOT / "budget.toml")

    assert gate.main([str(good), "--device", "pi2", "--budget", budget]) == 0
    assert "gate passed for pi2" in capsys.readouterr().out
    assert gate.main([str(bad), "--device", "pi2", "--budget", budget]) == 1
    assert "GATE FAILED cold_start_seconds" in capsys.readouterr().out


def test_summarize_reduces_samples_to_budget_figures():
    cpu = [10.0, 20.0, 99.0, 100.0, 97.0, 30.0, 96.0]
    rss = [100.0, 130.5, 120.0]
    assert summarize(cpu, rss) == {
        "rss_mb": 130.5,
        "cpu_median_percent": 96.0,
        "cpu_max_10min_percent": 64.6,
        "core_saturation_seconds": 3,
    }


def test_summarize_uses_a_rolling_ten_minute_window_for_long_runs():
    cpu = [0.0] * 600 + [100.0] * 600 + [0.0] * 600
    result = summarize(cpu, [1.0])
    assert result["cpu_max_10min_percent"] == 100.0
    assert result["cpu_median_percent"] == 0.0
    assert result["core_saturation_seconds"] == 600


def start_tree(tmp_path):
    """Start a process that starts a second one; return (Popen, every process of the tree).

    The second process creates a file once it runs, so the snapshot is complete even
    where each interpreter is started through a launcher (virtual environment on Windows).
    """
    ready = tmp_path / "ready"
    grandchild = f"import time; open({str(ready)!r}, 'w').close(); time.sleep(60)"
    parent = (
        "import subprocess, sys, time; "
        f"subprocess.Popen([sys.executable, '-c', {grandchild!r}]); time.sleep(60)"
    )
    child = subprocess.Popen([sys.executable, "-c", parent])
    deadline = time.monotonic() + 20
    while not ready.exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    root = psutil.Process(child.pid)
    tree = [root, *root.children(recursive=True)]
    if not ready.exists():
        kill_all(tree)
        raise AssertionError("the second process did not start in time")
    return child, tree


def kill_all(processes):
    for process in processes:
        try:
            process.kill()
        except psutil.Error:
            pass


def test_stop_tree_ends_the_child_and_everything_it_started(tmp_path):
    child, tree = start_tree(tmp_path)
    try:
        assert len(tree) >= 2
        stop_tree(child)
        assert [process.pid for process in tree if process.is_running()] == []
    finally:
        kill_all(tree)


def test_stop_tree_stops_known_processes_when_the_started_one_is_already_gone(tmp_path):
    child, tree = start_tree(tmp_path)
    try:
        assert len(tree) >= 2
        tree[0].kill()
        tree[0].wait(10)
        stop_tree(child, tree)
        assert [process.pid for process in tree if process.is_running()] == []
    finally:
        kill_all(tree)


def test_gate_finds_the_budget_from_any_working_directory(tmp_path, monkeypatch):
    measurement = tmp_path / "m.json"
    measurement.write_text(json.dumps({key: 0 for key in gate.CHECKED}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    assert gate.main([str(measurement), "--device", "pi4"]) == 0


def test_measure_refuses_a_platform_in_diagnose_mode(tmp_path):
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "confluxius.yaml").write_text("lifecycle: klingon\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="diagnose mode"):
        measure.measure(2, tmp_path)


def test_measure_rejects_durations_below_thirty_seconds(tmp_path):
    with pytest.raises(SystemExit):
        measure.main(["--duration", "5", "--work-dir", str(tmp_path), "--out", str(tmp_path / "o")])


def test_add_metrics_copies_the_resources_with_their_counters():
    resources = [{"id": "dev1", "transactions": 3, "connections": 1}]
    result: dict = {}
    measure.add_metrics(
        result,
        {"lag_p99_ms": 1.0, "lag_max_ms": 2.0, "bus_transactions": 3, "resources": resources},
    )
    assert result["resources"] == resources and result["bus_transactions"] == 3
    bare: dict = {}
    measure.add_metrics(bare, {"lag_p99_ms": 1.0, "lag_max_ms": 2.0})
    assert bare["resources"] == [] and bare["bus_transactions"] == 0


def test_measure_copies_messages_per_resource():
    resources = [{"id": "broker1", "status": "open", "messages": 12, "dropped": 1}]
    result: dict = {}
    measure.add_metrics(result, {"lag_p99_ms": 1.0, "lag_max_ms": 2.0, "resources": resources})
    assert result["resources"][0]["messages"] == 12


def test_measure_copies_the_scheduler_counters():
    counters = {"dev": {"main": {"runs": 120, "skipped": 0, "errors": 0, "postprocess_errors": 0}}}
    result: dict = {}
    measure.add_metrics(result, {"lag_p99_ms": 1.0, "lag_max_ms": 2.0, "scheduler": counters})
    assert result["scheduler"] == counters
    bare: dict = {}
    measure.add_metrics(bare, {"lag_p99_ms": 1.0, "lag_max_ms": 2.0})
    assert bare["scheduler"] == {}


def test_database_size_counts_all_files(tmp_path):
    for name, size in (("confluxius.db", 4096), ("confluxius.db-wal", 100), ("other", 7)):
        (tmp_path / name).write_bytes(b"x" * size)
    assert measure.database_bytes(tmp_path) == 4196


def test_import_cost_reports_growth_for_a_fresh_module():
    from tools.import_cost import import_cost

    assert import_cost(["xml.dom.minidom"]) >= 0.0


def test_import_cost_cli_prints_one_json_line(capsys):
    from tools.import_cost import main

    assert main(["csv"]) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["modules"] == ["csv"] and "rss_mb" in result and "machine" in result


def test_parse_sse_events_skips_keepalive():
    lines = [
        "retry: 5000",
        "",
        "event: snapshot",
        "data: {}",
        "",
        ": keepalive",
        "",
        "event: state",
        "data: {}",
        "",
    ]
    assert parse_sse_events(lines) == ["snapshot", "state"]


def test_measure_options_for_the_web_layer():
    args = build_parser().parse_args(
        ["--work-dir", "w", "--out", "o", "--stream-clients", "1", "--poll-seconds", "5"]
    )
    assert (args.web_port, args.stream_clients, args.poll_seconds) == (8470, 1, 5.0)


def test_write_web_config_keeps_a_hand_written_file(tmp_path):
    measure.write_web_config(tmp_path, 8471, web_enabled=False)
    text = (tmp_path / "confluxius.yaml").read_text(encoding="utf-8")
    assert "enabled: false" in text and "port: 8471" in text
    measure.write_web_config(tmp_path, 8472, web_enabled=True)  # our own file: rewritten
    assert "enabled: true" in (tmp_path / "confluxius.yaml").read_text(encoding="utf-8")
    (tmp_path / "confluxius.yaml").write_text("language: de\n", encoding="utf-8")
    measure.write_web_config(tmp_path, 8473, web_enabled=True)
    assert (tmp_path / "confluxius.yaml").read_text(encoding="utf-8") == "language: de\n"


def test_stream_client_keeps_one_connection_through_a_silence(monkeypatch):
    import http.server
    import threading

    class Stub(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(b"retry: 5000\n\nevent: snapshot\ndata: {}\n\n")
            self.wfile.flush()
            time.sleep(1.0)  # silent, but shorter than the stream timeout
            self.wfile.write(b"event: state\ndata: {}\n\n")
            self.wfile.flush()
            time.sleep(5.0)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(measure, "STREAM_TIMEOUT", 3.0)
    clients = measure.LoadClients(server.server_address[1], 1, 0.0)
    try:
        clients.start()
        deadline = time.monotonic() + 3.0
        while clients.stream_events < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        began = time.monotonic()
        clients.close()  # must not wait for the server or the stream timeout
        assert time.monotonic() - began < 1.5
    finally:
        server.shutdown()
        server.server_close()
    assert (clients.stream_events, clients.stream_connects) == (2, 1)


def test_import_cost_without_psutil(monkeypatch, capsys):
    monkeypatch.setitem(sys.modules, "psutil", None)
    assert import_cost.main(["json"]) == 2
    assert "psutil is required" in capsys.readouterr().err


def test_wait_for_api_stops_when_child_died():
    started = time.monotonic()
    assert wait_for_api(free_port(), timeout=30, alive=lambda: False) is False
    assert time.monotonic() - started < 2


def test_stream_reader_uses_http_10_and_caps_buffer():
    import http.server
    import threading

    release = threading.Event()
    request_lines: list[str] = []

    class Stub(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            request_lines.append(self.requestline)
            self.send_response(200)  # HTTP/1.0 by default: no chunked encoding
            self.send_header("Content-Type", "text/event-stream")
            self.end_headers()
            self.wfile.write(b"x" * 100_000)  # no line break at all
            self.wfile.flush()
            release.wait(10)  # keep the connection open: only the cap may end the read

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    clients = measure.LoadClients(server.server_address[1], 1, 0.0)
    reader = threading.Thread(target=clients._read_stream, daemon=True)
    try:
        reader.start()
        reader.join(timeout=5)
        assert not reader.is_alive()
    finally:
        clients.stop.set()
        release.set()
        reader.join(timeout=5)
        server.shutdown()
        server.server_close()
    assert request_lines == ["GET /api/v1/events HTTP/1.0"]
    assert (clients.stream_events, clients.stream_connects) == (0, 1)


def test_anonymize_shelly_is_generic(tmp_path):
    from tools import anonymize_shelly

    source, out = tmp_path / "raw", tmp_path / "fx"
    source.mkdir()
    (source / "a-shelly.json").write_text('{"mac": "AABB11223344", "name": "Kitchen"}')
    (source / "a-status.json").write_text('{"ip": "10.1.2.3"}')
    (source / "a-config.json").write_text('{"sys": {"device": {"name": "Kitchen"}}}')
    (source / "b-settings.json").write_text('{"ssid": "Home", "lat": 1.5}')
    code = anonymize_shelly.main(
        ["--in", str(source), "--out", str(out), "--device", "a=gen2_x", "--device", "b=gen1_y"]
    )
    assert code == 0
    assert sorted(p.name for p in out.iterdir()) == [
        "gen1_y_settings.json",
        "gen2_x_config.json",
        "gen2_x_shelly.json",
        "gen2_x_status.json",
    ]
    text = "".join(p.read_text() for p in out.iterdir())
    for secret in ("AABB11223344", "Kitchen", "10.1.2.3", "Home"):
        assert secret not in text
    assert "192.0.2.1" in text


class FakeTime:
    def __init__(self):
        self.now = 0.0

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += max(0.0, seconds)


def test_sampling_ends_after_the_duration_even_if_a_sample_is_slow():
    from tools.measure import sample_loop

    fake = FakeTime()
    taken = []

    def sample():
        taken.append(fake.now)
        fake.now += 1.5  # one sample takes longer than the interval

    sample_loop(10, sample, clock=fake.clock, sleep=fake.sleep, alive=lambda: True)

    assert 9.9 <= fake.now <= 11.6
    assert len(taken) < 10


def test_sampling_follows_the_clock_at_one_per_second():
    from tools.measure import sample_loop

    fake = FakeTime()
    taken = []

    sample_loop(5, lambda: taken.append(fake.now), clock=fake.clock, sleep=fake.sleep)

    assert taken == [1.0, 2.0, 3.0, 4.0, 5.0]


def test_sampling_stops_with_an_error_when_the_platform_ends():
    import pytest

    from tools.measure import sample_loop

    fake = FakeTime()
    with pytest.raises(RuntimeError, match="exited"):
        sample_loop(
            10, lambda: None, clock=fake.clock, sleep=fake.sleep, alive=lambda: fake.now < 3
        )


def test_sampling_never_sleeps_a_negative_time():
    from tools.measure import sample_loop

    fake = FakeTime()
    slept = []

    def clock():
        fake.now += 0.002  # time passes between two readings
        return fake.now

    def sleep(seconds):
        slept.append(seconds)
        fake.sleep(seconds)

    def sample():
        fake.now += 0.997  # ends just before the next second

    sample_loop(5, sample, clock=clock, sleep=sleep)

    assert min(slept) >= 0
