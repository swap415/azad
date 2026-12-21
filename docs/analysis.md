# How scoring works

- Use Elo to estimate how often a program wins.
- Use paired speedup to measure how much faster it runs.
- A program can win most cases and still lose on mean time if it loses a few by a wide margin.

## Decide a match

Compare passing programs on one problem version, workload, machine and track. Match case IDs, modes and repeats. Number repeats from zero for each case and mode.

1. For each program and case, take the median across repeats. Form a band of `median ± one median absolute deviation`. A single repeat gives zero width.
2. If the time bands are disjoint, the faster program wins.
3. If they overlap and both programs have memory readings, apply the same rule to peak memory. Lower wins.
4. Award half a point each for an unresolved tie. For objectives other than time, use only the chosen metric.

## Fit the ratings

- Combine mode outcomes for each pair and case. Let `w` be the normalized case weights, `p` the weighted mean points against one opponent and `N = 1 / sum(w²)`.
- Fit Bradley–Terry to `(N p + 0.5) / (N + 1)`. One neutral draw per pair keeps undefeated and winless ratings finite.
- Center the table at 1500. A 400-point gap implies 10 to 1 modeled odds. A lone entry gets 1500.
- `score` averages points across opponents. A lone entry has no score.

## Estimate uncertainty

- Resample cases within each input size 200 times. Keep programs and modes paired. Report the 2.5th and 97.5th percentiles. The API defaults to seed zero.
- Intervals hold repeats and opponents fixed. They omit variation across machines and model generations.
- One case per size gives a zero-width interval regardless of measurement noise.

## Set a policy

- Average case medians within each size. Weight sizes equally by default. `peak_bytes` reports this mean. `max_peak_bytes` reports the largest case median.
- Score cold and warm separately or set positive weights for modes and sizes. Weight maps exclude unlisted groups.
- Minimize `wall_ns` by default. Objectives and inclusive upper limits also accept `peak_bytes`, `energy_uj`, `power_w`, `cycles`, `instructions`, `branches`, `branch_misses`, `cache_misses`, `flops` and `dram_bytes`. Check [counter scope](metrics.md).
- Apply each limit to every selected case and mode at its median. Exclude programs missing any required reading. Runtime limits apply independently.
- Time–memory and time–energy frontiers require complete data. A program dominates another if it matches or improves both means and beats at least one. This comparison ignores uncertainty.

## Explain a speedup

- `compare` divides baseline time by candidate time using means of case medians. Above 1× favors the candidate. Resource deltas are candidate minus baseline.
- To isolate one optimization, hold other code and execution conditions fixed.
- `cpu_accounting` sums instructions I, cycles C and elapsed nanoseconds T over the same raw requests. For positive totals, baseline A and candidate B satisfy

```text
T_A / T_B = (I_A / I_B) × ((I_B / C_B) / (I_A / C_A)) × ((C_B / T_B) / (C_A / T_A))
```

- The factors measure instruction savings, relative IPC and relative cycles per elapsed nanosecond. The last mixes frequency, scheduling, waits, kernel work and controller overhead.
- For W correct answers and energy E over time T, throughput is W/T, average power is E/T and throughput per watt is W/E. A faster program can use more joules.
- For F floating-point operations and D bytes crossing a given boundary, `F/T = (F/D) × (D/T)`. Redundant arithmetic can raise both GFLOP/s and arithmetic intensity without helping the user.

## Example · A memory cap excludes the faster variant

```python
from azad.analysis import analyze, compare

rows = [
    dict(solution=name, mode=mode, case_id=f"{bucket}-{i}", bucket=bucket,
         repeat=r, wall_ns=ns * int(bucket) + i + r, peak_bytes=peak)
    for name, ns, peak in [("original", 40, 8000), ("variant", 20, 12000)]
    for mode in ("cold", "warm")
    for bucket in ("10", "100")
    for i in range(4)
    for r in range(3)
]
policies = [
    {"name": "small footprint", "mode": "warm", "limits": {"peak_bytes": 10000}},
    {"name": "mixed", "mode_weights": {"cold": 1, "warm": 3},
     "bucket_weights": {"10": 2, "100": 1}, "objective": "wall_ns"},
]
report = analyze(rows, policies=policies, seed=7)
assert report["modes"]["warm"]["leaderboard"][0]["solution"] == "variant"
assert "variant" in report["policies"]["small footprint"]["excluded"]
paired = compare(rows, "original", "variant")["modes"]["warm"]
print(paired["speedup"], paired["speedup_ci95"])
assert paired["resource_deltas"]["peak_bytes"]["delta"] == 4000
```
