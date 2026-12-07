"""The readings of the overview page: processor load and clock rate, memory, swap, the disk of
the database, temperature and uptime.

Each value is read on its own; one that cannot be read is None, never a zero, and never keeps
the others from being shown. Nothing is stored, and the path of the disk is not part of the
answer. A system without swap says so with a total of 0, a database without size limit with a
limit of 0."""

from __future__ import annotations

import asyncio
import logging
import threading
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Protocol, TypeVar

__all__ = ["CpuLoad", "MetricsSource", "PsutilSource", "SystemMetrics"]

log = logging.getLogger(__name__)

T = TypeVar("T")

# the names under which the sensors of a processor are known, most likely first
SENSOR_NAMES = ("cpu_thermal", "cpu-thermal", "coretemp")
THERMAL_ZONE = Path("/sys/class/thermal/thermal_zone0/temp")
# what a processor can be: a virtual zone that says 0 or -273 has no sensor behind it
PLAUSIBLE_CELSIUS = (0.0, 150.0)


class MetricsSource(Protocol):
    def cpu_percent(self) -> float | None: ...

    def cpu_freq(self) -> float | None:
        """The current clock rate in MHz."""
        ...

    def memory(self) -> tuple[int, int]:
        """Total and used bytes."""
        ...

    def swap(self) -> tuple[int, int]:
        """Total and used bytes; (0, 0) without swap."""
        ...

    def disk(self, path: Path) -> tuple[int, int]:
        """Total and used bytes of the disk the path is on."""
        ...

    def temperature(self) -> float | None: ...


class CpuLoad:
    """The load of the processor between two calls of `percent`, from a counter of busy and
    total time. The previous sample is kept here, not in the library, so it does not matter
    which thread asks."""

    def __init__(self, sample: Callable[[], tuple[float, float]]) -> None:
        self._sample = sample
        self._lock = threading.Lock()
        # a first sample at once, so that the first answer means something
        self._last = _read(sample)

    def percent(self) -> float | None:
        with self._lock:
            now = self._sample()
            last, self._last = self._last, now
        if last is None:
            return None
        total = now[1] - last[1]
        if total <= 0:
            return None  # no time has passed: there is nothing to say
        return round(min(100.0, max(0.0, 100.0 * (now[0] - last[0]) / total)), 1)


class PsutilSource:
    def __init__(self) -> None:
        import psutil

        self._psutil = psutil
        self._load = CpuLoad(self._cpu_sample)

    def _cpu_sample(self) -> tuple[float, float]:
        times = self._psutil.cpu_times()._asdict()
        # guest time is part of user time already
        total = sum(v for k, v in times.items() if k not in ("guest", "guest_nice"))
        idle = times["idle"] + times.get("iowait", 0.0)
        return total - idle, total

    def cpu_percent(self) -> float | None:
        return self._load.percent()

    def cpu_freq(self) -> float | None:
        freq = self._psutil.cpu_freq()
        return None if freq is None else float(freq.current)

    def memory(self) -> tuple[int, int]:
        memory = self._psutil.virtual_memory()
        return int(memory.total), int(memory.total - memory.available)

    def swap(self) -> tuple[int, int]:
        swap = self._psutil.swap_memory()
        return int(swap.total), int(swap.used)

    def disk(self, path: Path) -> tuple[int, int]:
        usage = self._psutil.disk_usage(str(path))
        return int(usage.total), int(usage.used)

    def temperature(self) -> float | None:
        sensors = getattr(self._psutil, "sensors_temperatures", None)
        if sensors is not None:
            found = sensors()
            for name in (*SENSOR_NAMES, *found):
                entries = found.get(name)
                if entries and entries[0].current is not None:
                    return float(entries[0].current)
        return float(THERMAL_ZONE.read_text().strip()) / 1000.0


class _NoSource:
    """For an installation without `psutil` (it is a dependency, so only a broken one)."""

    def cpu_percent(self) -> float | None:
        raise NotImplementedError

    def cpu_freq(self) -> float | None:
        raise NotImplementedError

    def memory(self) -> tuple[int, int]:
        raise NotImplementedError

    def swap(self) -> tuple[int, int]:
        raise NotImplementedError

    def disk(self, path: Path) -> tuple[int, int]:
        raise NotImplementedError

    def temperature(self) -> float | None:
        raise NotImplementedError


def default_source() -> MetricsSource:
    try:
        return PsutilSource()
    except ImportError:
        log.warning("psutil is not installed: no system readings")
        return _NoSource()


def _read(reading: Callable[[], T]) -> T | None:
    """One value: whatever goes wrong with it makes it None and touches no other."""
    try:
        return reading()
    except Exception:
        log.debug("a system reading failed", exc_info=True)
        return None


def _plausible(degrees: float | None) -> float | None:
    low, high = PLAUSIBLE_CELSIUS
    return degrees if degrees is not None and low < degrees <= high else None


def _positive(value: float | None) -> float | None:
    """A clock rate of 0 is what a system says that does not know it."""
    return value if value is not None and value > 0 else None


class SystemMetrics:
    def __init__(
        self,
        data_dir: Callable[[], Path],
        uptime: Callable[[], float],
        *,
        source: MetricsSource | None = None,
        database: Callable[[], Awaitable[tuple[int, int] | None]] | None = None,
        sun: Callable[[], tuple[str | None, str | None]] | None = None,
    ) -> None:
        """`database` answers with the bytes in use and the limit in bytes (0: none), or None
        where there is no database to measure. `sun` answers with the sunrise and sunset of
        today as text, or None for each that there is not (no place, or polar day or night)."""
        self._data_dir = data_dir
        self._uptime = uptime
        self._database = database
        self._sun = sun
        # at once, not at the first reading: the load is measured since this call
        self._source = source if source is not None else default_source()

    def _measure(self) -> dict[str, float | int | str | None]:
        source = self._source
        memory = _read(source.memory)
        swap = _read(source.swap)
        disk = _read(lambda: source.disk(self._data_dir()))
        uptime = _read(self._uptime)
        return {
            "cpu_percent": _read(source.cpu_percent),
            "cpu_freq_mhz": _positive(_read(source.cpu_freq)),
            "memory_total": memory[0] if memory else None,
            "memory_used": memory[1] if memory else None,
            "swap_total": swap[0] if swap else None,
            "swap_used": swap[1] if swap else None,
            "disk_total": disk[0] if disk else None,
            "disk_used": disk[1] if disk else None,
            "temperature_c": _plausible(_read(source.temperature)),
            "uptime_seconds": None if uptime is None else round(uptime, 1),
        }

    async def _database_size(self) -> tuple[int, int] | None:
        if self._database is None:
            return None
        try:
            return await self._database()
        except Exception:
            log.debug("the size of the database could not be read", exc_info=True)
            return None

    def _sun_times(self) -> tuple[str | None, str | None]:
        if self._sun is None:
            return None, None
        try:
            return self._sun()
        except Exception:
            log.debug("the sun times could not be read", exc_info=True)
            return None, None

    async def read(self) -> dict[str, float | int | str | None]:
        reading = await asyncio.to_thread(self._measure)
        size = await self._database_size()
        reading["database_used"] = size[0] if size else None
        reading["database_limit"] = size[1] if size else None
        reading["sunrise"], reading["sunset"] = self._sun_times()
        return reading
