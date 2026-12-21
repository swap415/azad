"""Optional Linux counters. No subprocesses, elevated privileges or guest probes.

Create the monitor before releasing the paused single-threaded launcher. Snapshot
differences avoid resetting inherited counters between warm requests. See
docs/metrics.md for supported CPU models, counter scopes and interpretation.
"""

from __future__ import annotations

import ctypes
import math
import os
from pathlib import Path
import platform
import struct
import sys
import time

_PMU = Path("/sys/bus/event_source/devices")
_POWERCAP = Path("/sys/class/powercap")
_PERF_NR = {"x86_64": 298, "aarch64": 241}.get(platform.machine())
_HARDWARE = {"cycles": 0, "instructions": 1, "cache_misses": 3,
             "branches": 4, "branch_misses": 5}
# Intel ICX FP_ARITH_INST_RETIRED, event C7. Intel counts FMAs twice
# already. These disjoint umasks are weighted by operations per event.
_ICX_FP = {1: 0x03, 2: 0x04, 4: 0x18, 8: 0x60, 16: 0x80}
_PERF_SAMPLE = struct.Struct("=QQQ")  # value, time_enabled, time_running
_ATTR = struct.Struct("=IIQQQQQ16x")  # PERF_ATTR_SIZE_VER0 (64 bytes)
_MIN_METER_NS = 10_000_000


def _text(path: Path) -> str:
    try:
        return path.read_text().strip()
    except OSError:
        return ""


def _icx() -> bool:
    info = _text(Path("/proc/cpuinfo")).split("\n\n", 1)[0]
    fields = dict(line.split(":", 1) for line in info.splitlines() if ":" in line)
    cpu = {k.strip(): v.strip() for k, v in fields.items()}
    return (cpu.get("vendor_id") == "GenuineIntel" and cpu.get("cpu family") == "6"
            and cpu.get("model") in {"106", "108"}
            and "hypervisor" not in cpu.get("flags", "").split())


def _perf_supported() -> bool:
    return (sys.platform == "linux" and sys.byteorder == "little"
            and _PERF_NR is not None and (_PMU / "cpu").exists())


def _open_counter(kind: int, config: int, pid: int, cpu: int = -1) -> int:
    """perf_event_open counting mode. Use independent reads for inherited FDs."""
    # Per-task: inherit across fork/clone, exclude kernel and hypervisor.
    # Memory controller counters have no privilege-level filtering.
    flags = (1 << 1 | 1 << 5 | 1 << 6) if pid > 0 else 0
    attr = _ATTR.pack(kind, _ATTR.size, config, 0, 0, 3, flags)
    syscall = ctypes.CDLL(None, use_errno=True).syscall
    syscall.restype = ctypes.c_long
    fd = syscall(_PERF_NR, ctypes.c_char_p(attr), pid, cpu, -1, 1 << 3)  # CLOEXEC
    if fd < 0:
        code = ctypes.get_errno()
        raise OSError(code, os.strerror(code))
    return fd


def _read_counter(fd: int) -> tuple[int, int, int] | None:
    try:
        return _PERF_SAMPLE.unpack(os.read(fd, _PERF_SAMPLE.size))
    except (OSError, struct.error):
        return None


def _count(before, after) -> int | None:
    if before is None or after is None:
        return None
    value, enabled, running = (end - start for start, end in zip(before, after))
    # Do not extrapolate across PMU scheduling gaps on short requests.
    return value if value >= 0 and running == enabled and enabled > 0 else None


def _packages() -> list[tuple[Path, int]]:
    """Read package domains only. Never sum overlapping subdomains."""
    try:
        zones = []
        for path in sorted(_POWERCAP.glob("intel-rapl:*")):
            if path.name.count(":") != 1:
                continue
            if not (path / "name").read_text().strip().startswith("package-"):
                continue
            maximum = int((path / "max_energy_range_uj").read_text())
            if maximum <= 0:
                return []
            zones.append((path / "energy_uj", maximum))
        return zones
    except (OSError, ValueError):
        return []


def _energy_snapshot(zones) -> list[int] | None:
    try:
        return [int(path.read_text()) for path, _ in zones] or None
    except (OSError, ValueError):
        return None


def _energy_delta(zones, before, after) -> int | None:
    if not before or not after:
        return None
    total = 0
    for (_, limit), a, b in zip(zones, before, after, strict=True):
        if not (0 <= a <= limit and 0 <= b <= limit):
            return None
        total += (b - a) % limit  # at most one wrap per window
    return total or None


def _cpus(mask: str):
    for part in mask.split(","):
        first, _, last = part.partition("-")
        yield from range(int(first), int(last or first) + 1)


def _imc_events():
    """Use the Linux driver's documented aliases, encodings and units only."""
    for unit in sorted(_PMU.glob("uncore_imc_[0-9]*")):
        kind = int(_text(unit / "type"))
        cpus = list(_cpus(_text(unit / "cpumask")))
        if not cpus:
            raise ValueError("missing controller CPU")
        for direction in ("read", "write"):
            alias = unit / "events" / f"cas_count_{direction}"
            parts = dict(part.split("=") for part in _text(alias).split(","))
            if (set(parts) != {"event", "umask"}
                    or _text(unit / "format/event") != "config:0-7"
                    or _text(unit / "format/umask") != "config:8-15"
                    or _text(alias.with_suffix(".unit")) != "MiB"):
                raise ValueError("unsupported memory controller event")
            scale = float(_text(alias.with_suffix(".scale"))) * (1 << 20)
            if scale != 64:
                raise ValueError("unrecognized transaction size")
            config = int(parts["event"], 0) | (int(parts["umask"], 0) << 8)
            for cpu in cpus:
                yield kind, config, cpu


