import json
import random
import unittest

from azad.prediction import validate_forecast


def rows(count=2, bucket="s"):
    return [
        {"solution": name, "wall_ns": ns, "mode": "warm", "repeat": 0,
         "case_id": f"{bucket}-{i}", "bucket": bucket}
        for name, ns in [("a", 10), ("b", 20)]
        for i in range(count)
    ]


class ForecastTests(unittest.TestCase):
    def test_insufficient_observations(self):
        for data in ([], rows(1), rows(10) + rows(1, "l"), rows(5)[:5]):
            self.assertEqual(validate_forecast(data), {"status": "insufficient"})

    def test_analytic_win_and_flip_on_unseen_case_only(self):
        data = rows()
        initial = validate_forecast(data)
        metrics = initial["modes"]["warm"]
        self.assertEqual((metrics["pairs"], metrics["outcomes"], metrics["ties"]), (1, 1, 0))
        # One training win plus one pseudo-draw gives probability 0.75.
        self.assertAlmostEqual(metrics["brier"]["elo"], 0.25 ** 2)
        self.assertEqual(metrics["brier"]["mean_latency"], 0)
        self.assertEqual(metrics["brier"]["chance"], 0.25)
        for row in data:
            if row["case_id"] in initial["test_case_ids"] and row["solution"] == "a":
                row["wall_ns"] = 30
        flipped = validate_forecast(data)["modes"]["warm"]["brier"]
        self.assertAlmostEqual(flipped["elo"], 0.75 ** 2)
        self.assertEqual(flipped["mean_latency"], 1)
        self.assertEqual(flipped["chance"], 0.25)

    def test_repeats_and_order_do_not_change_split_or_count(self):
        data = rows(6) + rows(2, "l")
        data += [dict(row, mode="cold", wall_ns=20) for row in data]
        initial = validate_forecast(data, seed=83)
        self.assertEqual((initial["train_cases"], initial["test_cases"]), (5, 3))
        self.assertEqual(sum(c.startswith("l") for c in initial["test_case_ids"]), 1)
        data += [dict(row, repeat=1) for row in data]
        random.Random(2).shuffle(data)
        self.assertEqual(initial, validate_forecast(data, seed=83))
        cold = initial["modes"]["cold"]
        self.assertEqual(cold["ties"], 3)
        self.assertEqual(cold["brier"], {"elo": 0, "mean_latency": 0, "chance": 0})
        self.assertEqual(initial["modes"]["warm"]["ties"], 0)
        json.dumps(initial, allow_nan=False)

    def test_equal_weight_per_bucket_and_tied_latency_predictor(self):
        data = rows(6) + rows(2, "l")
        held = validate_forecast(data)["test_case_ids"]
        for row in data:
            if row["bucket"] == "l" and row["case_id"] in held:
                row["wall_ns"] = 20
        warm = validate_forecast(data)["modes"]["warm"]
        self.assertEqual(warm["brier"]["chance"], 0.125)
        self.assertEqual(warm["brier"]["mean_latency"], 0.125)
        for row in data:
            row["wall_ns"] = 5
            row["peak_bytes"] = 1 if row["solution"] == "a" else 2
        memory = validate_forecast(data)["modes"]["warm"]
        self.assertEqual(memory["ties"], 0)
        self.assertEqual(memory["brier"]["mean_latency"], 0.25)
        self.assertLess(memory["brier"]["elo"], 0.25)

    def test_all_pairs_and_reject_misaligned_panel(self):
        data = rows(5)
        data += [dict(row, solution="c", wall_ns=15) for row in data[:5]]
        result = validate_forecast(data)
        self.assertEqual(result["modes"]["warm"]["pairs"], 3)
        with self.assertRaises(ValueError):
            validate_forecast(data[:-1])
