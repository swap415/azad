"""Instrumentation contracts without dependence on host PMU permissions."""

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from azad import metrics


class CounterTests(unittest.TestCase):
    def test_capabilities_json_and_fallback(self):
        json.dumps(metrics.capabilities(), allow_nan=False)
        with patch.object(metrics, "_perf_supported", return_value=False):
            with metrics.Monitor(os.getpid(), fp=True, dram=True) as monitor:
                for _ in range(2):
                    monitor.start()
                    row = monitor.stop()
                    self.assertIsNone(row["cycles"])
                    self.assertIsNone(row["flops"])
                    self.assertIsNone(row["energy_uj"])
                    self.assertIsNone(row["dram_bytes"])
                    self.assertTrue(all(x is None for x in metrics.derived(row, 5).values()))

    def test_lifecycle_and_disabled(self):
        with self.assertRaises(ValueError):
            metrics.Monitor(-1)
        with patch.object(metrics, "_open_counter") as open_counter:
            with metrics.Monitor(0, enabled=False, fp=True, dram=True, energy=True) as monitor:
                with self.assertRaises(RuntimeError):
                    monitor.stop()
                monitor.start()
                with self.assertRaises(RuntimeError):
                    monitor.start()
                self.assertIsNone(monitor.stop()["cycles"])
            monitor.close()
            with self.assertRaises(RuntimeError):
                monitor.start()
            open_counter.assert_not_called()

    def test_counter_delta_and_rejection(self):
        before = (100, 44, 44)
        self.assertEqual(metrics._count(before, (218, 52, 52)), 118)
        self.assertEqual(metrics._count(before, (100, 52, 52)), 0)
        for after in [None, (218, 52, 45), (0, 46, 46), (218, 44, 44)]:
            self.assertIsNone(metrics._count(before, after))

    def test_permission_denial(self):
        with (patch.object(metrics, "_perf_supported", return_value=True),
              patch.object(metrics, "_open_counter", side_effect=PermissionError())):
            self.assertFalse(metrics.capabilities()["perf"])
            with metrics.Monitor(os.getpid()) as monitor:
                monitor.start()
                self.assertIsNone(monitor.stop()["cycles"])

    def test_rapl_packages_only(self):
        with TemporaryDirectory() as path, patch.object(metrics, "_POWERCAP", Path(path)):
            for idx, label in [("0", "package-0"), ("1", "package-1"), ("0:0", "core")]:
                zone = Path(path) / f"intel-rapl:{idx}"
                zone.mkdir()
                (zone / "name").write_text(label)
                (zone / "max_energy_range_uj").write_text("1000")
                (zone / "energy_uj").write_text("900")
            packages = metrics._packages()
            self.assertEqual(metrics._energy_snapshot(packages), [900, 900])
            self.assertEqual(metrics._energy_delta(packages, [900, 900], [100, 950]), 250)
            self.assertIsNone(metrics._energy_delta(packages, [900, 900], [900, 900]))
            self.assertIsNone(metrics._energy_delta(packages, [900, 900], [1001, 950]))

    def test_rapl_short_window_rejected(self):
        with (patch.object(metrics, "_packages", return_value=[("meter", 10000)]),
              patch.object(metrics, "_energy_snapshot", side_effect=[[10], [20], [30], [80]]),
              patch.object(metrics, "_perf_supported", return_value=False),
              patch.object(metrics.time, "perf_counter_ns", side_effect=[0, 1, 2, 20_000_002]),
              metrics.Monitor(1, energy=True) as monitor):
            monitor.start()
            self.assertIsNone(monitor.stop()["energy_uj"])
            monitor.start()
            self.assertEqual(monitor.stop()["energy_uj"], 50)

    def test_ice_lake_ops_and_event_names(self):
        # Fake counter FDs distinct from stdio. Each event adds 2 counts.
        n = len(metrics._HARDWARE) + len(metrics._ICX_FP)
        readings = [(0, 0, 0)] * n + [(2, 8, 8)] * n
        with (patch.object(metrics, "_perf_supported", return_value=True),
              patch.object(metrics, "_icx", return_value=True),
              patch.object(metrics, "_open_counter", side_effect=range(100, 100 + n)) as opened,
              patch.object(metrics, "_read_counter", side_effect=readings),
              patch.object(metrics.os, "close") as closed):
            with metrics.Monitor(88, fp=True) as monitor:
                monitor.start()
                row = monitor.stop()
                self.assertEqual(row["flops"], 2 * (1 + 2 + 4 + 8 + 16))
                self.assertEqual(row["cycles"], 2)
            opened.assert_any_call(4, 0x18C7, 88)
            self.assertEqual(closed.call_count, n)

    def test_imc_alias_and_unknown_units(self):
        with TemporaryDirectory() as path, patch.object(metrics, "_PMU", Path(path)):
            unit = Path(path) / "uncore_imc_0"
            (unit / "events").mkdir(parents=True)
            (unit / "format").mkdir()
            (unit / "type").write_text("17")
            (unit / "cpumask").write_text("0,32")
            (unit / "format/event").write_text("config:0-7")
            (unit / "format/umask").write_text("config:8-15")
            for direction, mask in [("read", 3), ("write", 12)]:
                event = unit / "events" / f"cas_count_{direction}"
                event.write_text(f"event=0x04,umask={mask}")
                event.with_suffix(".unit").write_text("MiB")
                event.with_suffix(".scale").write_text("6.103515625e-5")
            self.assertEqual(list(metrics._imc_events()),
                             [(17, 0x304, 0), (17, 0x304, 32), (17, 0xC04, 0), (17, 0xC04, 32)])
            event.with_suffix(".unit").write_text("unsupported")
            with self.assertRaises(ValueError):
                list(metrics._imc_events())

    def test_derived_units_and_missing_data(self):
        row = dict(cycles=100, instructions=200, branches=20, branch_misses=3,
                   flops=2_000_000_000, dram_bytes=500_000_000, energy_uj=60_000_000,
                   metric_window_ns=2_000_000_000)
        result = metrics.derived(row, 1_000_000_000)
        self.assertEqual(result, dict(ipc=2, cpi=0.5, branch_miss_rate=0.15, gflops=2,
                                      dram_gbps=0.25, arithmetic_intensity=4, power_w=30))
        self.assertIsNone(metrics.derived({"cycles": 0, "instructions": 3}, 10)["ipc"])
        self.assertIsNone(metrics.derived({"flops": 1, "cache_misses": 7}, 10)["arithmetic_intensity"])
        self.assertEqual(metrics.derived({"flops": 0}, 10)["gflops"], 0)


if __name__ == "__main__":
    unittest.main()
