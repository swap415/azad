"""Correctness and generator checks independent of the submission runner."""

from collections import Counter
from itertools import combinations, product
import json
import unittest

from azad.problems import Case, Problem, PROBLEMS


PAIR = PROBLEMS["two-sum"]
SORT = PROBLEMS["sort"]
LO, HI = -(2**31), 2**31 - 1


def all_pairs(nums: list[int], target: int) -> list[list[int]]:
    return [[i, j] for i, j in combinations(range(len(nums)), 2)
            if nums[i] + nums[j] == target]


class WorkloadTests(unittest.TestCase):
    def test_public_examples(self):
        for slug, problem in PROBLEMS.items():
            self.assertIsInstance(problem, Problem)
            self.assertEqual(slug, problem.slug)
            self.assertTrue(problem.version and problem.statement and problem.examples)
            for example in json.loads(json.dumps(problem.examples)):
                data, answer = example["input"], example["output"]
                self.assertTrue(problem.validate(data))
                self.assertEqual(problem.reference(data), answer)
                self.assertTrue(problem.check(data, answer))

    def test_generation_reproducible_per_size_and_prefix(self):
        for problem in (PAIR, SORT):
            cases = problem.generate(seed=-17, sizes=[2, 41], samples=8)
            self.assertEqual(len(cases), 16)
            self.assertEqual(len({case.id for case in cases}), 16)
            self.assertEqual(Counter(c.bucket for c in cases), {"2": 8, "41": 8})
            self.assertEqual(cases, problem.generate(-17, [2, 41], 8))
            self.assertEqual(cases[8:11], problem.generate(-17, [41, 2], 3)[:3])
            self.assertNotEqual(cases[8].data, problem.generate(0, [41], 1)[0].data)
            for case in cases:
                self.assertIsInstance(case, Case)
                self.assertEqual(len(case.data["nums"]), int(case.bucket))
                self.assertTrue(problem.validate(case.data))
                self.assertTrue(problem.check(case.data, problem.reference(case.data)))

    def test_invalid_parameters(self):
        for args in [(True, [2], 1), (0, [], 1), (1, [1], 1), (1, [2, 2], 1),
                     (1, [2.0], 1), (1, [100001], 1), (1, [2], 0), (1, [2], True)]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                PAIR.generate(*args)

    def test_structured_pair_generation(self):
        for seed in range(16):
            cases = PAIR.generate(seed, [2, 3, 11, 64], 6)
            for case in cases:
                self.assertEqual(len(all_pairs(**case.data)), 1, case.id)
            arrays = [case.data["nums"] for case in cases if case.bucket == "64"]
            self.assertTrue(any(len(set(a)) <= 10 for a in arrays))
            self.assertTrue(any(a == sorted(a) for a in arrays))
            self.assertTrue(any(LO in a and HI in a for a in arrays))

    def test_structured_sort_generation(self):
        arrays = [case.data["nums"] for case in SORT.generate(7, [128], 7)]
        self.assertTrue(any(len(set(a)) == 1 for a in arrays))
        self.assertTrue(any(1 < len(set(a)) <= 9 for a in arrays))
        self.assertTrue(any(LO in a and HI in a for a in arrays))
        self.assertTrue(any(len(set(a)) > 1 and a == sorted(a) for a in arrays))
        self.assertTrue(any(len(set(a)) > 1 and a == sorted(a, reverse=True) for a in arrays))

    def test_maximum_size(self):
        for problem in (PAIR, SORT):
            case, = problem.generate(3, [100000], 1)
            self.assertEqual(len(case.data["nums"]), 100000)
            self.assertTrue(problem.check(case.data, problem.reference(case.data)))

    def test_malformed_data(self):
        for problem, fields in ((PAIR, {"target": 0}), (SORT, {})):
            invalid = [None, [], {}, {"nums": [0, 0], **fields, "extra": 1}]
            for nums in [None, "[]", (0, 0), [False, 0], [0.0, 0], [LO - 1, 0],
                         [0, HI + 1], [[0], 0], [1] * 100000 + [-1]]:
                invalid.append({"nums": nums, **fields})
            for data in invalid:
                self.assertFalse(problem.validate(data))
                self.assertFalse(problem.check(data, []))
                with self.assertRaises(ValueError):
                    problem.reference(data)
        for target in [False, 0.0, LO - 1, HI + 1, None]:
            self.assertFalse(PAIR.validate({"nums": [0, 0], "target": target}))

    def test_non_integer_answers(self):
        for problem, data in ((PAIR, {"nums": [3, 3], "target": 6}), (SORT, {"nums": [1, 0]})):
            for answer in [None, {}, (0, 1), "0 1", [False, True], [0, 1.0], ["0", 1],
                           [0, [1]], [0], [0, 1, 2]]:
                self.assertFalse(problem.check(data, answer))

    def test_two_sum_exhaustive_small_inputs(self):
        for n in range(6):
            for values in product(range(-2, 3), repeat=n):
                nums = list(values)
                for target in range(-4, 5):
                    data = {"nums": nums, "target": target}
                    pairs = all_pairs(nums, target)
                    self.assertEqual(PAIR.validate(data), len(pairs) == 1, data)
                    if len(pairs) == 1:
                        self.assertEqual(PAIR.reference(data), pairs[0])
                        self.assertTrue(PAIR.check(data, pairs[0][::-1]))
                    else:
                        self.assertFalse(PAIR.check(data, pairs[0] if pairs else []))

    def test_two_sum_index_and_integer_semantics(self):
        data = {"nums": [3, 1, 5], "target": 6}
        self.assertTrue(PAIR.check(data, [2, 1]))
        for answer in [[0, 0], [-1, 1], [1, 3], [1, 5]]:
            self.assertFalse(PAIR.check(data, answer))
        overflow = {"nums": [HI, 1, LO, 0], "target": LO}
        self.assertTrue(PAIR.check(overflow, [2, 3]))
        self.assertFalse(PAIR.check(overflow, [0, 1]))
        with self.assertRaises(ValueError):
            PAIR.reference({"nums": [1, 1, 5], "target": 6})

    def test_sort_exhaustive_small_inputs(self):
        for n in range(7):
            for values in product(range(-1, 2), repeat=n):
                data = {"nums": list(values)}
                answer = SORT.reference(data)
                self.assertEqual(tuple(data["nums"]), values)
                self.assertEqual(Counter(answer), Counter(values))
                self.assertTrue(all(a <= b for a, b in zip(answer, answer[1:])))
                self.assertTrue(SORT.check(data, answer))

    def test_sort_rejects_wrong_multiplicity_or_order(self):
        data = {"nums": [3, -1, 3, 0, -1]}
        for answer in [[-1, 0, 0, 3, 3], [-1, 0, 3], [3, 3, 0, -1, -1], data["nums"]]:
            self.assertFalse(SORT.check(data, answer))
