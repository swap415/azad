"""Versioned workloads. Generators and checkers run outside the timed submission."""

from collections.abc import Callable
from dataclasses import dataclass, field
from random import Random


_MIN = -(2**31)
_MAX = 2**31 - 1
_MAX_SIZE = 100_000


@dataclass(frozen=True, slots=True)
class Case:
    id: str
    bucket: str
    data: dict


@dataclass(frozen=True, slots=True)
class Problem:
    slug: str
    version: str
    statement: str
    examples: list[dict]
    _patterns: tuple[str, ...]
    _draw: Callable[[Random, int, str], dict] = field(repr=False)
    _solve: Callable[[dict], list[int] | None] = field(repr=False)
    _allow_reversal: bool = False

    def generate(self, seed: int, sizes: list[int], samples: int) -> list[Case]:
        """Each size starts with a random case, then cycles through structured cases."""
        if type(seed) is not int:
            raise ValueError("seed must be an integer")
        if type(samples) is not int or samples < 1:
            raise ValueError("samples must be a positive integer")
        if (not sizes or any(type(n) is not int or not 2 <= n <= _MAX_SIZE for n in sizes)
                or len(set(sizes)) != len(sizes)):
            raise ValueError("provide distinct sizes between 2 and 100000")

        cases = []
        for n in sizes:
            prefix = f"{self.slug}-v{self.version}-{seed}-{n}"
            # A separate stream per case makes adding sizes or samples reproducible.
            structured = list(self._patterns)
            Random(prefix).shuffle(structured)
            patterns = ["random", *structured]
            for i in range(samples):
                pattern = patterns[i % len(patterns)]
                case_id = f"{prefix}-{i}-{pattern}"
                data = self._draw(Random(case_id), n, pattern)
                cases.append(Case(case_id, str(n), data))
        return cases

    def validate(self, data: dict) -> bool:
        return self._solve(data) is not None

    def reference(self, data: dict) -> list[int]:
        result = self._solve(data)
        if result is None:
            raise ValueError(f"invalid input for {self.slug}")
        return result

    def check(self, data: dict, answer: object) -> bool:
        # JSON booleans and integral floats can compare equal to Python integers.
        if type(answer) is not list or not all(type(x) is int for x in answer):
            return False
        expected = self._solve(data)
        if expected is None:
            return False
        return answer == expected or (self._allow_reversal and answer == expected[::-1])


def _int32(value: object) -> bool:
    return type(value) is int and _MIN <= value <= _MAX


def _valid_nums(nums: object, minimum: int) -> bool:
    return (type(nums) is list and minimum <= len(nums) <= _MAX_SIZE
            and all(_int32(x) for x in nums))


def _two_sum(data: dict) -> list[int] | None:
    if type(data) is not dict or data.keys() != {"nums", "target"}:
        return None
    nums, target = data["nums"], data["target"]
    if not _valid_nums(nums, 2) or not _int32(target):
        return None

    # -1 means a value occurred more than once. A matching complement would
    # create multiple index pairs, even if all of them use the same two values.
    seen: dict[int, int] = {}
    pair = None
    for j, x in enumerate(nums):
        i = seen.get(target - x)
        if i is not None:
            if i == -1 or pair is not None:
                return None
            pair = [i, j]
        seen[x] = -1 if x in seen else j
    return pair


def _draw_pair(rng: Random, n: int, pattern: str) -> dict:
    if pattern == "overflow":
        # MAX + 1 would be a second solution under signed 32-bit wraparound.
        nums = [_MIN, 0, _MAX, 1][:n]
        nums.extend(rng.randint(1, _MAX) for _ in range(n - len(nums)))
        rng.shuffle(nums)
        return {"nums": nums, "target": _MIN}

    if pattern == "equal":
        a = b = rng.randint(_MIN // 2, _MAX // 2)
        target = a + b
    else:
        target = rng.randint(_MIN, _MAX)
        a = rng.randint(max(_MIN, target - _MAX), min(_MAX, target - _MIN))
        b = target - a

    # Reject distractors that would complete a second pair. The wide int32
    # domain keeps rejection rare even at the maximum size.
    forbidden = {a, b}
    nums = []
    pool_size = min(8, n - 2) if pattern == "duplicates" else n - 2
    while len(nums) < pool_size:
        x = rng.randint(_MIN, _MAX)
        if x not in forbidden and 2 * x != target:
            nums.append(x)
            forbidden.add(target - x)
    if len(nums) < n - 2:
        nums = rng.choices(nums, k=n - 2)
    nums.extend((a, b))
    if pattern == "sorted":
        nums.sort()
    elif pattern != "late":
        rng.shuffle(nums)
    return {"nums": nums, "target": target}


def _sort(data: dict) -> list[int] | None:
    if type(data) is not dict or data.keys() != {"nums"} or not _valid_nums(data["nums"], 0):
        return None
    return sorted(data["nums"])


def _draw_sort(rng: Random, n: int, pattern: str) -> dict:
    if pattern == "duplicates":
        nums = [rng.randint(-4, 4) for _ in range(n)]
    elif pattern == "constant":
        nums = [rng.randint(_MIN, _MAX)] * n
    else:
        nums = [rng.randint(_MIN, _MAX) for _ in range(n)]
        if pattern == "extremes":
            nums[:2] = [_MIN, _MAX]
            rng.shuffle(nums)
        elif pattern != "random":
            nums.sort(reverse=pattern == "descending")
            if pattern == "nearly":
                for _ in range(max(1, n // 100)):
                    i, j = rng.sample(range(n), 2)
                    nums[i], nums[j] = nums[j], nums[i]
    return {"nums": nums}


_TWO_SUM = Problem(
    slug="two-sum",
    version="1",
    statement=(
        'Read one JSON object {"nums": [...], "target": t} per line. '
        "The array has 2 to 100000 elements. All elements and the target are "
        "integers from -2147483648 to 2147483647 inclusive. Exactly one unordered "
        "pair of distinct indices sums to the target using mathematical addition "
        "without overflow. Values may repeat. For each line write one JSON array "
        "[i, j] on its own line containing the two zero-based indices in either order."
    ),
    examples=[
        {"input": {"nums": [4, -3, 6, 2], "target": -1}, "output": [1, 3]},
        {"input": {"nums": [3, 3], "target": 6}, "output": [0, 1]},
    ],
    _patterns=("duplicates", "equal", "sorted", "late", "overflow"),
    _draw=_draw_pair,
    _solve=_two_sum,
    _allow_reversal=True,
)

_SORT = Problem(
    slug="sort",
    version="1",
    statement=(
        'Read one JSON object {"nums": [...]} per line. The array has 0 to 100000 '
        "integers from -2147483648 to 2147483647 inclusive. For each line write one "
        "JSON array on its own line containing those integers in ascending order, "
        "retaining every occurrence of each value."
    ),
    examples=[
        {"input": {"nums": [3, -1, 3, 0, -1]}, "output": [-1, -1, 0, 3, 3]},
        {"input": {"nums": []}, "output": []},
    ],
    _patterns=("duplicates", "constant", "extremes", "ascending", "descending", "nearly"),
    _draw=_draw_sort,
    _solve=_sort,
)

PROBLEMS = {problem.slug: problem for problem in (_TWO_SUM, _SORT)}
