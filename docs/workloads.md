# Equivalent work

One unit of work is a complete, valid answer to one input.

- Give both programs the same input, problem version, information and output requirements.
- Check each answer against the rules. Multiple answers can be correct.
- Limit correctness claims to the cases tested.

| Problem | Valid input | Accepted answer |
|---|---|---|
| Two Sum v1 | 2–100,000 integers and a target with exactly one matching pair | Two distinct zero-based indices in either order. Use mathematical addition without wraparound. |
| Sort v1 | 0–100,000 integers | All values in nondecreasing order, including duplicates. |

Inputs use signed 32-bit integers. Checkers reject booleans and floats in place of integers. Performance cases start at size two.

## Generate and check a case

```python
from azad.problems import PROBLEMS

task = PROBLEMS["two-sum"]
case = task.generate(seed=11, sizes=[64], samples=1)[0]
assert task.validate(case.data)
answer = task.reference(case.data)
assert task.check(case.data, answer[::-1])
assert not task.check(case.data, [0, 0])
```

```sh
python3 -m azad problems two-sum
python3 -m azad workload sort --sizes 10,100 --samples 3 --seed 81
echo '{"input":{"nums":[3,3],"target":6},"output":[1,0]}' | python3 -m azad verify two-sum
```

`verify` reads one JSON record per line. Exit codes are 0 for success, 1 for invalid inputs or rejected answers, and 2 for malformed data or configuration errors.

- Start each size with a random case. Follow with seeded patterns such as nearly sorted arrays, repeated values and overflow traps.
- Use one random stream per case. Keep seeds, IDs and expected answers out of prompts.
- Exclude scored inputs from warm-ups. Check input digests on replay.

## Program protocol

Read compact UTF-8 JSON lines until EOF. Each line contains only the input. Flush one JSON answer per request.

```text
Input    {"nums":[3,1,5],"target":6}
Pass     [2,1]
Fail     [0,0]
```

- Check the decoded answer from the timed request.
- Abort the run if the workload is invalid.
- Exclude a solution from both rankings for wrong, incomplete, extra or malformed output, a failed exit or a resource violation.

## Add a problem

- Register the statement, examples, reference, generator and checker in `PROBLEMS`. Supply trusted fixtures.
- Test small cases independently. Accept every valid answer, including alternative optima.
- Bump the problem version when generation or acceptance rules change.
