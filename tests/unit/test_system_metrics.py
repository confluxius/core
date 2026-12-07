"""The readings of the overview page: every value alone, a value that cannot be read is None."""

import asyncio
from pathlib import Path

import pytest

from confluxius.system_metrics import CpuLoad, SystemMetrics

KEYS = {
    "cpu_percent",
    "memory_total",
    "memory_used",
    "disk_total",
    "disk_used",
    "swap_total",
    "swap_used",
    "cpu_freq_mhz",
    "database_used",
    "database_limit",
    "temperature_c",
    "uptime_seconds",
    "sunrise",
    "sunset",
}


class FakeSource:
    def __init__(
        self, *, temperature=47.2, disk_error=None, memory_error=None, swap_error=None, freq=1200.0
    ):
        self._temperature = temperature
        self._swap_error = swap_error
        self._freq = freq
        self._disk_error = disk_error
        self._memory_error = memory_error
        self.disk_paths = []

    def cpu_percent(self):
        return 12.5

    def memory(self):
        if self._memory_error:
            raise self._memory_error
        return (1000, 400)

    def swap(self):
        if self._swap_error:
            raise self._swap_error
        return (500, 100)

    def cpu_freq(self):
        return self._freq

    def disk(self, path):
        self.disk_paths.append(path)
        if self._disk_error:
            raise self._disk_error
        return (8000, 3000)

    def temperature(self):
        return self._temperature


def read(source, uptime=lambda: 12.34, data_dir=Path("/data"), database=None, sun=None):
    metrics = SystemMetrics(lambda: data_dir, uptime, source=source, database=database, sun=sun)
    return asyncio.run(metrics.read())


def test_read_returns_all_keys_and_no_path():
    reading = read(FakeSource())
    assert set(reading) == KEYS
    assert reading["cpu_percent"] == 12.5
    assert (reading["memory_total"], reading["memory_used"]) == (1000, 400)
    assert (reading["disk_total"], reading["disk_used"]) == (8000, 3000)
    assert reading["temperature_c"] == 47.2
    assert (reading["swap_total"], reading["swap_used"]) == (500, 100)
    assert reading["cpu_freq_mhz"] == 1200.0
    assert "data" not in " ".join(str(v) for v in reading.values())


def test_temperature_none_stays_none():
    reading = read(FakeSource(temperature=None))
    assert reading["temperature_c"] is None
    assert reading["cpu_percent"] == 12.5
    assert reading["memory_total"] == 1000


def test_a_failing_disk_is_none_and_the_rest_survive():
    reading = read(FakeSource(disk_error=OSError("gone")))
    assert reading["disk_total"] is None
    assert reading["disk_used"] is None
    assert reading["cpu_percent"] == 12.5
    assert (reading["memory_total"], reading["memory_used"]) == (1000, 400)


def test_a_failing_memory_is_none_and_the_rest_survive():
    reading = read(FakeSource(memory_error=OSError("gone")))
    assert reading["memory_total"] is None
    assert reading["memory_used"] is None
    assert (reading["disk_total"], reading["disk_used"]) == (8000, 3000)


def test_a_failing_swap_is_none_and_the_rest_survive():
    reading = read(FakeSource(swap_error=OSError("gone")))
    assert reading["swap_total"] is None
    assert reading["swap_used"] is None
    assert (reading["memory_total"], reading["memory_used"]) == (1000, 400)


def test_a_system_without_swap_says_zero_not_none():
    class NoSwap(FakeSource):
        def swap(self):
            return (0, 0)

    reading = read(NoSwap())
    assert (reading["swap_total"], reading["swap_used"]) == (0, 0)


@pytest.mark.parametrize("freq", [None, 0.0, -1.0])
def test_a_clock_rate_that_is_not_known_is_none(freq):
    assert read(FakeSource(freq=freq))["cpu_freq_mhz"] is None


def test_uptime_comes_from_the_callable():
    assert read(FakeSource(), uptime=lambda: 12.34)["uptime_seconds"] == 12.3


def test_disk_is_measured_where_the_data_dir_is():
    source = FakeSource()
    read(source, data_dir=Path("/srv/confluxius"))
    assert source.disk_paths == [Path("/srv/confluxius")]


def test_an_unexpected_error_makes_only_that_value_none():
    class Broken(FakeSource):
        def temperature(self):
            raise RuntimeError("odd sensor")

        def cpu_percent(self):
            raise KeyError("cpu")

        def cpu_freq(self):
            raise RuntimeError("no cpufreq")

    reading = read(Broken(), uptime=lambda: 1 / 0)
    assert reading["temperature_c"] is None
    assert reading["cpu_percent"] is None
    assert reading["cpu_freq_mhz"] is None
    assert reading["uptime_seconds"] is None
    assert (reading["memory_total"], reading["memory_used"]) == (1000, 400)
    assert (reading["disk_total"], reading["disk_used"]) == (8000, 3000)


@pytest.mark.parametrize("degrees", [0.0, -5.0, 200.0])
def test_an_implausible_temperature_is_none(degrees):
    assert read(FakeSource(temperature=degrees))["temperature_c"] is None


def test_cpu_load_is_the_share_since_the_call_before():
    samples = iter([(0.0, 0.0), (25.0, 100.0), (25.0, 100.0), (75.0, 200.0)])
    load = CpuLoad(lambda: next(samples))  # the first sample is taken at once
    assert load.percent() == 25.0
    assert load.percent() is None  # no time passed: nothing to say, not 0
    assert load.percent() == 50.0


def test_cpu_load_does_not_depend_on_the_thread():
    samples = iter([(0.0, 0.0), (25.0, 100.0)])
    load = CpuLoad(lambda: next(samples))

    async def other_thread():
        return await asyncio.to_thread(load.percent)

    assert asyncio.run(other_thread()) == 25.0


def test_the_database_size_and_its_limit_come_from_the_callable():
    async def size():
        return (300, 1000)

    reading = read(FakeSource(), database=size)
    assert (reading["database_used"], reading["database_limit"]) == (300, 1000)


def test_no_limit_is_zero_and_stays_zero():
    async def size():
        return (300, 0)

    assert read(FakeSource(), database=size)["database_limit"] == 0


def test_without_a_database_the_size_is_none():
    async def off():
        return None

    for database in (None, off):
        reading = read(FakeSource(), database=database)
        assert reading["database_used"] is None
        assert reading["database_limit"] is None


def test_a_failing_database_size_is_none_and_the_rest_survive():
    async def broken():
        raise RuntimeError("closed")

    reading = read(FakeSource(), database=broken)
    assert reading["database_used"] is None
    assert reading["database_limit"] is None
    assert (reading["memory_total"], reading["memory_used"]) == (1000, 400)


def test_the_sun_times_come_from_the_callable():
    reading = read(FakeSource(), sun=lambda: ("2026-12-06T08:00+01:00", "2026-12-06T16:20+01:00"))
    assert (reading["sunrise"], reading["sunset"]) == (
        "2026-12-06T08:00+01:00",
        "2026-12-06T16:20+01:00",
    )


def test_without_a_place_or_in_polar_night_there_are_no_sun_times():
    assert read(FakeSource())["sunrise"] is None
    reading = read(FakeSource(), sun=lambda: (None, None))
    assert (reading["sunrise"], reading["sunset"]) == (None, None)


def test_failing_sun_times_are_none_and_the_rest_survive():
    def broken():
        raise RuntimeError("no calendar")

    reading = read(FakeSource(), sun=broken)
    assert (reading["sunrise"], reading["sunset"]) == (None, None)
    assert reading["cpu_percent"] == 12.5
