# Linux measurements

The trusted supervisor reads counters. Solutions need no profiler, special
compiler or counter access. JSON `null` means unavailable. Zero is a valid count.

## Worker setup

- Pin the workload to a dedicated physical core. Leave its SMT sibling idle
  and run the supervisor and other jobs elsewhere.
- Record CPU model, kernel, affinity, frequency policy and enabled probes.
- For energy and DRAM studies, keep all packages quiet. Measure idle and
  reference workloads before and after each session. Discard results
  indistinguishable from background noise.

`capabilities()` probes cycles on the supervisor itself. Worker policy may
still deny access to other processes, events or visible uncore devices.
Azad never elevates privileges or changes kernel settings.

## Sampling

Attach to the local workload PID before releasing the single-threaded
launcher. Verify process ancestry first. Monitoring a VM or a client that
delegates execution to a container daemon measures the wrong process.

Reuse the monitor for warm requests. The example enables three optional probes.

```python
from time import perf_counter_ns
from azad.metrics import Monitor, derived

with Monitor(pid, fp=True, energy=True, dram=True) as monitor:
    monitor.start()
    start = perf_counter_ns()
    # Release the paused child or send the warm request.
    # Read the complete newline-terminated response used for validation.
    elapsed_ns = perf_counter_ns() - start
    counters = monitor.stop()
    rates = derived(counters, elapsed_ns)
```

## Counter scope

| Field | Measurement |
|---|---|
| `cycles`, `instructions` | User-space CPU cycles and retired instructions |
| `cache_misses`, `branches`, `branch_misses` | Generic Linux events. Cache level and branch definitions vary by CPU |
| `flops` | Estimated scalar and packed FP32/FP64 operations |
| `energy_uj` | Microjoules across visible CPU packages |
| `dram_bytes` | Bytes transferred across all supported memory controllers |
| `metric_window_ns` | Supervisor measurement interval in nanoseconds |

**Task counters.** Linux `perf_event_open` covers the task and subsequent
threads and descendants, excluding kernel and hypervisor execution.
Azad rejects missing reads, zero enabled time and any mismatch between
running and enabled time. If events multiplex, rerun with fewer probes.
Never fill gaps from other runs.

**Floating point.** Only bare-metal Intel Ice Lake Xeon family 6 models 106
and 108 qualify. Azad weights five disjoint `FP_ARITH_INST_RETIRED` groups
by lane count. Hardware already counts FMA twice. Masked lanes and other
instruction sets limit accuracy. Validate against known kernels. Integer
workloads may execute few or no FLOPs.

**Energy and DRAM.** Azad suppresses both below 10 ms. Longer windows
still require calibration. Use larger matched workloads instead of
extrapolating short runs.

- Sum changes in top-level RAPL package zones, excluding overlapping
  subdomains. Allow at most one wrap per window. Missing readings, unknown
  ranges or unchanged totals yield `null`. Package energy includes baseline
  power and unrelated activity, preventing precise process attribution.
- DRAM requires Linux uncore read and write aliases with a supported event
  layout and explicit 64-byte transactions. Controllers include system-wide
  traffic. Cache misses cannot substitute for transferred bytes.

## Peak memory

Local demos record the main process's high-water RSS, which can include
earlier warm requests. Native Docker (`runc`) reads the cgroup peak,
including staging. gVisor omits peak memory and direct task counters.

## Derived metrics

Check that the workload and meter windows have similar durations.
Missing inputs or zero denominators yield `null`.

| Metric | Formula |
|---|---|
| IPC | Retired instructions ÷ cycles |
| CPI | Cycles ÷ retired instructions |
| Branch miss fraction | Branch misses ÷ branches |
| GFLOP/s | Estimated FLOPs ÷ elapsed workload ns |
| DRAM GB/s | DRAM bytes ÷ meter ns |
| Arithmetic intensity | Estimated FLOPs ÷ DRAM bytes |
| Average package watts | Microjoules × 1,000 ÷ meter ns |

Arithmetic intensity combines task arithmetic with system traffic and requires
isolation. Neither GFLOP/s nor branch miss rate measures correct answers per second.

[Linux perf_event_open](https://man7.org/linux/man-pages/man2/perf_event_open.2.html) ·
[Intel Ice Lake Xeon events](https://github.com/intel/perfmon/blob/main/ICX/events/icelakex_core.json) ·
[Intel metric definitions](https://github.com/intel/perfmon/blob/main/ICX/metrics/icelakex_metrics.json) ·
[Linux power capping](https://docs.kernel.org/power/powercap/powercap.html)
