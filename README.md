# Azad

Azad benchmarks solutions to programming problems on Linux.

- Run each program on the [same inputs](docs/workloads.md).
- Check the answer from every timed request. One failure disqualifies the solution.
- Rank cold and warm runs separately. Use Elo to compare opponents and speedup to measure the size of a change.

## Measure one change

Build the same Two Sum program with `-O0` and `-O3`. Run with Python 3.11+, `/bin/sh`, `/usr/bin/python3` and `/usr/bin/g++` (C++17).

```sh
python3 -m azad doctor
python3 -m azad demo two-sum --ablate --out runs/first
python3 -m azad compare runs/first cpp-hash-o0 cpp-hash
```

- Open `runs/first/report.html` offline. Use a fresh directory for each run.
- Use the C++ pair to isolate the flag. Use the Python pair to compare algorithms.
- In the [pilot](pilot/README.md), `-O3` sped up Two Sum **1.64× cold** and **4.00× warm** on one shared CPU.

## Interpret the numbers

- **Cold** includes process startup. **Warm** reuses a process. Both include I/O and exclude compilation.
- **Elo** depends on the opponents, workload, machine and policy. Compare scores within one table. [Math](docs/analysis.md) · [Held-out tests](docs/prediction.md)
- **Counters** differ in scope. Instructions belong to the process. Package energy includes other work on the CPU. [Linux metrics](docs/metrics.md)

## Change the scoring policy

Recheck saved answers and recompute ratings under [other limits](examples/policies.json). Replay cannot verify the original timings.

```sh
python3 -m azad replay runs/first --policies examples/policies.json --out runs/scenarios
```

## Compare models

Preview the request budget without calling a model.

```sh
python3 -m azad experiment two-sum --config examples/experiment.json
```

- Give each model [equal attempts](docs/trials.md). Score its final attempt on hidden cases.
- Run generated code only on an [isolated worker](docs/worker.md). Never add it to the demo fixtures.
- Live runs require a pinned image and `--allow-model-calls`. Keep transcripts, seeds and results private.

## Test

```sh
python3 -B -W error -m unittest discover
```

The [gVisor test](docs/worker.md#offline-integration-test) runs separately. [Release criteria](docs/ROADMAP.md)
