# Compare models

Give each model the same number of attempts. Evaluate only the final attempt on hidden cases.

## Set the budget

- Each problem costs **models × tracks × trials × attempts** requests. The [example](../examples/experiment.json) schedules 18.
- Each trial starts fresh. Three attempts buy one draft and two revisions. Invalid responses and network failures consume attempts.
- `max_tokens` applies per response. `timeout_s` applies per socket operation. Providers may ignore token limits. Prompt history grows with each revision.
- **There is no spending cap.** Equal attempts can cost different amounts.

## Prepare the run

- Copy the example. Set model IDs and one OpenAI-compatible Chat Completions URL. The example uses unauthenticated loopback.
- Remote endpoints require HTTPS. Set `api_key_env` to an environment variable name. Keep tokens out of URLs, prompts and configuration. Redirects are disabled.
- Pin the [worker image](worker.md) in `IMAGE`. List installed tools in `toolchains` for free-choice models. Verify them yourself.
- Fix the hardware, workload and scoring policy. Use a new private output directory.

Preview the schedule.

```sh
python3 -m azad experiment two-sum --config examples/experiment.json --image "$IMAGE" --out runs/study
```

Add `--allow-model-calls` to send billable requests after reviewing the budget and worker isolation.

## Control the toolchain

Models return JSON with a short `description` and a `files` map. Allow up to 32 flat UTF-8 files totaling 512 KiB. Reject paths, links and model-supplied `metadata.json`.

| Track | Model supplies | Build | Launch |
|---|---|---|---|
| `free` | Source, scripts, `language`, `stack` | Optional `/bin/sh build.sh` | `/bin/sh run.sh` |
| `matched-python` | `main.py` | None | `exec python3 -I -u main.py` |
| `matched-cpp` | `main.cpp` | `g++ -std=c++17 -O3 main.cpp -o solver` | `exec ./solver` |

- Free-choice entries can mix languages and flags. Verify their self-reported stack.
- Matched tracks fix the outer commands. Prompts restrict libraries and tools. Audit pragmas and dynamic calls for compliance.
- To measure a compiler effect, rebuild the same source. A rewrite changes more than the compiler.

## Audit the result

- The seed shuffles the schedule. Provider output can still vary.
- Revisions see session history and **public examples only**. Feedback contains a status and numeric `passed`, `total`, `wall_ns`, `peak_bytes`, `build_ms`. Never send logs, secrets or hidden inputs.
- Count every trial in solve rates. Separate generation, infrastructure and correctness failures by track. A `generated` package still needs validation.
- Keep `experiment.json` (schedule and selection rule), attempt directories (requests, digests, completions, packages and feedback) and `results.json` (selected paths) private. Authorization headers are excluded.
