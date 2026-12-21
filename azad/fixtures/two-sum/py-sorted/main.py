import json
import sys


def solve(nums, target):
    order = sorted(range(len(nums)), key=nums.__getitem__)
    lo, hi = 0, len(nums) - 1
    while lo < hi:
        i, j = order[lo], order[hi]
        current = nums[i] + nums[j]
        if current == target:
            return [i, j]
        if current < target:
            lo += 1
        else:
            hi -= 1
    raise ValueError("no valid pair")


for line in sys.stdin:
    print(json.dumps(solve(**json.loads(line)), separators=(",", ":")), flush=True)
