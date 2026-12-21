import json
import math
import random
import unittest

from azad.analysis import analyze, compare


def sample(solution, time, case="a", *, mode="cold", repeat=0, bucket="s",
           memory=20, energy=None, **counters):
    return dict(solution=solution, wall_ns=time, peak_bytes=memory, mode=mode,
                case_id=case, bucket=bucket, repeat=repeat, energy_uj=energy, **counters)


def lookup(result):
    return {record["solution"]: record for record in result["leaderboard"]}


class AnalysisTests(unittest.TestCase):
    def test_accounting_recovers_speedup_when_ipc_worsens(self):
        rows = [sample("a", 25, cycles=250, instructions=1000),
                sample("b", 20, cycles=200, instructions=400)]
        mode = compare(rows, "a", "b")["modes"]["cold"]
        factors = mode["cpu_accounting"]
        self.assertEqual(factors["ipc_factor"], 0.5)
        self.assertEqual(factors["fewer_instructions_factor"], 2.5)
        product = math.prod(v for k, v in factors.items() if k.endswith("_factor"))
        self.assertAlmostEqual(product, factors["total_time_speedup"])
        del rows[0]["cycles"]
        self.assertIsNone(compare(rows, "a", "b")["modes"]["cold"]["cpu_accounting"])

    def test_single_solution_and_unequal_outcomes(self):
        a, b = sample("a", 10), sample("b", 150)
        solo = lookup(analyze([a])["modes"]["cold"])["a"]
        self.assertEqual(solo["elo"], 1500)
        self.assertIsNone(solo["score"])
        self.assertIsNone(solo["instructions"])
        # One real win plus the neutral pseudo-draw gives 3:1 odds.
        result = lookup(analyze([a, b])["modes"]["cold"])
        self.assertAlmostEqual(result["a"]["elo"], 1500 + 200 * math.log10(3))
        self.assertAlmostEqual(result["b"]["elo"], 1500 - 200 * math.log10(3))
        self.assertEqual(result["a"]["score"], 1.0)
        self.assertEqual(result["b"]["score"], 0.0)

    def test_equal_bucket_weights_and_separate_modes(self):
        rows = [sample("a", 10), sample("b", 30)]
        for i in [1, 2, 3]:
            rows.extend([sample("a", 100, i, bucket="l"), sample("b", 50, i, bucket="l")])
        rows += [dict(row, mode="warm", wall_ns=1 if row["solution"] == "a" else 2)
                 for row in rows]
        result = analyze(rows, policies=[
            {"name": "warm-mostly", "mode_weights": {"cold": 1, "warm": 3}},
            {"name": "large-only", "mode": "cold", "bucket_weights": {"l": 10}},
            {"name": "custom", "mode": "cold", "bucket_weights": {"l": 2, "s": 1}},
        ])
        cold = lookup(result["modes"]["cold"])["a"]
        self.assertEqual(cold["score"], 0.5)
        self.assertEqual(cold["elo"], 1500)
        self.assertAlmostEqual(cold["wall_ns"], 55)
        self.assertEqual(lookup(result["modes"]["warm"])["a"]["score"], 1)
        policies = result["policies"]
        mix = lookup(policies["warm-mostly"])["a"]
        self.assertEqual(mix["score"], 0.875)
        self.assertAlmostEqual(mix["wall_ns"], 55 / 4 + 0.75)
        self.assertEqual(lookup(policies["large-only"])["a"]["score"], 0)
        self.assertAlmostEqual(lookup(policies["custom"])["a"]["score"], 1 / 3)
        self.assertEqual(policies["large-only"]["cases"], 3)
        json.dumps(result, allow_nan=False)

    def test_repeated_measurements_inform_noise_but_do_not_multiply_wins(self):
        rows = [sample(name, t, repeat=i, memory=mem)
                for name, times, mem in (("a", [90, 100, 120], 15), ("b", [80, 90, 95], 20))
                for i, t in enumerate(times)]
        a = lookup(analyze(rows)["modes"]["cold"])["a"]
        self.assertEqual(a["wall_ns"], 100)
        self.assertEqual(a["score"], 1.0)  # Overlap, then memory.
        clean = [sample("a", 100), sample("b", 110)]
        self.assertEqual(a["elo"], lookup(analyze(clean)["modes"]["cold"])["a"]["elo"])
        rows[0]["peak_bytes"] = None
        tied = lookup(analyze(rows)["modes"]["cold"])["a"]
        self.assertEqual(tied["score"], 0.5)
        self.assertIsNone(tied["peak_bytes"])
        self.assertIsNone(tied["max_peak_bytes"])

    def test_pareto_uses_strict_improvement_on_one_axis(self):
        rows = [sample("fast", 1, memory=50, energy=50), sample("tiny", 3, memory=1, energy=40),
                sample("green", 4, memory=40, energy=1), sample("slow", 5, memory=50, energy=50),
                sample("also-fast", 1, memory=50, energy=50)]
        result = analyze(rows)["modes"]["cold"]
        self.assertEqual(result["pareto"]["time_memory"], ["also-fast", "fast", "tiny"])
        self.assertEqual(result["pareto"]["time_energy"], ["also-fast", "fast", "green", "tiny"])
        rows[-1]["energy_uj"] = None
        self.assertIsNone(analyze(rows)["modes"]["cold"]["pareto"]["time_energy"])

    def test_limits_require_complete_observations_and_apply_to_each_case(self):
        rows = [sample("a", 1, memory=40, energy=5, cycles=10),
                sample("a", 6, case="b", memory=60, energy=7, cycles=8),
                sample("b", 2, energy=2, cycles=1),
                sample("b", 2, case="b", cycles=1)]
        policies = [
            {"name": "cap", "mode": "cold", "limits": {"energy_uj": 7, "peak_bytes": 50}},
            {"name": "latency", "mode": "cold", "limits": {"wall_ns": 5}},
            {"name": "energy", "mode": "cold", "objective": "energy_uj"},
            {"name": "cycles", "mode": "cold", "objective": "cycles"},
            {"name": "instructions", "mode": "cold", "limits": {"instructions": 10000}},
        ]
        reports = analyze(rows, policies=policies)["policies"]
        self.assertEqual(reports["cap"]["leaderboard"], [])
        self.assertEqual(reports["cap"]["excluded"], {
            "a": ["exceeds peak_bytes limit"], "b": ["missing energy_uj"]})
        self.assertEqual(set(lookup(reports["latency"])), {"b"})
        self.assertEqual(set(lookup(reports["energy"])), {"a"})
        self.assertEqual(reports["cycles"]["leaderboard"][0]["solution"], "b")
        self.assertEqual(lookup(reports["cycles"])["a"]["max_peak_bytes"], 60)
        self.assertEqual(reports["instructions"]["leaderboard"], [])

    def test_paired_bootstrap_reproducible_and_not_independent_by_solution(self):
        rows = [sample(s, t * (i + 1), i)
                for s, t in [("a", 4), ("b", 2)] for i in range(20)]
        rows.extend(sample("c", 25, i) for i in range(20))
        first = analyze(rows, seed=123)
        random.Random(5).shuffle(rows)
        self.assertEqual(first, analyze(rows, seed=123))
        board = lookup(first["modes"]["cold"])
        self.assertAlmostEqual(sum(x["elo"] for x in board.values()), 4500)
        lo, hi = board["c"]["elo_ci95"]
        self.assertLess(lo, board["c"]["elo"])
        self.assertGreater(hi, board["c"]["elo"])
        result = compare(rows, "a", "b")["modes"]["cold"]
        self.assertEqual(result["speedup"], 2)
        self.assertEqual(result["speedup_ci95"], [2, 2])

    def test_compare_ratios_of_expected_times(self):
        rows = [sample("a", 10), sample("b", 1),
                sample("a", 12, "b", bucket="l"), sample("b", 10, "b", bucket="l")]
        rows.extend([dict(r, mode="warm", wall_ns=2) for r in rows])
        modes = compare(rows, "a", "b")["modes"]
        self.assertEqual(modes["cold"]["speedup"], 2)
        self.assertEqual(modes["cold"]["buckets"]["s"]["speedup"], 10)
        self.assertEqual(modes["warm"]["speedup"], 1)
        for base, candidate in [("a", "a"), ("a", "missing"), ("missing", "b")]:
            with self.assertRaises(ValueError):
                compare(rows, base, candidate)

    def test_paired_resource_deltas_and_reversing_a_comparison(self):
        rows = [sample("a", 20, i, memory=40 + i, power_w=12) for i in range(4)]
        rows += [sample("b", 15, i, memory=30 + i, power_w=10) for i in range(4)]
        ab = compare(rows, "a", "b")["modes"]["cold"]
        ba = compare(rows, "b", "a")["modes"]["cold"]
        self.assertAlmostEqual(ab["speedup"] * ba["speedup"], 1)
        delta = ab["resource_deltas"]
        self.assertEqual(delta["peak_bytes"]["delta_ci95"], [-10, -10])
        self.assertEqual(delta["power_w"]["delta"], -2)
        self.assertEqual(ba["resource_deltas"]["power_w"]["delta"], 2)
        self.assertIsNone(delta["energy_uj"])

    def test_reject_partial_panels_and_invalid_readings(self):
        a, b = sample("a", 1), sample("b", 2)
        invalid = [[], [a, a], [a, b, sample("b", 2, "extra")],
                   [a, b, dict(a, repeat=1)], [a, b, dict(a, mode="warm")],
                   [a, dict(b, bucket="wrong")], [dict(a, repeat=2)],
                   [dict(a, wall_ns=0)], [dict(a, wall_ns=True)],
                   [dict(a, cycles=math.nan)], [dict(a, peak_bytes=-1)]]
        for rows in invalid:
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                analyze(rows)

    def test_invalid_policies_fail_closed(self):
        rows = [sample("a", 1)]
        p = {"name": "scenario", "mode": "cold"}
        for bad in [[{}], [p, p], [dict(p, mode="warm")], [dict(p, mode_weights={"cold": 1})],
                    [dict(p, objective="unknown")], [dict(p, weights={"s": 1})],
                    [dict(p, bucket_weights={"s": 0})], [dict(p, bucket_weights={"absent": 1})],
                    [dict(p, limits={"wall_ns": math.inf})], [dict(p, limits={"foo": 0})]]:
            with self.subTest(policy=bad), self.assertRaises(ValueError):
                analyze(rows, policies=bad)