def capabilities() -> dict:
    """Probe our own process only. Exposed devices may still deny worker access."""
    available = False
    reason = "no supported CPU PMU"
    if _perf_supported():
        try:
            fd = _open_counter(0, _HARDWARE["cycles"], os.getpid())
        except OSError as exc:
            reason = exc.strerror
        else:
            os.close(fd)
            available, reason = True, None
    return {
        "perf": available,
        "perf_reason": reason,
        "perf_event_paranoid": _text(Path("/proc/sys/kernel/perf_event_paranoid")) or None,
        "perf_scope": "user-space initial task and descendants spawned after attachment",
        "fp_profile": "intel-icx" if available and _icx() else None,
        "imc_exposed": any(_PMU.glob("uncore_imc_[0-9]*")),
        "rapl_readable": _energy_snapshot(_packages()) is not None,
        "energy_scope": "sum of visible CPU package domains, whole packages",
        "dram_scope": "all visible memory controllers, whole system",
    }


class Monitor:
    """Count task events before exec and across repeated request boundaries."""

    def __init__(self, pid: int, *, enabled: bool = True, energy: bool = False,
                 fp: bool = False, dram: bool = False):
        if enabled and pid <= 0:
            raise ValueError("expected a positive workload pid")
        self._fds: dict[str, int] = {}
        self._zones = _packages() if enabled and energy else []
        self._active = self._closed = False
        self._imc: list[str] = []
        if not (enabled and _perf_supported()):
            return
        for key, config in _HARDWARE.items():
            try:
                self._fds[key] = _open_counter(0, config, pid)
            except OSError:
                pass
        if fp and _icx():
            try:
                for weight, umask in _ICX_FP.items():
                    self._fds[f"fp{weight}"] = _open_counter(4, umask << 8 | 0xC7, pid)
            except OSError:
                self._discard([f"fp{n}" for n in _ICX_FP])
        if dram:
            try:
                for k, (kind, config, cpu) in enumerate(_imc_events()):
                    key = f"imc{k}"
                    self._fds[key] = _open_counter(kind, config, -1, cpu)
                    self._imc.append(key)
            except (OSError, ValueError):
                self._discard(self._imc)
                self._imc.clear()

    def _discard(self, keys):
        for key in keys:
            if key in self._fds:
                os.close(self._fds.pop(key))

    def start(self) -> None:
        if self._active or self._closed:
            raise RuntimeError("invalid monitor start")
        self._before = {k: _read_counter(fd) for k, fd in self._fds.items()}
        self._energy_start = _energy_snapshot(self._zones)
        self._start_ns = time.perf_counter_ns()
        self._active = True

    def stop(self) -> dict:
        if not self._active or self._closed:
            raise RuntimeError("monitor has not started")
        elapsed = time.perf_counter_ns() - self._start_ns
        self._active = False
        energy_end = _energy_snapshot(self._zones)
        counts = {k: _count(self._before[k], _read_counter(fd)) for k, fd in self._fds.items()}
        out = {key: counts.get(key) for key in _HARDWARE}
        out.update(flops=None, energy_uj=None, dram_bytes=None, metric_window_ns=elapsed)
        if all(counts.get(f"fp{n}") is not None for n in _ICX_FP):
            out["flops"] = sum(n * counts[f"fp{n}"] for n in _ICX_FP)
        if elapsed >= _MIN_METER_NS:
            out["energy_uj"] = _energy_delta(self._zones, self._energy_start, energy_end)
            if self._imc and all(counts[k] is not None for k in self._imc):
                out["dram_bytes"] = 64 * sum(counts[k] for k in self._imc)
        return out

    def close(self) -> None:
        self._closed = True
        self._discard(list(self._fds))

    def __enter__(self) -> Monitor:
        return self

    def __exit__(self, *_):
        self.close()


def _ratio(a, b):
    if a is None or b is None or not (a >= 0 and b > 0):
        return None
    value = a / b
    return value if math.isfinite(value) else None


def derived(metrics: dict, wall_ns: int) -> dict:
    """Derive rates only from the corresponding direct observations."""
    cycles, instructions = metrics.get("cycles"), metrics.get("instructions")
    flops, dram = metrics.get("flops"), metrics.get("dram_bytes")
    window_ns = metrics.get("metric_window_ns", wall_ns)
    energy = metrics.get("energy_uj")
    return {
        "ipc": _ratio(instructions, cycles),
        "cpi": _ratio(cycles, instructions),
        "branch_miss_rate": _ratio(metrics.get("branch_misses"), metrics.get("branches")),
        "gflops": _ratio(flops, wall_ns),
        "dram_gbps": _ratio(dram, window_ns),
        "arithmetic_intensity": _ratio(flops, dram),
        "power_w": _ratio(energy * 1000 if energy is not None else None, window_ns),
    }
