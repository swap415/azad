# What did `-O3` buy us?

We built each C++ solution twice on a shared virtual CPU. Only the optimization flag changed.

| Problem | Cold speedup | Warm speedup | Warm 95% interval |
|---|---:|---:|---:|
| [Two Sum](two-sum/report.html) | 1.64× | 4.00× | 3.14–4.90× |
| [Sort](sort/report.html) | 1.63× | 3.01× | 2.66–3.49× |

- **Speedup** = mean time at `-O0` ÷ mean time at `-O3`. Each size contributes equally to the mean of case medians.
- **960 responses per problem** = 24 cases × 4 configurations × 2 modes × 5 repeats. All programs came from the demo.
- **Intervals** resample paired cases within sizes. They omit variation across runs and machines.
- **Measurements** cover latency and main-process peak RSS. Hardware counters, DRAM traffic and package energy were unavailable.
- **[Alternative policies](scenarios/report.html)** reuse the Two Sum data. Requiring cycle counts excludes every entry.

## Replay

Use the Python version recorded in each `results.json`.

```bash
python3 -m azad replay pilot/two-sum
python3 -m azad replay pilot/sort
python3 -m azad compare pilot/two-sum cpp-hash-o0 cpp-hash
python3 -m azad replay pilot/two-sum --policies examples/policies.json --out runs/alternative
```

## Collect fresh measurements

```bash
python3 -m azad demo two-sum --ablate --sizes 16,256,4096,32768 --samples 6 --repeats 5 --warmups 3 --seed 1717 --out runs/new-pairs
python3 -m azad demo sort --ablate --sizes 16,256,4096,32768 --samples 6 --repeats 5 --warmups 3 --seed 1717 --out runs/new-sort
```
