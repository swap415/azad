# Release criteria

Each release answers one question. Keep the workload, worker version and evidence for each check.

## v0.1 · Did both programs do the same work?

- Version the problem, generator, reference and checker together.
- Recreate identical inputs from the seed, sizes and sample counts.
- Check small Two Sum cases by enumerating pairs. Cover ambiguous answers, duplicates and integer overflow.
- Check sorted output for order and multiplicity, including empty arrays and signed extremes.

## v0.2 · Can we run generated code safely?

- Pin source, scripts, dependencies and toolchain image by digest. Allow mixed languages and arbitrary flags inside approved images.
- Keep credentials and expected answers outside both build and run containers. Reject public uploads and custom Dockerfiles.
- Verify network denial, storage isolation and timeout cleanup. Block execution if isolation fails.

## v0.3 · What does the clock include?

- Start cold timing at process release and warm timing at request dispatch. Stop at the final newline. Record build time separately.
- Inject a startup delay. Only cold latency should rise.
- Delay the final byte. Both timings should rise. Reject late, incomplete and incorrect answers.

## v0.4 · Which counters can we trust?

- Record units, scope and sample windows for task, package and memory-controller events.
- Test access denial, wraparound, multiplexing and short intervals.
- Check floating-point counts against known instructions. Measure idle energy and memory traffic.

## v0.5 · Is the difference repeatable?

- Interleave solutions. Calibrate ties on repeated runs. Resample paired cases within each input size.
- Recover a synthetic 2× speedup. Tie identical traces. Reject mismatched cases.
- Repeating one case must leave the independent sample count unchanged.

## v0.6 · Which change helped?

- Save each variant's parent and diff. Report paired speedup, resource deltas and uncertainty.
- Vary one flag. Reverse the comparison and verify the reciprocal speedup.
- Attribute simultaneous algorithm and language changes only to the combined edit.

## v0.7 · Who wins under a resource limit?

- Record speed and resource tradeoffs. Set budgets and workload mixes before scoring.
- Test a faster program that exceeds a memory cap. It should win without the cap and fail with it.
- Exclude entries missing a required measurement. Retain observations for rescoring.

## v0.8 · Do ratings predict unseen matches?

- Fit Bradley–Terry ratings on an Elo scale. Report opponents and uncertainty.
- Verify order independence and finite scores for undefeated and winless entries.
- Compare held-out prediction error with a latency baseline.

## v0.9 · Did the models compete on equal terms?

- Freeze model versions, prompts, tools, budgets and hidden workloads before generation.
- Audit attempt counts and toolchains. Separate free-choice and matched trials.
- Freeze final artifacts before scoring. Count failures in solve rates. Compare passing programs on identical cases.

## v1.0 · Can someone else reproduce the result?

- Archive inputs, source and environment digests, measurements, failures, policies and analysis versions privately.
- Have a second researcher recover verdicts and ratings offline.
- Repeat on an equivalent worker within a tolerance fixed during calibration. Keep hardware profiles separate.

## Open questions

- Which workload mixes and budgets represent real deployments?
- What do counters predict beyond time, energy and memory?
- How sensitive are rankings to the distribution of input sizes?
