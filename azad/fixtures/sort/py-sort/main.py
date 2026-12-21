import json
import sys


def solve(nums):
    nums.sort()
    return nums


for line in sys.stdin:
    print(json.dumps(solve(**json.loads(line)), separators=(",", ":")), flush=True)
