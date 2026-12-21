import heapq
import json
import sys


def solve(nums):
    heapq.heapify(nums)
    return [heapq.heappop(nums) for _ in range(len(nums))]


for line in sys.stdin:
    print(json.dumps(solve(**json.loads(line)), separators=(",", ":")), flush=True)
