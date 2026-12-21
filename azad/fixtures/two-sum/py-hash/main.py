import json
import sys


def solve(nums, target):
    seen = {}
    for index, value in enumerate(nums):
        match = seen.get(target - value)
        if match is not None:
            return [match, index]
        seen[value] = index
    raise ValueError("no valid pair")


for line in sys.stdin:
    print(json.dumps(solve(**json.loads(line)), separators=(",", ":")), flush=True)
